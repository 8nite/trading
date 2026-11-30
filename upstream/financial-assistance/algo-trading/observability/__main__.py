"""CLI for observability.metrics — delegates to metrics.py."""
import sys
from observability.metrics import (  # noqa: F401
    metric_inc, metric_set, metric_observe, get_registry,
    flush_metrics, ensure_indexes,
)

if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="FundManager metrics")
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--prometheus", action="store_true")
    parser.add_argument("--flush", action="store_true")
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()

    if args.test:
        metric_inc("test_counter", value=3.0)
        metric_set("test_gauge", 42.5)
        metric_observe("test_histogram", 0.05)
        print("Added test metrics.")
    if args.snapshot:
        print(json.dumps(get_registry().snapshot(), indent=2))
    if args.prometheus:
        print(get_registry().render_prometheus())
    if args.flush:
        ensure_indexes()
        if flush_metrics(force=True):
            print("Flushed to MongoDB.")
        else:
            print("Flush failed.")
    if not any([args.snapshot, args.prometheus, args.flush, args.test]):
        parser.print_help()
        sys.exit(1)
