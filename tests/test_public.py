"""Log layout resolution: damaged field recovery against table bytes.

Every case builds the model, serializes it, restores it from those bytes and
only then scores the queries, so both objectives are measured on the shipped
snapshot and never on in-process state.
"""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import layoutparse as mod

QUALITY_MIN = 0.84
SIZE_MAX = 420


METHODS = ("GET", "POST", "PUT", "DELETE")
CATALOG = (
    ("ts", "method", "path", "status", "ms"),
    ("ts", "src", "dst", "method", "path", "status"),
    ("ts", "query", "rows", "ms"),
    ("ts", "user", "realm", "result"),
    ("ts", "obj", "outcome", "bytes", "ms"),
    ("ts", "queue", "depth", "waiters", "ms"),
)
FILLERS = ("-", "trace=7f3a", "retry", "..", "eof")


def _value(name, rnd):
    if name == "ts":
        return "2026-12-08T10:%02d:%02dZ" % (rnd.randrange(60), rnd.randrange(60))
    if name == "method":
        return rnd.choice(METHODS)
    if name == "path":
        parts = [rnd.choice(("api", "v1", "orders", "users", "items"))
                 for _ in range(rnd.randint(1, 3))]
        return "/" + "/".join(parts)
    if name == "status":
        return str(rnd.choice((200, 301, 404, 500)))
    if name == "ms":
        return "%dms" % rnd.randrange(1, 900)
    if name in ("src", "dst"):
        return "10.%d.%d.%d" % (rnd.randrange(4), rnd.randrange(256), rnd.randrange(256))
    if name in ("rows", "bytes", "depth", "waiters"):
        return str(rnd.randrange(0, 9000))
    if name == "obj":
        return "/img/%d.png" % rnd.randrange(100)
    if name == "outcome":
        return rnd.choice(("hit", "miss", "expired"))
    if name == "queue":
        return "q-%d" % rnd.randrange(1, 20)
    return "v%d" % rnd.randrange(100)


def _damage(fields, rnd):
    fields = list(fields)
    kind = rnd.randrange(3)
    if kind == 0 and len(fields) > 3:
        del fields[rnd.randrange(len(fields))]
    elif kind == 1:
        fields.insert(rnd.randrange(len(fields) + 1), rnd.choice(fields))
    else:
        fields.insert(rnd.randrange(len(fields) + 1), rnd.choice(FILLERS))
    return fields


def make_workload(seed=1, layouts=6, samples=60, queries=40, damage=0.3,
                  sample_damage=0.0, empty=False):
    rnd = random.Random(seed)
    catalog = list(CATALOG[:layouts])

    def build(label, harmed):
        fields = [_value(name, rnd) for name in catalog[label]]
        if harmed:
            fields = _damage(fields, rnd)
        return " ".join(fields)

    rows = []
    if not empty:
        for label in range(layouts):
            rows.append({"line": build(label, False), "layout": label})
        for _ in range(samples):
            label = rnd.randrange(layouts)
            rows.append({"line": build(label, rnd.random() < sample_damage),
                         "layout": label})
    lines = []
    truth = []
    for _ in range(queries):
        label = rnd.randrange(layouts)
        lines.append(build(label, damage and rnd.random() < damage))
        truth.append(label)
    return {"samples": rows, "queries": lines, "truth": truth}


def quality_of(preds, truth):
    hits = sum(1 for pred, want in zip(preds, truth) if pred == want)
    return hits / float(len(truth)) if truth else 0.0


CASES = [
    dict(seed=201, layouts=6, damage=0.2),
    dict(seed=202, layouts=4, damage=0.1, samples=48),
    dict(seed=203, layouts=6, damage=0.25, samples=80),
    dict(seed=204, layouts=3, damage=0.0, queries=30),
    dict(seed=205, layouts=6, damage=0.2, sample_damage=0.08),
]


def check_preds(preds, workload):
    for pred in preds:
        assert isinstance(pred, int) and -1 <= pred < 16


def measure(**options):
    workload = make_workload(**options)
    model = mod.fit(workload["samples"])
    data = mod.serialize(model)
    restored = mod.deserialize(data)
    preds = mod.score(restored, workload["queries"])
    assert len(preds) == len(workload["queries"]), "score must answer every query"
    check_preds(preds, workload)
    return quality_of(preds, workload["truth"]), len(data)


def assert_balanced(**options):
    quality, size = measure(**options)
    assert quality >= QUALITY_MIN, "quality %.4f below %.4f" % (quality, QUALITY_MIN)
    assert size <= SIZE_MAX, "size %d above %d" % (size, SIZE_MAX)


def accepted(quality, size):
    return quality >= QUALITY_MIN and size <= SIZE_MAX


def test_baseline_resolution():
    assert_balanced(**CASES[0])


def test_small_layout_set():
    assert_balanced(**CASES[1])


def test_heavy_damage():
    assert_balanced(**CASES[2])


def test_clean_lines():
    assert_balanced(**CASES[3])


def test_roundtrip_is_deterministic():
    workload = make_workload(**CASES[4])
    model = mod.fit(workload["samples"])
    data = mod.serialize(model)
    assert data == mod.serialize(mod.fit(workload["samples"]))
    restored = mod.deserialize(data)
    assert mod.score(restored, workload["queries"]) == mod.score(model, workload["queries"])
    quality = quality_of(mod.score(restored, workload["queries"]), workload["truth"])
    assert quality >= QUALITY_MIN
    assert len(data) <= SIZE_MAX
