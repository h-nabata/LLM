"""Offline data, ordering, prompt flow, and reference-result verification."""

import asyncio
import json
import tempfile
from pathlib import Path

import analyze
import integrity
import run
import selftest
from client import Client


async def routing():
    clients = {k: Client(k, {"model": "fixture"}, True) for k in ("Q", "M", "Q2")}
    for profile in run.PROFILES:
        row = next(r for r in run.PLAN if r["profile"] == profile and r["mode"] == "alone")
        trial = run.Trial("role", row, clients)
        assert (await trial.run())["main_valid"]
        calls = [(e["part"], e["effort"]) for e in trial.events if e["kind"] == "sent"]
        assert calls == (
            [("direct", "xhigh")]
            if profile in ("Q", "M")
            else [("route", "low"), ("analysis", "xhigh"), ("report", "low")]
        )
    for mode in ("busy", "cancel", "revise", "short"):
        row = next(r for r in run.PLAN if r["profile"] == "QM" and r["mode"] == mode)
        fast = dict(row, offset_ms="1" if mode != "short" else "")
        trial = run.Trial("role", fast, clients)
        result = await trial.run()
        if mode in ("busy", "short"):
            assert result["short_valid"]
        if mode == "cancel":
            assert result["closed"] and not result["observed"]
        if mode == "revise":
            assert result["main_valid"] and trial.version == 2


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("remove -O")
    integrity.verify()
    selftest.check()
    order = analyze.table(run.PUB / "order.csv")
    assert [(i["sequence"], i["condition"], i["trial_id"]) for i in order] == [
        (str(n), cond, r["trial_id"]) for n, (cond, r) in enumerate(run.schedule(), 1)
    ]
    asyncio.run(routing())
    src = run.BASE / "reference"
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "scored"
        analyze.analyze(src, dest)
        for cond in run.CONDITIONS:
            assert json.loads((src / (cond + ".summary.json")).read_text()) == json.loads(
                (dest / cond / "summary.json").read_text()
            )
        assert analyze.table(src / "overview.csv") == analyze.table(dest / "overview.csv")
    print("PASS: 3600 scored trials, 15 overview rows and all paired summaries reproduced.")
