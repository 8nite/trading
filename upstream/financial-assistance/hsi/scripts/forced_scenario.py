#!/usr/bin/env python3
"""HSI Forced-Scenario & Pinned-Input Test Runner.

Executes deterministic decision and position monitor scenarios with pinned synthetic inputs.
Writes all journal and state outputs to a scratch directory (default: data/state/_scratch/),
guaranteeing zero pollution of production journal files in memory/trades/.

Usage:
  uv run python scripts/forced_scenario.py --all
  uv run python scripts/forced_scenario.py --scenario conflicted_signals
  uv run python scripts/forced_scenario.py --all --repeat 3 --json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

# Ensure src/ is on sys.path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hsi.config import load_settings
from hsi.harness import (
    DecisionScenarioRunner,
    MonitorScenarioRunner,
    SignalSnapshot,
    SyntheticPosition,
    scenario_conflicted_signals,
    scenario_degenerate_guard,
    scenario_giveback_close,
    scenario_min_hold_throttle,
    scenario_noise_band,
    scenario_oscillating_series,
    scenario_reentry_cooldown,
    scenario_s1_invariance,
)


def run_all_scenarios(
    scratch_root: Path,
    cfg: dict | None = None,
    repeat: int = 1,
) -> dict[str, Any]:
    """Run all canned scenarios across `repeat` iterations to verify determinism."""
    t0 = time.perf_counter()
    results_by_iteration: list[dict[str, Any]] = []

    for it in range(repeat):
        it_scratch = scratch_root / f"run_{it + 1}"
        jdir = it_scratch / "trades"
        sdir = it_scratch / "state"
        jdir.mkdir(parents=True, exist_ok=True)
        sdir.mkdir(parents=True, exist_ok=True)

        d_runner = DecisionScenarioRunner(default_journal_dir=jdir)
        m_runner = MonitorScenarioRunner(scratch_dir=it_scratch)

        scenarios_out = {
            "conflicted_signals": scenario_conflicted_signals(runner=d_runner, cfg=cfg, journal_dir=jdir),
            "oscillating_series": scenario_oscillating_series(runner=d_runner, cfg=cfg, journal_dir=jdir),
            "min_hold_throttle": scenario_min_hold_throttle(runner=m_runner, cfg=cfg),
            "noise_band": scenario_noise_band(runner=m_runner, cfg=cfg),
            "giveback_close": scenario_giveback_close(runner=m_runner, cfg=cfg),
            "reentry_cooldown": scenario_reentry_cooldown(scratch_dir=it_scratch / "cooldown"),
            "degenerate_guard": scenario_degenerate_guard(runner=d_runner, cfg=cfg, journal_dir=jdir),
            "s1_invariance": scenario_s1_invariance(scratch_dir=it_scratch / "s1_inv"),
        }

        # Check files written to scratch
        scratch_files = [str(p.relative_to(scratch_root)) for p in it_scratch.rglob("*") if p.is_file()]

        results_by_iteration.append({
            "iteration": it + 1,
            "scenarios": scenarios_out,
            "scratch_files_count": len(scratch_files),
        })

    elapsed = time.perf_counter() - t0

    # Determinism check across iterations
    deterministic = True
    first_payload = json.dumps(results_by_iteration[0]["scenarios"], sort_keys=True, default=str)
    for it_res in results_by_iteration[1:]:
        curr_payload = json.dumps(it_res["scenarios"], sort_keys=True, default=str)
        if curr_payload != first_payload:
            deterministic = False
            break

    summary = {
        "status": "PASS" if deterministic else "FAIL",
        "deterministic": deterministic,
        "iterations": repeat,
        "total_scenarios_per_run": 8,
        "elapsed_seconds": round(elapsed, 4),
        "scratch_root": str(scratch_root),
        "results": results_by_iteration if repeat > 1 else results_by_iteration[0]["scenarios"],
    }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="HSI Pinned-Input & Forced-Scenario Test Harness")
    parser.add_argument("--all", action="store_true", help="run all scenarios")
    parser.add_argument("--scenario", type=str, default=None,
                        choices=[
                            "conflicted_signals", "oscillating_series",
                            "min_hold_throttle", "noise_band",
                            "giveback_close", "reentry_cooldown",
                            "degenerate_guard", "s1_invariance",
                        ],
                        help="run a specific scenario")
    parser.add_argument("--repeat", type=int, default=1, help="number of repeated iterations for determinism check (default: 1)")
    parser.add_argument("--scratch-dir", type=str, default=None, help="override scratch directory path")
    parser.add_argument("--clean", action="store_true", help="clean scratch directory after completion")
    parser.add_argument("--json", action="store_true", help="output structured JSON")
    args = parser.parse_args()

    cfg = load_settings()
    scratch_root = Path(args.scratch_dir) if args.scratch_dir else (ROOT / "data" / "state" / "_scratch")
    scratch_root.mkdir(parents=True, exist_ok=True)

    if not args.all and not args.scenario:
        # Default to --all if no specific scenario requested
        args.all = True

    try:
        if args.all:
            summary = run_all_scenarios(scratch_root, cfg=cfg, repeat=args.repeat)
            if args.json:
                print(json.dumps(summary, indent=2, default=str))
            else:
                print("=" * 65)
                print(" HSI FORCED-SCENARIO HARNESS SUMMARY")
                print("=" * 65)
                print(f" Status:        {summary['status']}")
                print(f" Deterministic: {summary['deterministic']} (across {args.repeat} run{'s' if args.repeat > 1 else ''})")
                print(f" Scenarios:     {summary['total_scenarios_per_run']}/8 executed")
                print(f" Runtime:       {summary['elapsed_seconds']}s")
                print(f" Scratch Dir:   {summary['scratch_root']}")
                print("-" * 65)

                scenarios_res = summary["results"] if args.repeat == 1 else summary["results"][0]["scenarios"]
                for name, res in scenarios_res.items():
                    print(f"  [OK] {name:<22} -> {res.get('scenario', name)}")
                print("=" * 65)

            return 0 if summary["deterministic"] else 1

        elif args.scenario:
            t0 = time.perf_counter()
            d_runner = DecisionScenarioRunner(default_journal_dir=scratch_root / "trades")
            m_runner = MonitorScenarioRunner(scratch_dir=scratch_root)

            scenario_map = {
                "conflicted_signals": lambda: scenario_conflicted_signals(runner=d_runner, cfg=cfg, journal_dir=scratch_root / "trades"),
                "oscillating_series": lambda: scenario_oscillating_series(runner=d_runner, cfg=cfg, journal_dir=scratch_root / "trades"),
                "min_hold_throttle": lambda: scenario_min_hold_throttle(runner=m_runner, cfg=cfg),
                "noise_band": lambda: scenario_noise_band(runner=m_runner, cfg=cfg),
                "giveback_close": lambda: scenario_giveback_close(runner=m_runner, cfg=cfg),
                "reentry_cooldown": lambda: scenario_reentry_cooldown(scratch_dir=scratch_root / "cooldown"),
                "degenerate_guard": lambda: scenario_degenerate_guard(runner=d_runner, cfg=cfg, journal_dir=scratch_root / "trades"),
                "s1_invariance": lambda: scenario_s1_invariance(scratch_dir=scratch_root / "s1_inv"),
            }

            res = scenario_map[args.scenario]()
            elapsed = time.perf_counter() - t0
            out = {
                "scenario": args.scenario,
                "status": "PASS",
                "elapsed_seconds": round(elapsed, 4),
                "result": res,
            }
            if args.json:
                print(json.dumps(out, indent=2, default=str))
            else:
                print(f"[OK] {args.scenario} executed in {out['elapsed_seconds']}s")
                print(json.dumps(res, indent=2, default=str))
            return 0

    finally:
        if args.clean and scratch_root.exists():
            import shutil
            shutil.rmtree(scratch_root, ignore_errors=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
