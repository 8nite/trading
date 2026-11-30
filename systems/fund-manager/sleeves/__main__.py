"""Allow `python -m sleeves` to invoke the CLI in __init__.py.

The CLI logic lives in __init__.py under `if __name__ == "__main__"`. This
file re-executes __init__.py's main with the current argv.
"""
import sys
from sleeves import (  # noqa: F401
    MomentumSleeve, CatalystSleeve, ValueSleeve, MacroTiltSleeve,
    default_sleeves, PortfolioAggregator, AggregatorConfig,
    attribute_pnl_by_sleeve, format_sleeve_status,
    AggregatedOrder, SleeveCandidate,
)

# Re-invoke the CLI block
if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="FundManager sleeve framework")
    parser.add_argument("--sleeves", action="store_true", help="List default sleeves")
    parser.add_argument("--attribution", action="store_true", help="Show P&L by sleeve")
    parser.add_argument("--status", action="store_true", help="Telegram-style status block")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    if args.sleeves:
        sleeves = default_sleeves()
        if args.json:
            print(json.dumps([{
                "name": s.name,
                "capital_weight": s.capital_weight,
                "holding_period_days": s.holding_period_days,
                "description": s.description,
            } for s in sleeves], indent=2))
        else:
            for s in sleeves:
                print(f"{s.name:10} {s.capital_weight:.0%}  hold={s.holding_period_days}d  {s.description}")
    elif args.attribution or args.status:
        attr = attribute_pnl_by_sleeve()
        if args.json:
            print(json.dumps({k: dict(v) for k, v in attr.items()}, indent=2))
        else:
            print(format_sleeve_status())
    else:
        parser.print_help()
        sys.exit(1)
