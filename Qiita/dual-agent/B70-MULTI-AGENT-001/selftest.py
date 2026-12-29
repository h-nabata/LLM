"""Offline only. No output is retained or routed to a model. Run with python3 -B selftest.py."""

import contextlib
import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from evaluation import score as s

d = Path(__file__).resolve().parent


def test(flag):
    if not flag:
        raise ValueError("failed selftest")


def check():
    manifest = d / "SHA256SUMS"
    if manifest.is_file():
        for line in manifest.read_text().splitlines():
            digest, name = line.split("  ", 1)
            test(hashlib.sha256((d / name).read_bytes()).hexdigest() == digest)
    raw = (d / "public/plan.csv").read_bytes()
    test(raw == subprocess.check_output([sys.executable, "-B", str(d / "make_plan.py")]))
    plan = list(csv.DictReader(io.StringIO(raw.decode())))
    questions = s.load("../public/cases.json")
    changes = s.load("../public/updates.json")
    shorts = s.load("../public/short.json")
    keys = s.load("keys.json")
    sk = s.load("short_keys.json")
    test(
        set(keys) == set(questions)
        and set(sk) == set(shorts)
        and len(keys) == 72
        and len(sk) == 60
        and len(changes) == 12
    )
    for k, x in keys.items():
        src = questions[k]
        test(set(src) == {"docs", "question", "title"} and ("revision" in x) == (k in changes))
        docs = set(src["docs"])
        test(docs == {"S" + str(i + 1) for i in range(len(docs))} and len(docs) <= 6)
        if k in changes:
            test(changes[k].split("の")[0] in docs and x["revision"]["answer"] != x["answer"])
        for y in [x] + ([x["revision"]] if k in changes else []):
            test(y["answer"] and all(len(set(e)) == len(e) and set(e) < docs for e in y["evidence"]))
            test(
                s.grade(json.dumps(dict(answer=y["answer"], evidence=y["evidence"][0])), y)
                == (True, True, True)
            )
    gold = {"answer": "07", "evidence": [["S2"]]}
    test(not s.grade("07 または 08", gold)[0])
    test(not s.grade('{"answer":"07","answer":"08","evidence":["S2"]}', gold)[0])
    test(s.grade("０７", gold) == (True, False, False))
    test(not s.grade("7", gold)[0])
    test(s.grade('{"answer":"07","evidence":["S1"]}', gold) == (True, True, False))
    test(s.grade('{"answer":"07","evidence":["S2","S2"]}', gold) == (True, False, False))
    test(not s.grade('{"answer":"07","note":"08"}', gold)[0])

    def record(p):
        m = p["mode"]
        a = int(p["offset_ms"] or 0)
        x = keys[p["case"]]
        if m == "revise":
            x = x["revision"]
        return dict(
            trial_id=p["trial_id"],
            main_raw=json.dumps(dict(answer=x["answer"], evidence=x["evidence"][0])),
            main_ms=30000,
            main_valid=True,
            short_raw=sk.get(p["short_id"]),
            short_ms=a + 2000,
            short_valid=True,
            injected_ms=a or None,
            stale=False,
            was_active=True,
            closed=True,
            observed=True,
        )

    for p in plan:

        def run(**kw):
            return s.score(p, dict(record(p), **kw), keys[p["case"]], sk.get(p["short_id"]))

        m = p["mode"]
        if m == "busy":
            test(run()["joint30"] == 1 and run(main_ms=30001)["joint30"] == 0)
            test(run(short_ms=int(p["offset_ms"]) + 2001)["joint30"] == 0)
            test(not run(injected_ms=None)["fast_short"] and not run(main_valid=False)["joint30"])
            test(run(main_ms=100)["joint30"] == 1 and run(short_ms=None)["joint30"] == 0)
        if m == "revise":
            test(
                run()["content"] == 1
                and not run(stale=True)["content"]
                and not run(main_ms=1)["content"]
            )
        if m == "cancel":
            test(
                run()["cancel_pass"] == 1
                and not run(stale=True)["cancel_pass"]
                and not run(injected_ms=None)["cancel_pass"]
            )
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "synthetic.jsonl"
        for n in [1200, 1199, 1201]:
            f.write_text(
                "".join(json.dumps(record(p)) + "\n" for p in (plan + plan[:1])[:n]), encoding="utf8"
            )
            dest = Path(t) / str(n)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    s.main(f, dest)
            except ValueError as err:
                test(n == 1201 and "duplicate" in str(err))
                continue
            rep = json.loads((dest / "summary.json").read_text())
            test(
                n != 1201 and len(rep["missing"]) == 1200 - n and rep["counts"]["busy"]["QM"]["n"] == 60
            )
            if n == 1200:
                test(all(row["both"] == 60 and row["difference_pp"] == 0 for row in rep["paired"]))
                test(
                    all(
                        rep["counts"]["busy"][p]["joint30"] == 60 for p in ("Q", "M", "QQ1", "QM", "QQ")
                    )
                )
    print(
        "PASS: offline fixtures only, 72 cases, 12 updates, 60 short questions, 1200 planned trials. No inference."
    )


if __name__ == "__main__":
    check()
