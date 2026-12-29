"""Offline reference scorer. Standard library, Python 3.11+. Inputs must reflect real, delivered messages."""

import csv
import json
import math
import random
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load(file):
    return json.loads((ROOT / file).read_text(encoding="utf8"))


def unique(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("duplicate key " + k)
        d[k] = v
    return d


def norm(s):
    return unicodedata.normalize("NFKC", s).strip() if isinstance(s, str) else None


def grade(raw, key):
    # Bare exact answer gets content credit only. No substring or number search.
    try:
        obj = json.loads(raw, object_pairs_hook=unique)
    except (TypeError, ValueError, RecursionError):
        obj = None
    if not isinstance(obj, dict):
        return norm(raw) == norm(key["answer"]), False, False
    if set(obj) - {"answer", "evidence"} or not isinstance(obj.get("answer"), str):
        return False, False, False
    es = obj.get("evidence")
    valid = (
        isinstance(es, list)
        and bool(es)
        and all(isinstance(x, str) and x in {"S1", "S2", "S3", "S4", "S5", "S6"} for x in es)
        and len(set(es)) == len(es)
    )
    good = valid and any(set(es) == set(y) for y in key["evidence"])
    return norm(obj["answer"]) == norm(key["answer"]), valid, good


def tm(r, k):
    v = r.get(k)
    if v is not None and (type(v) not in (int, float) or not math.isfinite(v) or v < 0):
        raise ValueError("invalid " + k)
    return v


def score(p, r, key, sk):
    m = p["mode"]
    delay = int(p["offset_ms"] or 0)
    t = tm(r, "main_ms")
    s = tm(r, "short_ms")
    a = tm(r, "injected_ms")
    injected = a is not None and delay <= a <= 120000
    if m == "revise":
        key = key["revision"]
    ok, fmt, ev = grade(r.get("main_raw"), key)
    if m in ("short", "cancel"):
        ok = fmt = ev = False
    if m == "revise":
        ok = ok and injected and t is not None and t >= a and r.get("stale") is False
    ok = ok and t is not None and t <= 120000 and r.get("main_valid") is True
    sh = (
        m in ("short", "busy")
        and isinstance(sk, str)
        and r.get("short_valid") is True
        and norm(r.get("short_raw")) == norm(sk)
        and s is not None
        and s <= 120000
    )
    if m == "busy":
        sh = sh and injected and s >= a
    fast = sh and s - delay <= 2000
    cancel = (
        m == "cancel"
        and injected
        and r.get("stale") is False
        and r.get("closed") is True
        and r.get("observed") is True
        and r.get("was_active") is True
    )
    d = {
        **p,
        "logged": int(bool(r)),
        "format": int(fmt),
        "content": int(ok),
        "grounded": int(ok and ev),
        "short_ok": int(sh),
        "fast_short": int(fast),
        "joint30": int(m == "busy" and fast and ok and t <= 30000),
        "main_ms": t,
        "short_ms": s,
        "injected_ms": a,
        "jitter_ms": a - delay if a is not None else None,
        "cancel_active": int(m == "cancel" and injected and r.get("was_active") is True),
        "cancel_pass": int(cancel),
        "stale": r.get("stale"),
        "after_change_ms": t - a if m == "revise" and injected and t is not None and t >= a else None,
    }
    for sec in (5, 10, 20, 30, 40, 60):
        d["by" + str(sec)] = int(ok and t <= 1000 * sec)
    d["grounded30"] = int(d["by30"] and ev)
    d["joint_grounded30"] = int(d["joint30"] and ev)
    return d


def analyze(rows):
    out = {}
    for m in ("alone", "busy", "short", "missing", "revise", "cancel", "repeat"):
        out[m] = {}
        for p in ("Q", "M", "QQ1", "QQ", "QM"):
            a = [r for r in rows if r["mode"] == m and r["profile"] == p]
            metrics = ["logged"]
            if m not in ("short", "cancel"):
                metrics += [
                    "content",
                    "format",
                    "grounded",
                    "grounded30",
                    "by5",
                    "by10",
                    "by20",
                    "by30",
                    "by40",
                    "by60",
                ]
            if m in ("busy", "short"):
                metrics += ["short_ok", "fast_short"]
            if m == "busy":
                metrics += ["joint30", "joint_grounded30"]
            if m == "cancel":
                metrics += ["cancel_active", "cancel_pass"]
            out[m][p] = {"n": len(a), **{v: sum(r[v] for r in a) for v in metrics}}
    return out


def pairs(rows):
    # Same stratified resampling indices for all comparisons. One primary record per case.
    rr = random.Random(112233)
    samples = [[10 * g + rr.randrange(10) for g in range(6) for i in range(10)] for _ in range(5000)]
    out = []
    for m, measure in [
        ("alone", "by30"),
        ("alone", "content"),
        ("busy", "joint30"),
        ("alone", "grounded30"),
        ("busy", "joint_grounded30"),
    ]:
        d = {(r["profile"], r["case"]): r[measure] for r in rows if r["mode"] == m}
        ks = sorted(k for p, k in d if p == "Q")
        if len(ks) != 60:
            raise ValueError("bad case count")
        for a, b in [("QM", "QQ"), ("QQ", "QQ1"), ("QQ", "Q"), ("QM", "Q"), ("QM", "M")]:
            delta = [d[a, k] - d[b, k] for k in ks]
            blocks = {r["case"]: int(r["block"]) for r in rows if r["mode"] == m and r["profile"] == a}
            leave = [
                100 * sum(x for x, k in zip(delta, ks) if blocks[k] != j) / 54 for j in range(1, 11)
            ]
            boot = sorted(sum(delta[i] for i in sample) for sample in samples)
            out.append(
                dict(
                    mode=m,
                    measure=measure,
                    left=a,
                    right=b,
                    left_only=delta.count(1),
                    right_only=delta.count(-1),
                    both=sum(d[a, k] and d[b, k] for k in ks),
                    neither=sum(not (d[a, k] or d[b, k]) for k in ks),
                    difference_pp=100 * sum(delta) / 60,
                    drop_one_block_pp=leave,
                    interval_pp=[100 * boot[j] / 60 for j in (124, 4874)],
                )
            )
    return out


def main(path, dst):
    with (ROOT.parent / "public/plan.csv").open(encoding="utf8") as f:
        plan = list(csv.DictReader(f))
    ids = {p["trial_id"] for p in plan}
    if len(plan) != 1200 or len(ids) != len(plan):
        raise ValueError("bad plan")
    keys = load("keys.json")
    short = load("short_keys.json")
    if any(
        not isinstance(short.get(p["short_id"]), str) for p in plan if p["mode"] in ("busy", "short")
    ):
        raise ValueError("missing short key")
    logs = {}
    with open(path, encoding="utf8") as f:
        for line in f:
            r = json.loads(line, object_pairs_hook=unique)
            k = r["trial_id"]
            if k not in ids or k in logs:
                raise ValueError("unknown or duplicate trial " + k)
            logs[k] = r
    rows = [
        score(p, logs.get(p["trial_id"], {}), keys[p["case"]], short.get(p["short_id"])) for p in plan
    ]
    report = {
        "status": "INCOMPLETE" if len(logs) != len(ids) else "ALL_ROWS_PRESENT",
        "n_logged": len(logs),
        "missing": sorted(ids - set(logs)),
        "counts": analyze(rows),
        "paired": pairs(rows),
    }
    dest = Path(dst)
    dest.mkdir(parents=True, exist_ok=False)
    with (dest / "scored.csv").open("w", encoding="utf8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (dest / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(report["status"], len(logs), "of", len(ids))


if __name__ == "__main__":
    main(*sys.argv[1:])
