#!/usr/bin/env python3
"""Extend preservation-record/wti-backfill-breaks.json with the 2026-region
hole-inventory disclosure block (VAL-DATA-021 addendum, feature
m1-wti-2026-holes-disclosure).

Reads the toolchain artifact ~/.cache/wti-backfill/holes-2026.json (produced by
`wti_backfill.cli holes2026`) and writes `holes_2026_disclosure` as an ADDITIVE
top-level key. Every pre-existing key/value is carried over unchanged.
"""
from __future__ import annotations

import json
import os
import sys

BREAKS = os.path.expanduser(
    "~/trading-dashboard/artifacts/backtests/preservation-record/wti-backfill-breaks.json")
HOLES = os.path.expanduser("~/.cache/wti-backfill/holes-2026.json")


def main() -> int:
    holes = json.load(open(HOLES))
    with open(BREAKS) as fh:
        base = json.load(fh)

    if "holes_2026_disclosure" in base:
        print("breaks.json already contains holes_2026_disclosure — replacing it "
              "with the current derivation", file=sys.stderr)
        base.pop("holes_2026_disclosure")

    v = holes["validator_round1_comparable"]
    reg = holes["region"]
    tot = holes["totals"]

    worst_rows = []
    for x in holes["worst_weekdays"]:
        worst_rows.append([
            x["date"], x["dow"], x["rows"], x["missing_minutes"], x["holes"]])

    micro_days = []
    for x in holes["days"]:
        if x["micro_gaps"]:
            micro_days.append([x["date"], x["micro_gaps"]])

    block = {
        "_meta": {
            "added_by": "feature m1-wti-2026-holes-disclosure (VAL-DATA-021 fix)",
            "derived_with": ("cd ~/signal-algo-trade/scripts/wti-backfill && "
                             ".venv/bin/python -m wti_backfill.cli holes2026"),
            "source_file": holes["source_file"],
            "generated_at_utc": holes["generated_at_utc"],
            "merge_innocence": holes["merge_innocence"],
            "classifier": holes["classifier"],
            "minute_conventions": {
                "strict": "missing minutes strictly between consecutive present stamps "
                          "(primary convention below)",
                "elapsed": "gap span end-start (validation round-1 audit convention; the "
                           "+1 min per hole plus the 2026-07-02 22:58->23:03 boundary case "
                           "(4 strict / 5 elapsed) is why this roll-up reads 45 / 16,020 "
                           "while the strict tally reads 44 / 15,963 on the same data)",
            },
        },
        "region": {
            **reg,
            "note": "region = first day with rows on/after the 2026-04-01 seam .. last day "
                    "with rows (merged-series live tail at derivation time)",
            "absent_weekdays_in_region": holes["absent_weekdays"],
        },
        "rollup_strict_convention": {
            "affected_weekdays": tot["affected_weekdays"],
            "hole_minutes_on_affected_weekdays": tot["hole_minutes_on_affected_weekdays"],
            "all_hole_minutes_including_saturday_stubs": tot["all_hole_minutes"],
        },
        "rollup_validation_round1_convention": {
            "window": v["window"],
            "convention": v["convention"],
            "affected_weekdays": v["affected_weekdays"],
            "total_minutes": v["total_minutes"],
            "dates": v["dates"],
        },
        "micro_dropouts": {
            "definition": holes["classifier"]["micro_dropout"],
            "gap_count": holes["micro_total"]["gap_count"],
            "minutes": holes["micro_total"]["minutes"],
            "days_with_micro_gaps": holes["micro_total"]["days_with_micro_gaps"],
            "recurring_pattern": "23:53->23:55 (and other late-night 23:5x) dropouts recur "
                                 "across the region; full per-day lists below",
            "per_day": micro_days,
        },
        "worst_weekdays_all_44": worst_rows,
        "affected_weekday_dates": holes["affected_weekday_dates"],
        "affected_non_weekday_days": [
            [x["date"], x["dow"], x["rows"], x["missing_minutes"], x["holes"]]
            for x in holes["days"]
            if x["dow"] >= 5 and x.get("affected")
        ],
    }
    base["holes_2026_disclosure"] = block
    tmp = BREAKS + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(base, fh, indent=1)
    os.replace(tmp, BREAKS)
    print(f"extended {BREAKS}")
    print(f"  affected weekdays (strict): {tot['affected_weekdays']} "
          f"/ {reg['weekdays_with_rows']} rows-present weekdays")
    print(f"  hole minutes (strict): {tot['hole_minutes_on_affected_weekdays']}")
    print(f"  validation-round-1 comparable: {v['affected_weekdays']} weekdays "
          f"/ {v['total_minutes']} min over {v['window']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
