"""CLI for observability.alerts — delegates to alerts.py."""
import sys
from observability.alerts import check_and_alert, ALERTS_COLLECTION  # noqa: F401
from db.mongo import get_collection

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="FundManager alerts")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--history", type=int, default=10)
    args = parser.parse_args()

    if args.check:
        fired = check_and_alert()
        print("Fired:" if fired else "No alerts fired.", fired)
    elif args.history:
        docs = list(get_collection(ALERTS_COLLECTION).find().sort("ts_dt", -1).limit(args.history))
        for d in docs:
            ts = d.get("ts", "?")
            print(f"  {ts}  [{d.get('severity'):8}] {d.get('rule')}: {d.get('message')[:120]}")
    else:
        parser.print_help()
        sys.exit(1)
