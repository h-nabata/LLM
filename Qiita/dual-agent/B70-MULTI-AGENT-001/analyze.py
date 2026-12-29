"""Rebuild summary and paired reports from three delivered-answer ledgers."""

import argparse
import csv
import json
import math
import statistics
from pathlib import Path

from evaluation import score
from run import CONDITIONS, PROFILES


def table(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def latency(values):
    sec = sorted(x / 1000 for x in values)
    if not sec:
        return None, None
    return round(statistics.median(sec), 4), round(sec[math.ceil(0.95 * len(sec)) - 1], 4)


def summarize(cond, profile, counts, rows, raw, costs):
    own = [r for r in rows if r["profile"] == profile]
    alone = [r for r in own if r["mode"] == "alone"]
    busy = [r for r in own if r["mode"] == "busy"]

    def n(mode, metric):
        return counts[mode][profile][metric]

    correct, correct95 = latency([float(r["main_ms"]) for r in alone if r["content"] == "1"])
    short, short95 = latency(
        [float(r["short_ms"]) - int(r["offset_ms"]) for r in busy if r["short_ms"]]
    )

    def cost(items, divisor=1, places=4):
        if costs is None or not divisor:
            return None
        return round(sum(float(costs[r["trial_id"]]["Wh"]) for r in items) / divisor, places)

    def extra(field):
        return sum(int(costs[r["trial_id"]][field]) for r in alone) if costs else None

    missing = sum(
        raw[r["trial_id"]]["main_valid"] is not True
        for r in own
        if r["mode"] not in ("short", "cancel")
    )
    return dict(
        condition=cond,
        profile=profile,
        content=n("alone", "content"),
        grounded=n("alone", "grounded"),
        by30=n("alone", "by30"),
        grounded30=n("alone", "grounded30"),
        short2=n("short", "fast_short"),
        busy2=n("busy", "fast_short"),
        busy30=n("busy", "by30"),
        joint=n("busy", "joint30"),
        joint_grounded=n("busy", "joint_grounded30"),
        correct_s=correct,
        correct_p95=correct95,
        busy_short_s=short,
        busy_short_p95=short95,
        Wh240=cost(own, 1, 3),
        Wh_alone_success=cost(alone, n("alone", "by30")),
        Wh_joint_success=cost(busy, n("busy", "joint30")),
        missing=missing,
        revise=n("revise", "by30"),
        missing_info=n("missing", "by30"),
        cancel_active=n("cancel", "cancel_active"),
        cancel_pass=n("cancel", "cancel_pass"),
        tokens_completed_alone=extra("completed_tokens"),
        delegated=extra("delegated"),
    )


def analyze(src, dest):
    if (src / "run.json").exists() and json.loads((src / "run.json").read_text()).get("demo"):
        raise ValueError("DEMO rows are fixtures. Use verify.py or reference/ for scoring.")
    dest.mkdir(parents=True, exist_ok=False)
    summaries = []
    for cond in CONDITIONS:
        path = src / (cond + ".jsonl")
        out = dest / cond
        score.main(path, out)
        report = json.loads((out / "summary.json").read_text())
        if report["missing"]:
            raise ValueError("Incomplete trial set, see summary.json")
        with path.open(encoding="utf-8") as f:
            raw = {r["trial_id"]: r for r in map(json.loads, f)}
        aux = src / (cond + ".costs.csv")
        costs = {r["trial_id"]: r for r in table(aux)} if aux.exists() else None
        scored = table(out / "scored.csv")
        for profile in PROFILES:
            summaries.append(summarize(cond, profile, report["counts"], scored, raw, costs))
    with (dest / "overview.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)
    print("Wrote", dest / "overview.csv")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("new_output", type=Path)
    args = p.parse_args()
    analyze(args.input, args.new_output)
