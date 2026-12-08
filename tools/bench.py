"""Benchmark for the log layout resolver."""

import argparse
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
        parts = [rnd.choice(("api", "v1", "orders", "users")) for _ in range(rnd.randint(1, 3))]
        return "/" + "/".join(parts)
    if name == "status":
        return str(rnd.choice((200, 404, 500)))
    if name == "ms":
        return "%dms" % rnd.randrange(1, 900)
    if name in ("src", "dst"):
        return "10.%d.%d.%d" % (rnd.randrange(4), rnd.randrange(256), rnd.randrange(256))
    if name in ("rows", "bytes", "depth", "waiters"):
        return str(rnd.randrange(0, 9000))
    if name == "obj":
        return "/img/%d.png" % rnd.randrange(100)
    if name == "outcome":
        return rnd.choice(("hit", "miss"))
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


def build(scale):
    if scale == "small":
        seed, layouts, samples, queries, damage = 921, 4, 40, 30, 0.2
    else:
        seed, layouts, samples, queries, damage = 922, 6, 110, 40, 0.3
    rnd = random.Random(seed)
    catalog = list(CATALOG[:layouts])

    def build_line(label, harmed):
        fields = [_value(name, rnd) for name in catalog[label]]
        if harmed:
            fields = _damage(fields, rnd)
        return " ".join(fields)

    rows = []
    for label in range(layouts):
        rows.append({"line": build_line(label, False), "layout": label})
    for _ in range(samples):
        label = rnd.randrange(layouts)
        rows.append({"line": build_line(label, False), "layout": label})
    asked = []
    truth = []
    for _ in range(queries):
        label = rnd.randrange(layouts)
        asked.append(build_line(label, rnd.random() < damage))
        truth.append(label)
    return rows, asked, truth


def quality_of(preds, truth):
    hits = sum(1 for pred, want in zip(preds, truth) if pred == want)
    return hits / float(len(truth)) if truth else 0.0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", choices=("small", "large", "both"), default="small")
    args = parser.parse_args()
    scales = ("small", "large") if args.scale == "both" else (args.scale,)
    for scale in scales:
        samples, queries, truth = build(scale)
        model = mod.fit(samples)
        data = mod.serialize(model)
        restored = mod.deserialize(data)
        preds = mod.score(restored, queries)
        quality = quality_of(preds, truth)
        status = "PASS" if quality >= QUALITY_MIN and len(data) <= SIZE_MAX else "FAIL"
        print("scale=%-5s samples=%-4d queries=%-3d quality=%.4f size=%d "
              "quality_min=%.2f size_max=%d -> %s"
              % (scale, len(samples), len(queries), quality, len(data),
                 QUALITY_MIN, SIZE_MAX, status))


if __name__ == "__main__":
    main()
