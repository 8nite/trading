"""Allow `python -m macro.events` to invoke the CLI in events.py."""
import sys
from macro.events import (  # noqa: F401
    get_upcoming_events, daily_brief, on_demand_event, black_swan_scan,
    pre_event_hedge_alert, MacroEvent, FOMC_DATES,
)

if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="FundManager macro events")
    parser.add_argument("--upcoming", action="store_true", help="List upcoming events")
    parser.add_argument("--brief", action="store_true", help="Print daily brief")
    parser.add_argument("--event", help="On-demand analysis of a named event")
    parser.add_argument("--black-swan", action="store_true", help="Run black-swan scan")
    parser.add_argument("--pre-event-alert", action="store_true",
                        help="Print pre-event hedge alert (empty if no event in window)")
    parser.add_argument("--days", type=int, default=7, help="Lookahead days")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    if args.upcoming:
        events = get_upcoming_events(lookahead_days=args.days)
        if args.json:
            print(json.dumps([e.to_dict() for e in events], indent=2))
        else:
            for e in events:
                print(e.format_telegram())
    elif args.brief:
        print(daily_brief(lookahead_days=args.days))
    elif args.event:
        print(on_demand_event(args.event))
    elif args.black_swan:
        alerts = black_swan_scan()
        if not alerts:
            print("✅ No black-swan signatures detected.")
        else:
            for a in alerts:
                print(a)
                print()
    elif args.pre_event_alert:
        msg = pre_event_hedge_alert()
        print(msg if msg else "(no pre-event alert; no qualifying event in window)")
    else:
        parser.print_help()
        sys.exit(1)
