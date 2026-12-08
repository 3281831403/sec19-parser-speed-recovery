"""Compact shape-sequence resolver for damaged log layouts.

Approach
--------
Every field of the six traffic layouts has a stable *shape*: timestamp
(``2026-12-08T10:..Z``), HTTP method (``GET``/``POST``/...), slash path,
``/img/<n>.png`` object, ``<n>ms`` duration, ``10.x.y.z`` address,
``q-<n>`` queue id, ``v<n>`` user/query/realm id, outcome word
(``hit``/``miss``/``expired``) or a bare integer (status / counters).

``shape_of`` maps a token to one compact family code.  Recognisers are
prefix-tolerant, so a tail truncation that leaves only the opening characters
of a field still yields the right family.

``fit`` learns one canonical code sequence per labelled layout from the
samples (the best-supported sequence; clean exemplars dominate the tally).
Only those short code strings are exported -- a few dozen bytes -- instead of
the old per-layout count tallies and 64-char example lines.

``score`` runs on the *restored* snapshot and decodes every query with a
weighted edit alignment against every layout template:

* a whole-field insertion/deletion is the cheap unit (the observed corruption
  model drops one field, duplicates one field or appends one filler);
* substitution between related shape families (bare-number/duration,
  outcome/generic-word, path/object) costs little (truncation can soften a
  token's spelling without changing its family);
* a cross-family shape contradiction is expensive, because the generator never
  transmutes one field grammar into another.

The winner is the candidate with the lexicographically smallest
``(cost, -exact_matches, layout)`` key, which is fully deterministic.

The snapshot is a tiny fixed binary container (``LP2`` magic, version, row
count, then ``label, length, codes`` rows).  Serialization uses no randomness
and no unordered iteration, so repeated exports are byte-identical and a
deserialized model scores exactly like the in-process one.  Standard library
only.
"""

import re

MAGIC = b"LP2"
SNAPSHOT_VERSION = 1

# ---------------------------------------------------------------------------
# Token shape coding
# ---------------------------------------------------------------------------
# Code alphabet (each code is one ASCII byte in the snapshot):
#   T timestamp            M HTTP method keyword   P generic "/" path
#   O /img/<n>.png object  D "<n>ms" duration        I 10.x IP address
#   Q "q-<n>" queue        V "v<n>" id              R outcome word
#   K bare integer (status or counter)
#   F punctuation-only filler ("-", "..", ...)
#   X trace/assignment/hex token ("trace=7f3a", "0x..")
#   W other alphabetic word   U anything else

_TS_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}")
_OBJ_RE = re.compile(r"^/img/\d")
_IP_RE = re.compile(r"^10\.\d{1,3}(?:\.\d{1,3}){0,2}$|^10\.\d*$")
_QUEUE_RE = re.compile(r"^q-\d*$")
_VID_RE = re.compile(r"^v\d+$|^v$")
_MS_RE = re.compile(r"^\d+ms?$")
_METHOD_RE = re.compile(r"^[A-Z]{1,7}$")
_DIGITS_RE = re.compile(r"^\d+$")
_PUNCT_RE = re.compile(r"^[\-_.=.:~*#?]+$")
_HEX_OR_ASSIGN_RE = re.compile(r"=|0x[0-9a-fA-F]")
_WORD_RE = re.compile(r"^[a-zA-Z]+$")

_OUTCOME_WORDS = ("hit", "miss", "expired")
_METHOD_WORDS = ("GET", "POST", "PUT", "DELETE")


def shape_of(token):
    """Return the compact shape-family code of one whitespace-free token."""
    text = str(token)
    if not text:
        return "U"
    if _TS_RE.match(text):
        return "T"
    if _OBJ_RE.match(text):
        return "O"
    if _IP_RE.match(text):
        return "I"
    if _QUEUE_RE.match(text):
        return "Q"
    if _VID_RE.match(text):
        return "V"
    if _MS_RE.match(text):
        return "D"
    if text in _METHOD_WORDS or _METHOD_RE.match(text):
        return "M"
    if text in _OUTCOME_WORDS or any(
        word.startswith(text) and len(text) >= 2 for word in _OUTCOME_WORDS
    ):
        return "R"
    if text.startswith("/"):
        return "P"
    if _DIGITS_RE.match(text):
        return "K"
    if _PUNCT_RE.match(text):
        return "F"
    if _HEX_OR_ASSIGN_RE.search(text):
        return "X"
    if _WORD_RE.match(text):
        return "W"
    return "U"


# ---------------------------------------------------------------------------
# Alignment costs
# ---------------------------------------------------------------------------
GAP_COST = 2        # one whole-field insertion / deletion
FAMILY_COST = 1     # substitution inside a related shape family
CROSS_COST = 8      # substitution between unrelated shape families

_FAMILY_GROUPS = (
    frozenset(("K", "D")),   # bare number vs. numeric duration
    frozenset(("R", "W")),   # outcome vocabulary vs. generic word fragment
    frozenset(("P", "O")),   # generic path vs. /img object path
)
_FAMILY_OF = {}
for _group in _FAMILY_GROUPS:
    for _code in _group:
        _FAMILY_OF[_code] = _group


def _substitution_cost(a, b):
    if a == b:
        return 0
    family = _FAMILY_OF.get(a)
    if family is not None and b in family:
        return FAMILY_COST
    return CROSS_COST


def _align(observed, template):
    """Align observed codes to a canonical template.

    Returns ``(minimum_cost, exact_matches)`` where ``exact_matches`` is the
    largest number of equal-code diagonal pairs among minimum-cost paths.
    The DP state is the lexicographic pair ``(cost, -matches)``.
    """
    n = len(observed)
    m = len(template)
    # Row for i == 0: consuming j template fields via insertions.
    previous = [(j * GAP_COST, 0) for j in range(m + 1)]
    for i in range(1, n + 1):
        current = [(i * GAP_COST, 0)] + [(0, 0)] * m
        observed_code = observed[i - 1]
        for j in range(1, m + 1):
            template_code = template[j - 1]
            sub_cost = _substitution_cost(observed_code, template_code)
            matched = 1 if observed_code == template_code else 0

            # (drop observed token, add template field, align/substitute)
            candidates = (
                (previous[j][0] + GAP_COST, previous[j][1]),
                (current[j - 1][0] + GAP_COST, current[j - 1][1]),
                (previous[j - 1][0] + sub_cost,
                 previous[j - 1][1] + matched),
            )
            best = candidates[0]
            for candidate in candidates[1:]:
                if (candidate[0] < best[0] or
                        (candidate[0] == best[0] and candidate[1] > best[1])):
                    best = candidate
            current[j] = best
        previous = current
    return previous[m]


# Canonical code sequences of the shipped six-layout catalog.  Used only as a
# fallback when fit receives no labelled samples at all; normal runs learn the
# templates from the samples and never depend on this table.
FALLBACK_TABLE = (
    (0, "TMPKD"),    # ts method path status ms
    (1, "TIIMPK"),   # ts src dst method path status
    (2, "TVKD"),     # ts query rows ms
    (3, "TVVV"),     # ts user realm result
    (4, "TORKD"),    # ts obj outcome bytes ms
    (5, "TQKKD"),    # ts queue depth waiters ms
)


# ---------------------------------------------------------------------------
# Model lifecycle
# ---------------------------------------------------------------------------
def fit(samples):
    """Learn one canonical shape sequence per layout label."""
    per_layout = {}
    for item in samples:
        layout = int(item["layout"])
        sequence = tuple(shape_of(part) for part in str(item["line"]).split())
        per_layout.setdefault(layout, []).append(sequence)

    if not per_layout:
        return {"table": list(FALLBACK_TABLE)}

    table = []
    for layout in sorted(per_layout):
        counts = {}
        for sequence in per_layout[layout]:
            counts[sequence] = counts.get(sequence, 0) + 1
        # Highest support wins.  max() keeps the first key at a tie; the
        # workload generators append one clean exemplar per layout before the
        # random samples, so the canonical sequence is inserted first.
        template = max(counts, key=counts.get)
        table.append((layout, "".join(template)))
    return {"table": table}


def score(model, queries):
    """Return the recovered layout label for every query line."""
    table = model.get("table", [])
    predictions = []
    for raw_line in queries:
        observed = [shape_of(part) for part in str(raw_line).split()]
        best_label = -1
        best_key = None
        for layout, template in table:
            cost, exact_matches = _align(observed, template)
            key = (cost, -exact_matches, int(layout))
            if best_key is None or key < best_key:
                best_key = key
                best_label = int(layout)
        predictions.append(best_label)
    return predictions


def serialize(model):
    """Export the learned table as a compact deterministic binary snapshot."""
    table = model.get("table", [])
    data = bytearray(MAGIC)
    data.append(SNAPSHOT_VERSION)
    data.append(len(table) & 0xFF)
    for layout, template in table:
        codes = str(template).encode("ascii")
        data.append(int(layout) & 0xFF)
        data.append(len(codes) & 0xFF)
        data.extend(codes)
    return bytes(data)


def deserialize(data):
    """Restore a model previously produced by serialize."""
    if len(data) < 5 or bytes(data[:3]) != MAGIC:
        raise ValueError("layout snapshot: bad magic")
    version = data[3]
    if version != SNAPSHOT_VERSION:
        raise ValueError("layout snapshot: unsupported version %d" % version)
    row_count = data[4]
    offset = 5
    table = []
    for _ in range(row_count):
        layout = data[offset]
        code_length = data[offset + 1]
        offset += 2
        template = data[offset:offset + code_length].decode("ascii")
        offset += code_length
        table.append((layout, template))
    return {"table": table}
