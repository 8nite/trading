"""
Central logging configuration for algo-trading.

v2 upgrade: structured logging, trace IDs, optional Mongo sink.

Sets up:
- Console handler (human-readable, INFO+)
- Rotating file handler (daily rotation, 14-day retention) → ~/financial-assistance/logs/algo-trading.log
- Optional JSON file handler for machine-parseable logs
- Optional MongoDB sink (audit_log collection) for traceable events
- Trace ID context (use new_trace() to generate a UUID; subsequent log
  records carry that ID for grep-ability across components)
- Suppresses noisy third-party loggers

Call setup_logging() once at process startup (main.py). Individual modules:

    from db.log_setup import get_logger, new_trace
    log = get_logger(__name__)
    trace_id = new_trace("daily_macro_brief")
    log.info("scraping calendar", extra={"trace_id": trace_id, "event_count": 12})

Environment:
  LOG_LEVEL=DEBUG|INFO|WARNING|ERROR       default: INFO
  LOG_JSON=1                                enable JSON file handler
  LOG_MONGO=1                               mirror to MongoDB audit_log collection
"""

import json
import logging
import os
import sys
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler
from typing import Any

_LOG_DIR = os.path.expanduser("~/financial-assistance/logs")
_LOG_FILE = os.path.join(_LOG_DIR, "algo-trading.log")
_LOG_JSON_FILE = os.path.join(_LOG_DIR, "algo-trading.jsonl")
_DATE_FMT = "%Y-%m-%d %H:%M:%S"
_FMT_HUMAN = "%(asctime)s [%(levelname)-5s] [%(name)-20s] [%(trace_id)s] %(message)s"
_FMT_PLAIN = "%(asctime)s [%(levelname)-5s] [%(name)-20s] %(message)s"

# ContextVar so the trace_id propagates through async/threaded code without
# callers having to thread it through every function signature.
_trace_id_var: ContextVar[str] = ContextVar("trace_id", default="-")


# ── Trace ID context ────────────────────────────────────────────────────


def new_trace(label: str = "") -> str:
    """Generate a new trace ID and bind it to the current context.

    Returns the new trace_id. Subsequent log records in this context will
    include the trace_id automatically.

    Usage:
        trace_id = new_trace("daily_macro_brief")
        log.info("running", extra={"trace_id": trace_id})
    """
    trace_id = uuid.uuid4().hex[:12]
    if label:
        trace_id = f"{label}-{trace_id}"
    _trace_id_var.set(trace_id)
    return trace_id


def get_trace_id() -> str:
    """Return the current trace_id, or '-' if none is bound."""
    return _trace_id_var.get()


def bind_trace(trace_id: str) -> None:
    """Bind an existing trace_id to the current context (e.g., from a parent process)."""
    _trace_id_var.set(trace_id)


# ── Custom Formatter that injects the trace_id ─────────────────────────


class _TraceFilter(logging.Filter):
    """Inject the current trace_id into every LogRecord so %(trace_id)s works."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Honor explicit trace_id in extra= if provided, else pull from context
        if not hasattr(record, "trace_id") or record.trace_id is None:
            record.trace_id = _trace_id_var.get()
        return True


class _JsonFormatter(logging.Formatter):
    """Emit one JSON object per line — for machine parsing / ingestion."""

    # Standard LogRecord attributes we don't want to emit
    _SKIP_KEYS = {
        "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
        "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
        "created", "msecs", "relativeCreated", "thread", "threadName",
        "processName", "process", "taskName",
    }

    def format(self, record: logging.LogRecord) -> str:
        # Base fields
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": getattr(record, "trace_id", _trace_id_var.get()),
            "msg": record.getMessage(),
        }
        # Add exception info if present
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        # Add any extra= fields
        for key, value in record.__dict__.items():
            if key not in self._SKIP_KEYS and key not in payload and not key.startswith("_"):
                try:
                    json.dumps(value)
                    payload[key] = value
                except (TypeError, ValueError):
                    payload[key] = repr(value)
        return json.dumps(payload, default=str)


# ── MongoDB sink (optional) ────────────────────────────────────────────


class _MongoSinkHandler(logging.Handler):
    """Mirror log records to the MongoDB `audit_log` collection.

    Best-effort: failures are swallowed (with a stderr note) so a Mongo
    outage never blocks the trading pipeline. The `audit_log` collection
    uses a TTL index (auto-prune after 90 days) — see ensure_indexes().
    """

    def __init__(self, collection_name: str = "audit_log"):
        super().__init__(level=logging.INFO)
        self._collection_name = collection_name
        self._collection = None  # Lazy
        self._init_attempted = False
        self.setFormatter(_JsonFormatter())

    def _get_collection(self):
        if self._collection is None and not self._init_attempted:
            self._init_attempted = True
            try:
                # Import here to avoid circular import
                from db.mongo import get_collection
                self._collection = get_collection(self._collection_name)
                _ensure_audit_indexes(self._collection)
            except Exception as exc:
                sys.stderr.write(f"[mongo-sink] init failed: {exc}\n")
                self._collection = False  # sentinel: don't retry
        return self._collection if self._collection else None

    def emit(self, record: logging.LogRecord) -> None:
        coll = self._get_collection()
        if coll is None:
            return
        try:
            doc = json.loads(self.format(record))
            doc["ts_dt"] = datetime.fromtimestamp(record.created, tz=timezone.utc)
            coll.insert_one(doc)
        except Exception as exc:
            # Don't crash the pipeline on a Mongo blip
            sys.stderr.write(f"[mongo-sink] emit failed: {exc}\n")


def _ensure_audit_indexes(coll) -> None:
    """Create indexes on the audit_log collection (idempotent)."""
    from pymongo import ASCENDING, DESCENDING
    try:
        coll.create_index([("ts_dt", DESCENDING)], background=True)
        coll.create_index([("trace_id", ASCENDING)], background=True)
        coll.create_index([("logger", ASCENDING), ("ts_dt", DESCENDING)], background=True)
        # TTL: prune after 90 days
        coll.create_index(
            [("ts_dt", ASCENDING)],
            expireAfterSeconds=90 * 24 * 3600,
            background=True,
        )
    except Exception as exc:
        sys.stderr.write(f"[mongo-sink] index create failed: {exc}\n")


# ── Public API ─────────────────────────────────────────────────────────


_configured = False


def setup_logging(level: str | None = None) -> None:
    """Configure root logger with console + file (+ optional JSON + Mongo).

    Safe to call multiple times; subsequent calls are no-ops.
    """
    global _configured
    if _configured:
        return
    _configured = True

    level = (level or os.environ.get("LOG_LEVEL", "INFO")).upper()
    os.makedirs(_LOG_DIR, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(getattr(logging, level, logging.INFO))

    # Trace filter — every record gets a trace_id (default "-")
    trace_filter = _TraceFilter()

    # Console — human-readable, includes trace_id
    ch = logging.StreamHandler()
    ch.setFormatter(logging.Formatter(_FMT_HUMAN, datefmt=_DATE_FMT))
    ch.addFilter(trace_filter)
    root.addHandler(ch)

    # Plain rotating file — same format
    fh = TimedRotatingFileHandler(
        _LOG_FILE, when="midnight", backupCount=14, utc=True, encoding="utf-8"
    )
    fh.setFormatter(logging.Formatter(_FMT_HUMAN, datefmt=_DATE_FMT))
    fh.addFilter(trace_filter)
    root.addHandler(fh)

    # Optional: machine-parseable JSON Lines (one event per line)
    if os.environ.get("LOG_JSON", "").strip() in ("1", "true", "yes"):
        jh = TimedRotatingFileHandler(
            _LOG_JSON_FILE, when="midnight", backupCount=14, utc=True, encoding="utf-8"
        )
        jh.setFormatter(_JsonFormatter())
        jh.addFilter(trace_filter)
        root.addHandler(jh)

    # Optional: MongoDB sink (for the audit_log collection)
    if os.environ.get("LOG_MONGO", "").strip() in ("1", "true", "yes"):
        root.addHandler(_MongoSinkHandler())

    # Silence noisy third-party libraries (but keep WARNINGs for diagnostics)
    for noisy in ("pymongo", "alpaca", "urllib3", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    root.info("logging initialized", extra={
        "level": level,
        "json_enabled": os.environ.get("LOG_JSON", "") in ("1", "true", "yes"),
        "mongo_sink_enabled": os.environ.get("LOG_MONGO", "") in ("1", "true", "yes"),
        "log_file": _LOG_FILE,
    })


def get_logger(name: str) -> logging.Logger:
    """Shortcut: from db.log_setup import get_logger; log = get_logger(__name__)"""
    return logging.getLogger(name)


def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    **fields: Any,
) -> None:
    """Convenience: log a structured event with keyword fields.

    Example:
        log_event(log, logging.INFO, "hedge_computed", method="spy_short",
                  shares=27, beta=0.82, trace_id=get_trace_id())
    """
    logger.log(level, event, extra=fields)


# Re-export for legacy callers that imported the constant
FMT = _FMT_PLAIN
DATE_FMT = _DATE_FMT
