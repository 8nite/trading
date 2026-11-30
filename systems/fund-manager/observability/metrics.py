"""
FundManager — Observability & Alerting (Phase G).

Lightweight metrics + alert rules. Two pieces:

1. **Metrics** (`metrics.py`): in-process counters, gauges, histograms with
   optional Prometheus exposition + Mongo persistence. Tracks:
   - Counters: signals_generated, orders_placed, orders_filled, hedge_recos, etc.
   - Gauges: portfolio_equity, drawdown, vix, beta_dollar, n_open_positions
   - Histograms: order_slippage_bps, hedge_recommendation_latency_ms

2. **Alerts** (`alerts.py`): rule-based alerting on metrics. On threshold
   breach, push a Telegram message + write to `alerts_log` collection.

The metrics live in memory for the lifetime of the process and flush to
MongoDB every 30s. This avoids the operational overhead of a full
Prometheus + Grafana stack while still giving the user observability.

Public API:

    from observability.metrics import metric_inc, metric_set, metric_observe
    metric_inc("signals_generated", labels={"sleeve": "Momentum"})
    metric_set("drawdown_pct", 0.056)
    metric_observe("slippage_bps", 12.3)

    from observability.alerts import check_and_alert
    check_and_alert()  # run on every cron / every 5 min
"""

from __future__ import annotations

import os
import json
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from typing import Any

from db.log_setup import get_logger, log_event, new_trace
from db.mongo import get_collection

log = get_logger(__name__)

# ── Config ──────────────────────────────────────────────────────────────

METRICS_FLUSH_INTERVAL_SEC = int(os.environ.get("METRICS_FLUSH_INTERVAL_SEC", "30"))
METRICS_RETENTION_DAYS = int(os.environ.get("METRICS_RETENTION_DAYS", "30"))
# Registry spool: metrics are recorded in the trading process but flushed by a
# SEPARATE `observability --flush` process (fundmanager-cron.sh step 5). Without
# a shared spool the flush process sees an empty registry and writes empty
# snapshots. The spool bridges the two processes.
METRICS_SPOOL_FILE = os.environ.get("METRICS_SPOOL_FILE", "/tmp/fm-metrics-registry.json")

# MongoDB
METRICS_COLLECTION = "metrics_snapshots"
ALERTS_COLLECTION = "alerts_log"


# ── Metric types ───────────────────────────────────────────────────────


@dataclass
class Counter:
    name: str
    value: float = 0.0
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class Gauge:
    name: str
    value: float = 0.0
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class Histogram:
    """Simple histogram: count + sum + bucket counts (10 buckets)."""
    name: str
    count: int = 0
    sum: float = 0.0
    buckets: list[int] = field(default_factory=lambda: [0] * 10)
    bucket_bounds: list[float] = field(default_factory=lambda: [
        0.001, 0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 5.0, 30.0,
    ])
    labels: dict[str, str] = field(default_factory=dict)


# ── Metrics registry ──────────────────────────────────────────────────


class MetricsRegistry:
    """Process-wide metric storage. Thread-safe."""

    def __init__(self):
        self._lock = Lock()
        self._counters: dict[tuple[str, frozenset], Counter] = {}
        self._gauges: dict[tuple[str, frozenset], Gauge] = {}
        self._histograms: dict[tuple[str, frozenset], Histogram] = {}
        self._last_flush: datetime | None = None
        self._spool = METRICS_SPOOL_FILE
        self._load_spool()

    # ── Spool persistence (cross-process bridge) ────────────────────
    # The trading pipeline records metrics in-process; fundmanager-cron.sh
    # flushes them from a separate `observability --flush` process. Persist
    # mutations to a JSON spool so the flush process sees the real data.

    def _load_spool(self) -> None:
        try:
            with open(self._spool, "r") as f:
                data = json.load(f)
            for name, labels, value in data.get("counters", []):
                self._counters[self._key(name, dict(labels))] = Counter(name=name, labels=dict(labels), value=value)
            for name, labels, value in data.get("gauges", []):
                self._gauges[self._key(name, dict(labels))] = Gauge(name=name, labels=dict(labels), value=value)
            for name, labels, count, s, buckets, bounds in data.get("histograms", []):
                self._histograms[self._key(name, dict(labels))] = Histogram(
                    name=name, labels=dict(labels), count=count, sum=s,
                    buckets=buckets, bucket_bounds=bounds,
                )
        except Exception:
            pass  # no spool yet / corrupt — start empty

    def _save_spool(self) -> None:
        try:
            data = {
                "counters": [[c.name, dict(c.labels), c.value] for c in self._counters.values()],
                "gauges": [[g.name, dict(g.labels), g.value] for g in self._gauges.values()],
                "histograms": [[h.name, dict(h.labels), h.count, h.sum, h.buckets, h.bucket_bounds] for h in self._histograms.values()],
            }
            tmp = f"{self._spool}.tmp"
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self._spool)
        except Exception:
            pass  # metrics must never break trading

    def _reset_spool(self) -> None:
        """Clear persisted metrics after a successful flush (dedup)."""
        try:
            self._counters.clear()
            self._gauges.clear()
            self._histograms.clear()
            if os.path.exists(self._spool):
                os.remove(self._spool)
        except Exception:
            pass

    def _key(self, name: str, labels: dict[str, str] | None) -> tuple[str, frozenset]:
        items = tuple(sorted((labels or {}).items()))
        return (name, frozenset(items))

    def inc(self, name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None:
        k = self._key(name, labels)
        with self._lock:
            if k not in self._counters:
                self._counters[k] = Counter(name=name, labels=labels or {})
            self._counters[k].value += value
            self._save_spool()

    def set(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        k = self._key(name, labels)
        with self._lock:
            if k not in self._gauges:
                self._gauges[k] = Gauge(name=name, labels=labels or {})
            self._gauges[k].value = value
            self._save_spool()

    def observe(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        k = self._key(name, labels)
        with self._lock:
            if k not in self._histograms:
                self._histograms[k] = Histogram(name=name, labels=labels or {})
            h = self._histograms[k]
            h.count += 1
            h.sum += value
            for i, bound in enumerate(h.bucket_bounds):
                if value <= bound:
                    h.buckets[i] += 1
            self._save_spool()

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of all metrics."""
        with self._lock:
            return {
                "ts": datetime.now(timezone.utc).isoformat(),
                "counters": [
                    {"name": c.name, "value": c.value, "labels": c.labels}
                    for c in self._counters.values()
                ],
                "gauges": [
                    {"name": g.name, "value": g.value, "labels": g.labels}
                    for g in self._gauges.values()
                ],
                "histograms": [
                    {
                        "name": h.name, "count": h.count, "sum": h.sum,
                        "buckets": h.buckets, "bucket_bounds": h.bucket_bounds,
                        "labels": h.labels,
                    }
                    for h in self._histograms.values()
                ],
            }

    def render_prometheus(self) -> str:
        """Render metrics in Prometheus text format (for /metrics endpoint)."""
        with self._lock:
            lines: list[str] = []
            for c in self._counters.values():
                lbl = _format_labels(c.labels)
                lines.append(f"# TYPE {c.name} counter")
                lines.append(f"{c.name}{lbl} {c.value}")
            for g in self._gauges.values():
                lbl = _format_labels(g.labels)
                lines.append(f"# TYPE {g.name} gauge")
                lines.append(f"{g.name}{lbl} {g.value}")
            for h in self._histograms.values():
                lbl_base = _format_labels(h.labels, exclude={"le"})
                lines.append(f"# TYPE {h.name} histogram")
                for i, bound in enumerate(h.bucket_bounds):
                    le_lbl = f'le="{bound}"'
                    lbl = _format_labels({**h.labels, "le": str(bound)})
                    lines.append(f'{h.name}_bucket{{le="{bound}",{lbl_base[1:-1]}}} {h.buckets[i]}')
                lines.append(f"{h.name}_count{lbl_base} {h.count}")
                lines.append(f"{h.name}_sum{lbl_base} {h.sum}")
            return "\n".join(lines)


def _format_labels(labels: dict[str, str], exclude: set[str] | None = None) -> str:
    """Render a labels dict as Prometheus text format."""
    if not labels:
        return ""
    exclude = exclude or set()
    parts = [f'{k}="{v}"' for k, v in sorted(labels.items()) if k not in exclude]
    return "{" + ",".join(parts) + "}"


# Global registry
_registry = MetricsRegistry()


def metric_inc(name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None:
    _registry.inc(name, value, labels)


def metric_set(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    _registry.set(name, value, labels)


def metric_observe(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    _registry.observe(name, value, labels)


def get_registry() -> MetricsRegistry:
    return _registry


# ── Persistence ───────────────────────────────────────────────────────


def flush_metrics(force: bool = False) -> bool:
    """Persist the current snapshot to MongoDB. Returns True if flushed."""
    now = datetime.now(timezone.utc)
    if not force and _registry._last_flush:
        age = (now - _registry._last_flush).total_seconds()
        if age < METRICS_FLUSH_INTERVAL_SEC:
            return False
    try:
        snap = _registry.snapshot()
        snap["ts_dt"] = now
        get_collection(METRICS_COLLECTION).insert_one(snap)
        _registry._last_flush = now
        _registry._reset_spool()
        log_event(log, 10, "metrics_flushed",
                  n_counters=len(snap["counters"]),
                  n_gauges=len(snap["gauges"]),
                  n_histograms=len(snap["histograms"]))
        return True
    except Exception as exc:
        log.warning(f"flush_metrics failed: {exc}")
        return False


def ensure_indexes() -> None:
    """Create TTL index on metrics_snapshots (auto-prune after retention)."""
    try:
        from pymongo import ASCENDING, DESCENDING
        coll = get_collection(METRICS_COLLECTION)
        coll.create_index([("ts_dt", DESCENDING)], background=True)
        coll.create_index(
            [("ts_dt", ASCENDING)],
            expireAfterSeconds=METRICS_RETENTION_DAYS * 24 * 3600,
            background=True,
        )
    except Exception as exc:
        log.warning(f"metrics index create failed: {exc}")


# ── CLI ────────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="FundManager metrics")
    parser.add_argument("--snapshot", action="store_true", help="Print current snapshot")
    parser.add_argument("--prometheus", action="store_true", help="Prometheus exposition")
    parser.add_argument("--flush", action="store_true", help="Force flush to Mongo")
    parser.add_argument("--test", action="store_true", help="Add a few test metrics")
    args = parser.parse_args()

    if args.test:
        metric_inc("test_counter", value=3.0)
        metric_set("test_gauge", 42.5)
        metric_observe("test_histogram", 0.05)
        print("Added test metrics.")
    if args.snapshot:
        print(json.dumps(_registry.snapshot(), indent=2))
    if args.prometheus:
        print(_registry.render_prometheus())
    if args.flush:
        ensure_indexes()
        if flush_metrics(force=True):
            print("Flushed to MongoDB.")
        else:
            print("Flush failed.")
    if not any([args.snapshot, args.prometheus, args.flush, args.test]):
        parser.print_help()
        sys.exit(1)
