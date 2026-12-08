"""Log layout resolver (initial implementation).

Every labelled line is summarised by the field count that showed up most often
for its layout, next to the complete tally of counts.  Resolution then compares
only the observed field count, which is fast and compact but blind to the rest
of the line shape.
"""

import json

MAGIC = b"LP2"


def fit(samples):
    buckets = {}
    examples = {}
    for item in samples:
        layout = int(item["layout"])
        count = len(str(item["line"]).split())
        tally = buckets.setdefault(layout, {})
        tally[count] = tally.get(count, 0) + 1
        kept = examples.setdefault(layout, [])
        if len(kept) < 3:
            kept.append(str(item["line"])[:64])
    table = []
    for layout in sorted(buckets):
        tally = buckets[layout]
        typical = max(sorted(tally.items()), key=lambda kv: kv[1])[0]
        table.append({"layout": layout, "typical": typical, "tally": tally,
                      "examples": examples[layout]})
    return {"table": table}


def score(model, queries):
    table = model.get("table", [])
    out = []
    for raw in queries:
        count = len(str(raw).split())
        best = -1
        best_cost = None
        for row in table:
            cost = abs(count - int(row["typical"]))
            if best_cost is None or cost < best_cost:
                best = int(row["layout"])
                best_cost = cost
        out.append(best)
    return out


def serialize(model):
    return MAGIC + json.dumps(model, sort_keys=True).encode("utf-8")


def deserialize(data):
    return json.loads(data[3:].decode("utf-8"))
