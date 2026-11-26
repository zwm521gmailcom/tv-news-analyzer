#!/usr/bin/env python3
"""CLI for one intelligence reasoning run.

    venv/bin/python3 scripts/run_intel_cycle.py prepare [--date YYYY-MM-DD] [--cutoff TS]
    venv/bin/python3 scripts/run_intel_cycle.py reason  --run-id ID
    venv/bin/python3 scripts/run_intel_cycle.py commit  --run-id ID [--result PATH]
    venv/bin/python3 scripts/run_intel_cycle.py status  --run-id ID
    venv/bin/python3 scripts/run_intel_cycle.py run     [--date YYYY-MM-DD]

Exit codes are distinct so an external scheduler can react differently:
    0 ok · 2 bad usage · 3 prepare failed · 4 inference failed
    5 validation/commit failed · 6 missing artifact

Inference needs the proxy on a mainland-China network:
    HTTP_PROXY=http://127.0.0.1:7897 HTTPS_PROXY=http://127.0.0.1:7897
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BJT = timezone(timedelta(hours=8))


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    from pipeline import intel_cycle

    parser = argparse.ArgumentParser(description="Intelligence narrative cycle")
    parser.add_argument("command",
                        choices=("prepare", "reason", "commit", "status", "run", "sweep"))
    parser.add_argument("--run-id")
    parser.add_argument("--date", help="business date YYYY-MM-DD (Asia/Shanghai)")
    parser.add_argument("--cutoff", type=int, help="input cutoff unix timestamp")
    parser.add_argument("--result", help="explicit result.json path for commit")
    args = parser.parse_args(argv)

    business_date = args.date or datetime.now(BJT).strftime("%Y-%m-%d")
    cutoff = args.cutoff if args.cutoff is not None else int(time.time())

    if args.command == "sweep":
        out = intel_cycle.sweep_expired_scenarios()
        _emit(out)
        return 0 if out.get("ok") else 5

    if args.command == "prepare":
        out = intel_cycle.prepare_run(business_date=business_date, input_cutoff=cutoff)
        _emit(out)
        return 0 if out.get("ok") else 3

    if args.command in ("reason", "commit", "status"):
        if not args.run_id:
            _emit({"ok": False, "error": "--run-id is required"})
            return 2
        if args.command == "reason":
            out = intel_cycle.reason_run(args.run_id)
            _emit(out)
            return 0 if out.get("ok") else 4
        if args.command == "commit":
            out = intel_cycle.commit_run(args.run_id, result_path=args.result)
            _emit(out)
            if out.get("ok"):
                return 0
            return 6 if out.get("error") in ("task_not_found", "result_not_found") else 5
        out = intel_cycle.run_status(args.run_id)
        _emit(out)
        return 0

    # run: prepare → reason → commit
    prepared = intel_cycle.prepare_run(business_date=business_date, input_cutoff=cutoff)
    if not prepared.get("ok"):
        _emit(prepared)
        return 3
    run_id = prepared["run_id"]
    reasoned = intel_cycle.reason_run(run_id)
    if not reasoned.get("ok"):
        _emit({"stage": "reason", **reasoned})
        return 4
    committed = intel_cycle.commit_run(run_id)
    _emit({"stage": "commit", "prepare": prepared, "reason": reasoned, **committed})
    return 0 if committed.get("ok") else 5


if __name__ == "__main__":
    raise SystemExit(main())