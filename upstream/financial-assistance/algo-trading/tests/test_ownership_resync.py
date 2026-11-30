"""FM ownership-ledger resync safety tests (VAL-SAFE-012).

The Mongo ``positions`` collection is the durable FM ownership/history ledger,
never a replaceable broker mirror.  These fixtures prove the deterministic
resync updates only the already-tracked OPEN intersection, preserves ownership
and exit eligibility on partial/empty/failed broker snapshots, never imports
broker-only shared-account lots, keeps CLOSED history byte-equivalent, and
closes records only from positive reconciled FM sell-fill evidence.

Safety defaults (VAL-SAFE-012 hardening): the reconciliation library and the
resync CLI are non-mutating unless ``apply``/``--apply`` is supplied
explicitly, and a sell-fill/order evidence retrieval failure suppresses the
closure pass entirely, emits a redaction-safe structured degradation, and
exits nonzero.
"""

import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import ownership_reconciler as rec
from execution import risk


NOW = datetime(2026, 8, 29, 14, 0, tzinfo=timezone.utc)
FM_OPEN_SYMBOL = "FMONE"
FM_OMITTED_SYMBOL = "FMTWO"
BROKER_ONLY_SYMBOLS = ["RGLD", "PLTR", "TDY"]


def _broker_position(symbol, *, qty=10, price=70.0, entry=50.0):
    return {
        "symbol": symbol,
        "qty": qty,
        "current_price": price,
        "market_value": qty * price,
        "unrealized_pl": (price - entry) * qty,
        "unrealized_plpc": (price - entry) / entry,
        "avg_entry_price": entry,
    }


def _ledger_doc(symbol, status="OPEN"):
    return {
        "_id": f"pos-{symbol.lower()}",
        "ticker": symbol,
        "status": status,
        "qty": 10,
        "avg_entry_price": 50.0,
        "opened_at": datetime(2026, 8, 1, tzinfo=timezone.utc),
    }


FORBIDDEN_COLLECTION_OPS = ("delete_one", "delete_many", "replace_one", "drop", "rename")


class _LedgerCollection:
    """Fake Mongo collection that records every call and forbids destructive ops."""

    def __init__(self, docs):
        self.docs = {d["_id"]: dict(d) for d in docs}
        self.calls = []

    def _forbidden(self, name):
        def _boom(*args, **kwargs):
            self.calls.append(name)
            raise AssertionError(f"destructive operation attempted: {name}")
        return _boom

    def __getattr__(self, name):
        if name in FORBIDDEN_COLLECTION_OPS:
            return self._forbidden(name)
        raise AttributeError(name)

    def find(self, query=None, *args, **kwargs):
        self.calls.append(("find", query))
        return [dict(d) for d in self.docs.values()]

    def update_one(self, query, update, **kwargs):
        self.calls.append(("update_one", query, update))
        doc_id = query.get("_id")
        assert doc_id in self.docs, f"update targeted unknown _id {doc_id}"
        assert set(update.keys()) == {"$set"}, f"only $set permitted, got {list(update)}"
        self.docs[doc_id].update(update["$set"])
        return SimpleNamespace(modified_count=1, modifiedCount=1)

    def insert_one(self, doc, *args, **kwargs):
        self.calls.append("insert_one")
        raise AssertionError("resync must never insert broker positions into the ledger")


class _Broker:
    def __init__(self, positions=None, error=None):
        self.positions = positions
        self.error = error

    def get_all_positions(self):
        if self.error is not None:
            raise self.error
        return list(self.positions or [])


def _fm_ledger():
    return [
        _ledger_doc(FM_OPEN_SYMBOL),
        _ledger_doc(FM_OMITTED_SYMBOL),
        _ledger_doc("OLDFM", status="CLOSED"),
    ]


def _exit_eligible(ledger):
    with patch("execution.risk.get_collection", return_value=ledger):
        return risk._fm_tracked_symbols()


def _snapshot(ledger):
    import copy
    return copy.deepcopy(ledger.docs)


def test_intersection_updates_mutable_fields_in_place_only():
    ledger = _LedgerCollection(_fm_ledger())
    broker = _Broker(
        [_broker_position(FM_OPEN_SYMBOL)] + [_broker_position(sym) for sym in BROKER_ONLY_SYMBOLS]
    )
    report = rec.reconcile_positions(ledger, broker, now=NOW, apply=True)

    assert report["snapshot_status"] == "ok"
    updated = {u["symbol"] for u in report["updated"]}
    assert updated == {FM_OPEN_SYMBOL}
    doc = ledger.docs["pos-fmone"]
    assert doc["current_price"] == 70.0 and doc["market_value"] == 700.0
    assert doc["status"] == "OPEN" and doc["ticker"] == FM_OPEN_SYMBOL
    assert doc["opened_at"] == datetime(2026, 8, 1, tzinfo=timezone.utc)
    # identity/history fields never rewritten: avg_entry_price untouched
    assert doc["avg_entry_price"] == 50.0


def test_omitted_fm_record_stays_open_exit_eligible_and_reported():
    ledger = _LedgerCollection(_fm_ledger())
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL)] + [_broker_position(s) for s in BROKER_ONLY_SYMBOLS])
    report = rec.reconcile_positions(ledger, broker, now=NOW)

    assert FM_OMITTED_SYMBOL in report["missing_at_broker"]
    doc = ledger.docs["pos-fmtwo"]
    assert doc["status"] == "OPEN"  # ownership preserved, still exit-eligible
    assert FM_OMITTED_SYMBOL in _exit_eligible(ledger)
    assert not [c for c in ledger.calls if c == "insert_one"]


def test_broker_only_lots_reported_but_never_imported():
    ledger = _LedgerCollection(_fm_ledger())
    broker = _Broker([_broker_position(s) for s in BROKER_ONLY_SYMBOLS] + [_broker_position(FM_OPEN_SYMBOL)])
    report = rec.reconcile_positions(ledger, broker, now=NOW)

    assert sorted(report["broker_only"]) == sorted(BROKER_ONLY_SYMBOLS)
    assert len(ledger.docs) == 3  # nothing imported
    eligible = _exit_eligible(ledger)
    assert eligible.isdisjoint(BROKER_ONLY_SYMBOLS)
    assert all(u["symbol"] == FM_OPEN_SYMBOL for u in report["updated"])


def test_closed_history_preserved_byte_equivalent():
    ledger = _LedgerCollection(_fm_ledger())
    before = dict(ledger.docs["pos-oldfm"])
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL), _broker_position("OLDFM")])
    rec.reconcile_positions(ledger, broker, now=NOW)

    after = ledger.docs["pos-oldfm"]
    assert after == before  # byte-equivalent CLOSED history
    assert before["status"] == "CLOSED"
    # OLDFM is broker-visible but CLOSED in ledger → not updated, not re-opened, not tracked
    assert "OLDFM" not in _exit_eligible(ledger)


def test_close_requires_positive_reconciled_fm_sell_fill_evidence():
    ledger = _LedgerCollection(_fm_ledger())
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL)])

    # No evidence: broker exit alone never closes.
    rec.reconcile_positions(ledger, broker, now=NOW, apply=True)
    assert ledger.docs["pos-fmone"]["status"] == "OPEN"

    # Negative control: FM symbol omitted from a partial snapshot with sell
    # evidence still stays OPEN (missing broker confirmation ⇒ no close).
    partial = _Broker([_broker_position(sym) for sym in BROKER_ONLY_SYMBOLS])
    rec.reconcile_positions(ledger, partial, sell_fill_symbols={FM_OPEN_SYMBOL}, now=NOW, apply=True)
    assert ledger.docs["pos-fmtwo"]["status"] == "OPEN"

    # Positive reconciled evidence: FM sell fill AND broker confirms the exit.
    exited = _Broker([_broker_position(sym) for sym in BROKER_ONLY_SYMBOLS])
    rec.reconcile_positions(ledger, exited, sell_fill_symbols={FM_OPEN_SYMBOL}, now=NOW, apply=True)
    doc = ledger.docs["pos-fmone"]
    assert doc["status"] == "CLOSED"  # marked CLOSED, never deleted
    assert "pos-fmone" in ledger.docs
    assert doc["close_reason"] == "reconciled_fm_sell_fill"
    assert FM_OPEN_SYMBOL not in _exit_eligible(ledger)


def test_empty_or_failed_snapshot_preserves_everything():
    for broker in (_Broker(positions=[]), _Broker(error=RuntimeError("alpaca down")), _Broker(positions=None)):
        ledger = _LedgerCollection(_fm_ledger())
        before = _snapshot(ledger)
        report = rec.reconcile_positions(ledger, broker, now=NOW, apply=True)

        assert report["broker_snapshot_ok"] is False
        assert report["updated"] == [] and report["closed"] == []
        assert sorted(report["missing_at_broker"]) == sorted([FM_OPEN_SYMBOL, FM_OMITTED_SYMBOL])
        assert _snapshot(ledger) == before  # zero mutation
        assert _exit_eligible(ledger) == {FM_OPEN_SYMBOL, FM_OMITTED_SYMBOL}


def test_dry_run_writes_nothing_but_reports():
    ledger = _LedgerCollection(_fm_ledger())
    before = _snapshot(ledger)
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL)] + [_broker_position(s) for s in BROKER_ONLY_SYMBOLS])
    report = rec.reconcile_positions(ledger, broker, now=NOW, apply=False)

    assert report["dry_run"] is True
    assert _snapshot(ledger) == before
    write_calls = [c for c in ledger.calls if isinstance(c, tuple) and c[0] == "update_one"]
    assert write_calls == []
    assert report["missing_at_broker"] == [FM_OMITTED_SYMBOL]
    assert report["broker_only"] == sorted(BROKER_ONLY_SYMBOLS)


def test_destructive_operations_are_never_invoked():
    ledger = _LedgerCollection(_fm_ledger())
    broker = _Broker([_broker_position(s) for s in BROKER_ONLY_SYMBOLS] + [_broker_position(FM_OPEN_SYMBOL)])
    rec.reconcile_positions(ledger, broker, sell_fill_symbols={FM_OPEN_SYMBOL}, now=NOW, apply=True)
    destructive = [c for c in ledger.calls if c in FORBIDDEN_COLLECTION_OPS or c == "insert_one"]
    assert destructive == []


def test_report_stable_for_fixture():
    ledger = _LedgerCollection(_fm_ledger())
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL), _broker_position("RGLD")])
    r1 = rec.reconcile_positions(ledger, broker, now=NOW)
    ledger2 = _LedgerCollection(_fm_ledger())
    r2 = rec.reconcile_positions(ledger2, broker, now=NOW)
    assert r1 == r2
    assert set(r1) == {
        "snapshot_status", "broker_snapshot_ok", "updated", "closed",
        "missing_at_broker", "broker_only", "dry_run",
    }
    assert r1["missing_at_broker"] == [FM_OMITTED_SYMBOL]
    assert r1["broker_only"] == ["RGLD"]


# ---------------------------------------------------------------------------
# Default-off library behavior (VAL-SAFE-012 hardening): omitting the apply
# argument must be a dry run with zero writes.
# ---------------------------------------------------------------------------

def test_library_default_omitting_apply_is_dry_run_with_zero_writes():
    ledger = _LedgerCollection(_fm_ledger())
    before = _snapshot(ledger)
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL), _broker_position(FM_OMITTED_SYMBOL)])

    report = rec.reconcile_positions(ledger, broker, now=NOW)  # apply deliberately omitted

    assert report["dry_run"] is True
    assert _snapshot(ledger) == before  # byte-equivalent ledger
    write_calls = [c for c in ledger.calls if isinstance(c, tuple) and c[0] == "update_one"]
    assert write_calls == []


# ---------------------------------------------------------------------------
# CLI fixtures: scripts/resync_positions.py default dry-run, evidence-stage
# degradation, and explicit --apply ownership-preserving behavior.
# ---------------------------------------------------------------------------

def _load_cli():
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "scripts", "resync_positions.py",
    )
    spec = importlib.util.spec_from_file_location("resync_positions_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakePositions:
    """Fake positions collection: records writes, returns fresh doc copies."""

    def __init__(self, docs):
        self._docs = [dict(d) for d in docs]
        self.update_calls = []

    def find(self, query=None, *args, **kwargs):
        return [dict(d) for d in self._docs]

    def update_one(self, query, update, **kwargs):
        self.update_calls.append((query, update))
        assert set(update.keys()) == {"$set"}, f"only $set permitted, got {list(update)}"
        for doc in self._docs:
            if doc["_id"] == query.get("_id"):
                doc.update(update["$set"])
        return SimpleNamespace(modified_count=1, modifiedCount=1)

    def insert_one(self, doc, *args, **kwargs):
        raise AssertionError("resync must never insert broker positions into the ledger")

    def doc(self, ticker):
        return next(d for d in self._docs if d["ticker"] == ticker)


class _FakeOrders:
    def __init__(self, docs=None, error=None):
        self._docs = docs or []
        self._error = error

    def find(self, query=None, *args, **kwargs):
        if self._error is not None:
            raise self._error
        return [dict(d) for d in self._docs]


def _filled_sell(ticker):
    return {"ticker": ticker, "side": "sell", "status": "filled"}


def test_cli_default_dry_run_exit_zero_and_reports_dry_run(monkeypatch, capsys):
    cli = _load_cli()
    positions = _FakePositions(_fm_ledger() + [_ledger_doc("FMGONE")])
    orders = _FakeOrders(docs=[_filled_sell("FMGONE")])
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL), _broker_position("RGLD")])
    monkeypatch.setattr(cli, "get_collection", lambda name: positions if name == "positions" else orders)
    monkeypatch.setattr(cli.risk, "get_trading_client", lambda: broker)
    monkeypatch.setattr(cli.sys, "argv", ["resync_positions.py"])

    rc = cli.main()

    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["dry_run"] is True
    assert report["mode"] == "dry-run"
    assert positions.update_calls == []
    # planned closure for FMGONE is reported but nothing was written
    assert [c["symbol"] for c in report["closed"]] == ["FMGONE"]
    assert positions.doc("FMGONE")["status"] == "OPEN"


def test_cli_orders_find_failure_structured_degradation_exit_nonzero(monkeypatch, capsys):
    cli = _load_cli()
    positions = _FakePositions(_fm_ledger())
    secret = "mongodb://fm_writer:<password>@mongo-0.nexvision.cc:27017/algo_trading"
    orders = _FakeOrders(error=RuntimeError(f"orders.find unavailable: {secret}"))
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL)])
    monkeypatch.setattr(cli, "get_collection", lambda name: positions if name == "positions" else orders)
    monkeypatch.setattr(cli.risk, "get_trading_client", lambda: broker)

    passes = {"n": 0}
    real_reconcile = cli.reconcile_positions

    def counting_reconcile(*args, **kwargs):
        passes["n"] += 1
        assert kwargs.get("apply") is False, "degraded pass must be hard read-only"
        return real_reconcile(*args, **kwargs)

    monkeypatch.setattr(cli, "reconcile_positions", counting_reconcile)
    monkeypatch.setattr(cli.sys, "argv", ["resync_positions.py", "--apply"])  # even with --apply

    rc = cli.main()

    assert rc == 1
    assert passes["n"] == 1  # exactly one read-only reconciliation pass
    assert positions.update_calls == []  # zero closures/writes
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert secret not in combined  # redaction-safe: no raw exception text
    assert "s3cret-pw" not in combined
    report = json.loads(captured.out)
    assert report["degraded"] is True
    assert report["dry_run"] is True
    assert report["closed"] == []
    assert report["evidence_error"]["stage"] == "sell_fill_evidence"
    assert report["evidence_error"]["degraded"] is True
    assert report["evidence_error"]["error_type"] == "RuntimeError"
    assert secret not in json.dumps(report)


def test_cli_explicit_apply_retains_ownership_preserving_behavior(monkeypatch, capsys):
    cli = _load_cli()
    positions = _FakePositions(_fm_ledger() + [_ledger_doc("FMGONE")])
    orders = _FakeOrders(docs=[_filled_sell("FMGONE")])
    broker = _Broker([_broker_position(FM_OPEN_SYMBOL), _broker_position("RGLD")])
    monkeypatch.setattr(cli, "get_collection", lambda name: positions if name == "positions" else orders)
    monkeypatch.setattr(cli.risk, "get_trading_client", lambda: broker)
    monkeypatch.setattr(cli.sys, "argv", ["resync_positions.py", "--apply"])

    oldfm_before = dict(positions.doc("OLDFM"))
    fmtwo_before = dict(positions.doc(FM_OMITTED_SYMBOL))

    rc = cli.main()

    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "apply" and report["dry_run"] is False
    # intersection updated in place
    fmone = positions.doc(FM_OPEN_SYMBOL)
    assert fmone["current_price"] == 70.0 and fmone["market_value"] == 700.0
    assert fmone["status"] == "OPEN"
    # omitted FM record stays OPEN, owned, reported missing_at_broker
    fmtwo = positions.doc(FM_OMITTED_SYMBOL)
    assert fmtwo["status"] == "OPEN"
    assert {k: v for k, v in fmtwo.items() if k != "last_resync_at"} == {
        k: v for k, v in fmtwo_before.items() if k != "last_resync_at"
    }
    assert FM_OMITTED_SYMBOL in report["missing_at_broker"]
    # broker-only lot never imported
    assert sorted(report["broker_only"]) == ["RGLD"]
    assert all(d["ticker"] != "RGLD" for d in positions._docs)
    # CLOSED history byte-equivalent
    assert positions.doc("OLDFM") == oldfm_before
    # closure only from positive reconciled evidence + broker confirmation
    assert [c["symbol"] for c in report["closed"]] == ["FMGONE"]
    assert positions.doc("FMGONE")["status"] == "CLOSED"
    assert positions.doc("FMGONE")["close_reason"] == "reconciled_fm_sell_fill"
    # every write was a $set on a known _id (no delete/drop/replace path exists)
    assert all(set(u[1].keys()) == {"$set"} for u in positions.update_calls)
