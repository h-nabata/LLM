"""Build the fixed, counterbalanced R3 offline trial schedule in CSV on stdout."""

import csv
import random
import sys
from collections import Counter


def generate():
    profiles = ["Q", "M", "QQ1", "QQ", "QM"]
    r = random.Random(261226)
    seq = [[profiles[(k + i) % 5] for i in (0, 1, 4, 2, 3)] for k in range(5)]
    seq += [s[::-1] for s in seq]
    r.shuffle(seq)
    assert all(len(set(s)) == 5 for s in seq)
    assert all(set(Counter(s[i] for s in seq).values()) == {2} for i in range(5))
    adj = Counter(pair for s in seq for pair in zip(s, s[1:]))
    assert len(adj) == 20 and set(adj.values()) == {2}
    blocks = [[] for _ in range(10)]

    def put(b, mode, k, short="", offset="", rep=0):
        blocks[b % 10].append(
            dict(mode=mode, case=k, short_id=short, offset_ms=offset, rep=rep, seed=261226 + rep)
        )

    delays = [500, 2000, 5000]
    for d, domain in enumerate("ABCDEF"):
        for b in range(10):
            i = (b + 3 * d) % 10
            k = domain + ("%02d" % (i + 1))
            delay = delays[(b + d) % 3]
            sh = "T%02d" % (10 * ((d - b) % 6) + b + 1)
            put(b, "alone", k)
            put(b, "busy", k, sh, delay)
            put(b, "short", k, sh)
            if i < 2:
                put(b + 2, "revise", k, offset=delays[(i + d) % 3])
                put(b + 5, "missing", domain + str(11 + i))
            if i in (2, 3):
                put(b + 2, "cancel", k, offset=delays[(i + d) % 3])
            if i in (4, 5):
                for j in (1, 2):
                    put(b + 3 * j, "repeat", k, rep=j)
    out = []
    for b, (s, tests) in enumerate(zip(seq, blocks), 1):
        r.shuffle(tests)
        for pos, p in enumerate(s, 1):
            for ix, t in enumerate(tests, 1):
                out.append(
                    dict(trial_id=f"{b:02}-{pos}-{ix:02}-{p}", block=b, position=pos, profile=p, **t)
                )
    assert len(out) == 1200 and len({t["trial_id"] for t in out}) == 1200
    for p in profiles:
        a = [t for t in out if t["profile"] == p]
        assert Counter(t["mode"] for t in a) == dict(
            alone=60, busy=60, short=60, revise=12, missing=12, cancel=12, repeat=24
        )
        for m in ["busy", "revise", "cancel"]:
            z = [t for t in a if t["mode"] == m]
            assert Counter(t["offset_ms"] for t in z) == {dt: len(z) // 3 for dt in delays}
        assert len({t["short_id"] for t in a if t["mode"] == "busy"}) == 60
    return out


if __name__ == "__main__":
    out = generate()
    w = csv.DictWriter(sys.stdout, fieldnames=list(out[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(out)
