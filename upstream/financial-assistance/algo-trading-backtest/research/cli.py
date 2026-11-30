"""Factor Research CLI

Usage:
    python -m research --refresh [--days 7] [--max 20] [--dry-run]
    python -m research --list [--sector technology] [--style momentum] [--days 30]
    python -m research --show <arxiv_id>
    python -m research --context --sector technology --style momentum
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger

log = get_logger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Factor research (arXiv q-fin.* papers)")
    sub = parser.add_mutually_exclusive_group(required=True)
    sub.add_argument("--refresh", action="store_true",
                     help="Fetch + extract + save recent papers (cron use)")
    sub.add_argument("--list", action="store_true",
                     help="List cached factors (filter by sector/style)")
    sub.add_argument("--show", metavar="ARXIV_ID",
                     help="Show one cached factor by arxiv id")
    sub.add_argument("--context", action="store_true",
                     help="Print the formatted context block (for debate prompt)")

    parser.add_argument("--days", type=int, default=7, help="Days back (refresh: 7; list: 30)")
    parser.add_argument("--max", type=int, default=20, help="Max papers to process (refresh)")
    parser.add_argument("--sector", default="", help="Sector filter (e.g. technology)")
    parser.add_argument("--style", default="", help="Style filter (e.g. momentum)")
    parser.add_argument("--category", default="", help="Exact category (e.g. momentum)")
    parser.add_argument("--min-confidence", type=float, default=0.0)
    parser.add_argument("--limit", type=int, default=20, help="Limit for --list")
    parser.add_argument("--dry-run", action="store_true", help="Fetch + parse but skip LLM + save")
    parser.add_argument("--json", action="store_true", help="Output full JSON")
    args = parser.parse_args()

    if args.refresh:
        from .orchestrator import refresh_recent_papers
        stats = refresh_recent_papers(
            days_back=args.days, max_papers=args.max, dry_run=args.dry_run,
        )
        if args.json:
            print(json.dumps(stats, indent=2))
        else:
            print(f"Refresh complete: {stats}")
        sys.exit(0 if stats["errors"] == 0 else 1)

    if args.list:
        from .storage import list_factors
        factors = list_factors(
            sector=args.sector, style=args.style, category=args.category,
            days_back=args.days, limit=args.limit, min_confidence=args.min_confidence,
        )
        if args.json:
            print(json.dumps(factors, indent=2, default=str))
        else:
            print(f"Found {len(factors)} factor(s)")
            for f in factors:
                print(f"\n--- {f.get('arxiv_id')}: {f.get('name', '?')} ---")
                print(f"  category: {f.get('category', '?')} | asset: {f.get('asset_class', '?')}")
                print(f"  conf: {f.get('confidence', 0):.2f} | extracted: {f.get('extracted_at', '?')[:19]}")
                if f.get("signal_construction"):
                    print(f"  signal: {f['signal_construction'][:200]}")
                if f.get("reported_sharpe") is not None:
                    print(f"  reported: Sharpe={f['reported_sharpe']:+.2f}, period={f.get('reported_period', '?')}")
                if f.get("regime_notes"):
                    print(f"  regime: {f['regime_notes'][:200]}")
        sys.exit(0)

    if args.show:
        from .storage import get_factor
        rec = get_factor(args.show)
        if not rec:
            print(f"No record for {args.show}")
            sys.exit(1)
        rec.pop("_id", None)
        if args.json:
            print(json.dumps(rec, indent=2, default=str))
        else:
            print(f"\n=== {rec.get('arxiv_id')}: {rec.get('name', '?')} ===")
            print(f"Title: {rec.get('title', '?')}")
            print(f"Authors: {', '.join((rec.get('authors') or [])[:3])}")
            print(f"Category: {rec.get('category', '?')} | Asset: {rec.get('asset_class', '?')}")
            print(f"Confidence: {rec.get('confidence', 0):.2f} | Extracted: {rec.get('extracted_at', '?')[:19]}")
            if rec.get("summary"):
                print(f"\nSummary: {rec['summary']}")
            if rec.get("signal_construction"):
                print(f"\nSignal: {rec['signal_construction']}")
            if rec.get("reported_sharpe") is not None:
                print(f"\nReported: Sharpe={rec['reported_sharpe']:+.2f}, period={rec.get('reported_period')}")
            if rec.get("key_findings"):
                print(f"\nKey findings:")
                for kf in rec["key_findings"]:
                    print(f"  - {kf}")
            if rec.get("limitations"):
                print(f"\nLimitations:")
                for lm in rec["limitations"]:
                    print(f"  - {lm}")
            if rec.get("regime_notes"):
                print(f"\nRegime: {rec['regime_notes']}")
        sys.exit(0)

    if args.context:
        from .storage import get_factor_research_context
        ctx = get_factor_research_context(
            sector=args.sector, style=args.style,
            days_back=args.days, max_factors=args.limit,
        )
        if args.json:
            print(json.dumps(ctx, indent=2, default=str))
        else:
            print(ctx.get("summary_text", "Factor research: unavailable"))
        sys.exit(0)


if __name__ == "__main__":
    main()
