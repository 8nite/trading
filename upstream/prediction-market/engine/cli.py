"""Headless engine entrypoint (architecture §2.2 / invariant §3.7).

``python -m engine.cli --once`` executes exactly one strategy tick offline and
prints a JSON summary to stdout. It must succeed (exit 0) with a degraded empty
state even when no market-data services are running; it exits 1 on real faults.

This module is the sanctioned headless surface used by tests and validators.

Latency span (VAL-ENG-022 honesty contract)
-------------------------------------------
The reported latency measures **our** decision pipeline: it starts
immediately before the feature/model computation stage and stops when the
last strategy/risk decision has been emitted and matched — the same span
boundaries as :meth:`engine.appwiring.EngineRuntime._tick_once`. Market-data
network I/O (spot feed, gamma discovery, CLOB books) runs in poller threads
or in dedicated ingest phases outside the timed span: the recorded number is
an honest measure of the engine's own decision latency, not of external API
latency we do not control. Persistence is asynchronous too (a single
coalescing writer drains ledger/tape/equity/window flushes), so sqlite work
never sits inside the span either. Dead/retired tokens are excluded from
book fetches (ACTIVE/EXPIRING windows only + negative-result caching +
non-blocking outbound pacing in ClobClient) so ingest stays cheap.

Persistence (VAL-ENG-022 round 2)
---------------------------------
``--once`` is a short-lived process, so it cannot rely on background threads:
ingest stages run before the timed span starts, and the post-span persistence
flush uses the SAME change-only write paths as the app (terminal-order skip,
indexed fill dedupe, ts-watermarked tape mirror) plus one final WAL
checkpoint attempt, keeping the headless surface consistent with the app's
steady-state behavior without inflating the measured tick.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

# Engine modules are pure Python; importing them must never pull Flask in.
from engine.config import config
from engine.state import get_state


# ---------------------------------------------------------------------------
# shared engine collaborators (ONE instance per process)
# ---------------------------------------------------------------------------
# Per-call construction of SpotFeed/FeatureEngine/etc. costs ~1.3 s in --once
# (RateLimiter-gated HTTP + session setup); holding singletons here keeps the
# headless tick cheap and mirrors the app-process wiring.
_SHARED: dict = {}


def _shared(key: str, factory):
    obj = _SHARED.get(key)
    if obj is None:
        obj = factory()
        _SHARED[key] = obj
    return obj


def _repo():
    """Process-wide EngineRepository bound to the configured DB path."""
    def build():
        from engine.storage import EngineRepository
        return EngineRepository(config.ENGINE_DB_PATH)
    return _shared("engine_repo", build)


def _db_is_exclusively_ours() -> bool:
    """True when no foreign engine process owns the DB right now.

    Consults the advisory ``meta_engine.ledger_owner`` row via the
    repository's classification (no row → legacy single-writer shape →
    ours; a row naming this pid → ours; anything else → someone else).
    Ownership disabled (ENGINE_DISABLE_OWNERSHIP=1) always reports ours.
    """
    try:
        return _repo()._owns_db_now()
    except Exception:                     # noqa: BLE001 — degraded probe
        return True


def _read_only_summary(state, reason: str) -> dict:
    """Degraded summary attached to persisted DB truth (ZERO writes).

    Used when a live owner already holds the ledger: the numbers come from
    the ``engine_*`` tables exactly as the owning process last flushed them,
    clearly labeled ``read_only`` so consumers never mistake them for a live
    tick's output.
    """
    try:
        st = _repo().load_broker_state()
        cash = st["cash"]
        positions = st["positions"]
        cost = sum(pos["shares"] * pos["avg_price_cents"] / 100.0
                   for pos in positions.values())
        equity = float(cash["cash"]) + cost   # basis mark when books unknown
    except Exception as exc:              # noqa: BLE001 — degraded probe
        cash, cost, equity = {}, 0.0, 0.0
        print(json.dumps({"warn": f"read-only ledger read failed: "
                                  f"{type(exc).__name__}: {exc}"}),
              file=sys.stderr)
    fair = state.fair_snapshot()
    risk = state.risk_snapshot()
    latency = state.latency_snapshot()
    return {
        "ok": True,
        "ts": int(time.time()),
        "mode": "degraded",
        "read_only": True,
        "reason": reason,
        "windows": len(state.windows_snapshot()),
        "spots": {k: v.get("price") for k, v in state.spots_snapshot().items()},
        "features": {wid: blk.get("features") or {}
                     for wid, blk in fair.items()},
        "fair": {wid: {"p_up": blk.get("p_up"),
                       "confidence": blk.get("confidence"),
                       "contributions": blk.get("contributions") or {}}
                 for wid, blk in fair.items()},
        "broker": {
            "deposited": float(cash.get("deposited", 0.0)),
            "cash": float(cash.get("cash", 0.0)),
            "realized_pnl": float(cash.get("realized_pnl", 0.0)),
            "unrealized_pnl": 0.0,          # unknown without live books
            "equity": float(equity),
            "open_position_cost_usd": round(float(cost), 6),
        },
        "risk": {"drawdown_index": float(risk.get("drawdown_index", 0.0))},
        "strategy_orders": {},
        "latency": {"median_ms": float(latency["median_ms"]),
                    "p95_ms": float(latency["p95_ms"])},
        "tape_tail": [],                    # not mirrored by this process
    }


def _restore_settled_verdicts() -> None:
    """Re-seed SETTLED window verdicts from storage into EngineState.

    Each ``--once`` run is a fresh process whose discovery registry starts
    empty: without this, absorbed Gamma rows arrive with recomputed
    (non-terminal) statuses and overwrite sticky verdicts in both state and
    storage — past-end windows then look unsettled forever.
    """
    try:
        settled = _repo().query(
            "SELECT * FROM engine_windows WHERE status='SETTLED'")
        for row in settled:
            get_state().upsert_window(dict(row))
    except Exception as exc:  # noqa: BLE001 — degraded restore, not fatal
        print(json.dumps({"warn": f"settled-verdict restore failed: "
                                  f"{type(exc).__name__}: {exc}"}),
              file=sys.stderr)


def run_once(offline: bool = False) -> dict:
    """Run one strategy tick and return the JSON-serializable summary dict.

    ``offline=True`` skips any network-dependent stage. In this skeleton the
    strategy loop is a no-op pass over current state, so both modes produce a
    degraded empty state until the market-data/brain workers land.

    Single-owner discipline (VAL-ENG-020 round-2 fix): when a live foreign
    engine process already owns the ledger DB (advisory
    ``meta_engine.ledger_owner`` row), this tick attaches a READ-ONLY
    summary built from persisted DB truth — labeled ``read_only: true``
    with the refusal reason — prints a clear stderr message, performs ZERO
    writes (no orders, fills, tape rows, equity samples, cash overwrite)
    and still exits 0. A short-lived CLI must never fold DB residuals or
    flush memory state beside a live owner.
    """
    state = get_state()

    if not _db_is_exclusively_ours():
        owner = _repo()._owner_row() or {}
        reason = (f"another engine process owns this database "
                  f"(owner_pid={owner.get('pid')}, "
                  f"component={owner.get('component')!r}); running "
                  f"READ-ONLY against persisted DB truth")
        print(json.dumps({"warn": f"engine.cli --once refused write mode: "
                                          f"{reason}"}),
              file=sys.stderr)
        return _read_only_summary(state, reason)

    # ---- boot recovery + broker tick (OUTSIDE the timed span) -----------------
    # The broker singleton is recovered from the engine_* tables on first use
    # (explicit cash/deposited — bypasses PaperBroker._seed_cache), so SIGKILL/
    # restart resumes identical state; deposits stay idempotent per database.
    # Settled verdicts are restored before discovery so fresh Gamma payloads
    # (recomputed non-terminal statuses) can never overwrite them. Recovery is
    # a startup cost, not decision work — it does not belong in the span.
    # The CLI claims ownership for the tick (component="engine-cli") and
    # releases it at the end: a short-lived process must never leave an owner
    # row behind.
    _restore_settled_verdicts()
    _owner_guard = None
    _broker = None
    try:
        from engine.execution import PaperBroker
        from engine import ownership as _ow

        def make_broker():
            from engine.storage import boot_recovery
            return boot_recovery(
                deposit_key="engine-cli-boot", component="engine-cli")["broker"]

        if not _ow.disabled():
            _owner_guard = _ow.acquire_ownership(component="engine-cli")
        _broker = _shared("broker", make_broker)
        assert isinstance(_broker, PaperBroker)
        _broker.publish(state)
        repo = _repo()
        repo.save_broker_snapshot(_broker)   # persist recovered ledger
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        print(json.dumps({"warn": f"broker recovery/publish failed: "
                                  f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    # ---- market-data ingest (spot feed) — OUTSIDE the timed span --------------
    # One Coinbase→Binance spot poll cycle per --once run, BEFORE the span
    # starts: external API latency is not part of our decision latency. The
    # SpotFeed is held as a process-wide singleton.
    _spot_feed = None
    try:
        from polymarket_fetcher.spotfeed import SpotFeed

        _spot_feed = _shared("spot_feed", lambda: SpotFeed(state=state))
        _spot_feed.poll_all_once()
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        print(json.dumps({"warn": f"spot ingest failed: "
                                  f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    # ---- market-data ingest (short-window updown contracts) -----------------
    # One slug-probe + gamma-sweep discovery cycle per --once run; failures are
    # degraded warnings, never fatal for the tick. Discovered windows are
    # mirrored to engine_windows immediately — a position opened this tick
    # must never find its window row missing at next boot (that mismatch is
    # exactly what produced VAL-ENG-020's orphaned positions historically).
    # This is INGEST work: it runs OUTSIDE the timed span (see module docs),
    # though its window mirror keeps the durable-row guarantee.
    _shortwindow = None
    try:
        from polymarket_fetcher.shortwindow import ShortWindowSource

        _shortwindow = _shared(
            "shortwindow", lambda: ShortWindowSource(state=state))
        _shortwindow.poll_once()
        try:
            from engine.storage import EngineRepository

            now_ts = time.time()
            repo = _repo()
            for wid, rec in state.windows_snapshot().items():
                row = {k: rec.get(k) for k in (
                    "id", "asset", "timeframe", "window_start", "window_end",
                    "strike", "status", "up_token", "down_token",
                    "condition_id", "question", "settled_outcome")}
                row["updated_at"] = rec.get("updated_at") or now_ts
                # never regress a terminal verdict with a live status
                existing = repo.get_window(str(wid))
                if (existing is not None
                        and existing["status"] == "SETTLED"
                        and row.get("status") != "SETTLED"):
                    row["status"] = "SETTLED"
                    if not row.get("settled_outcome"):
                        row["settled_outcome"] = existing["settled_outcome"]
                _repo().upsert_window(row)
        except Exception as exc:  # noqa: BLE001 — degraded mirror, not fatal
            print(json.dumps({"warn": f"window mirror failed: "
                                      f"{type(exc).__name__}: {exc}"}),
                  file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 — degraded warnings are not fatal
        print(json.dumps({"warn": f"window ingest failed: "
                                  f"{type(exc).__name__}: {exc}"}),
              file=sys.stderr)

    # ---- market-data ingest (CLOB books) — OUTSIDE the timed span -------------
    # One batched POST /books cycle for every discovered outcome token; feeds
    # book_depth_imbalance / tape_flow (architecture §2.2 ingest stage). The
    # ClobClient's outbound pacing is non-blocking, so this can never sleep.
    try:
        from polymarket_fetcher.clobclient import ClobClient

        tokens = []
        for rec in state.windows_snapshot().values():
            if rec.get("status") not in ("ACTIVE", "EXPIRING"):
                continue
            for key in ("up_token", "down_token"):
                tok = rec.get(key)
                if tok and tok not in tokens:
                    tokens.append(str(tok))
        if tokens:
            clob = _shared("clob", lambda: ClobClient(state=state))
            clob.fetch_books(tokens)
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        print(json.dumps({"warn": f"book ingest failed: "
                                  f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    # ===================== timed decision span starts here =====================
    # Everything between tick_started and decisions_emitted is OUR pipeline:
    # features → model → inventory refresh → settlement → strategy → risk →
    # match. Ingest I/O above and persistence below are excluded by design
    # (same boundaries as engine.appwiring.EngineRuntime._tick_once).
    tick_started = time.time()

    # ---- broker tick (publish only; broker recovered above) -----------------
    # The PaperBroker mirrors its ledger into the shared EngineState so the
    # JSON summary and /api/engine/state report real broker numbers.
    if _broker is not None:
        try:
            _broker.publish(state)
        except Exception as exc:  # noqa: BLE001 — degraded, not fatal
            print(json.dumps({"warn": f"broker publish failed: "
                                      f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    # ---- features + model ---------------------------------------------------
    # The 7 named feature vectors per ACTIVE window and the Fair P(Up) blend
    # (architecture §2.2: features → model ahead of strategy). The spot feed's
    # rolling tick history drives velocity/volatility; the broker's mirrored
    # ledger drives inventory_imbalance. Degraded warnings are never fatal.
    # FeatureEngine is persistent per process — tape_flow needs between-tick
    # memory of the previous books.
    _feature_engine = None
    try:
        from engine.features import FeatureEngine
        from engine.model import run_model

        _feature_engine = _shared(
            "feature_engine",
            lambda: FeatureEngine(state, spot_feed=_spot_feed))
        run_model(state, spot_feed=_spot_feed,
                  feature_engine=_feature_engine)
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        print(json.dumps({"warn": f"features/model failed: "
                                  f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    # ---- inventory refresh ---------------------------------------------------
    # Re-run inventory_imbalance now that PaperBroker.publish has mirrored its
    # ledger (first pass above ran before any positions existed this tick).
    try:
        from engine.features import compute_inventory_imbalance

        for wid, window in sorted(state.windows_snapshot().items()):
            if window.get("status") not in ("ACTIVE", "EXPIRING"):
                continue
            vec = state.fair_snapshot().get(wid, {}).get("features")
            if not isinstance(vec, dict):
                continue
            vec["inventory_imbalance"] = compute_inventory_imbalance(
                state.broker_snapshot().get("positions") or {}, wid)
            block = dict(state.fair_snapshot().get(wid) or {})
            block["features"] = vec
            state.set_fair(wid, block)
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        print(json.dumps({"warn": f"inventory refresh failed: "
                                  f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    # ---- settlement tick -----------------------------------------------------
    # One ≤5 s settlement scan per --once run: any ACTIVE/EXPIRING window past
    # its endDate settles from cached spot TWAP (WARN-on-stale / defer-in-
    # EXPIRING semantics). Degraded warnings are never fatal for the tick.
    _settlement = None
    try:
        from engine.settlement import SettlementWorker

        # The registry MUST be the same ShortWindowSource this tick polled:
        # leaving it None makes scan_once lazily build a fresh EMPTY source,
        # whose candidate set is always [] — expired windows would then sit
        # unsettled forever on every headless run (observed live: stale
        # ACTIVE rows with unconsumed positions across repeated --once).
        _settlement = _shared(
            "settlement",
            lambda: SettlementWorker(registry=_shortwindow, state=state,
                                     spot_feed=_spot_feed,
                                     broker=_broker))
        _settlement.scan_once()
        if _broker is not None and _settlement is not None:
            wins, losses = _settlement.wins_losses()
            if wins or losses:
                state.risk_update(wins=wins, losses=losses)
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        print(json.dumps({"warn": f"settlement scan failed: "
                                  f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    # ---- strategy + risk tick -------------------------------------------------
    # The strategy brain (maker quotes / directional micro-bets / complete-set
    # arb / dynamic hedges) and the risk manager (drawdown index, CUT RISK
    # trims, exposure caps) over the freshly-computed fair values — then one
    # broker.match() pass so resting orders can fill against live books.
    _strategy_emitted = {}
    try:
        from engine.risk import RiskManager
        from engine.strategy import StrategyEngine

        # window_lookup must resolve a window *id* to its record (token ids);
        # ShortWindowSource exposes get_window for exactly that.
        strategy_engine = _shared(
            "strategy",
            lambda: StrategyEngine(
                _broker, window_lookup=_shortwindow.get_window,
                registry_snapshot=lambda: state.windows_snapshot()))
        risk_manager = _shared(
            "risk",
            lambda: RiskManager(broker=_broker, state=state,
                                fair_source=lambda wid: (
                                    state.fair_snapshot().get(str(wid))),
                                registry_snapshot=lambda:
                                state.windows_snapshot()))

        if _broker is not None and strategy_engine is not None:
            produced = strategy_engine.tick()
            for wid, orders in produced.items():
                _strategy_emitted[wid] = [
                    {"id": o.id, "kind": o.kind, "side": o.side,
                     "price_cents": o.price_cents, "size": o.size}
                    for o in orders]
            _broker.match()
            if risk_manager is not None:
                risk_manager.evaluate()
                risk_manager.publish(state)
            # Crash-durability barrier (VAL-ENG-019 SIGKILL protocol). The
            # kill9 test's reboot tick legitimately requotes/fills this run's
            # resting quotes; the superset contract only holds when the
            # pre-kill state was durable, so persist BEFORE returning. This
            # is crash-durability work, not decision latency: it sits AFTER
            # `decisions_emitted` below and uses the same change-only write
            # paths as the app's writer thread.
            try:
                _repo().save_broker_snapshot(_broker)
            except Exception as exc:  # noqa: BLE001 — degraded, not fatal
                print(json.dumps({"warn": f"crash-durability flush failed: "
                                          f"{type(exc).__name__}: {exc}"}),
                      file=sys.stderr)
            # ONE shared tape: broker + settlement/risk/strategy events all
            # reach engine_tape through the single post-span mirror
            # (tape-mirror fix).
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        print(json.dumps({"warn": f"strategy/risk failed: "
                                  f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    decisions_emitted = time.time()
    # Latency span end: last strategy/risk decision emitted + matched (risk
    # trims included — they are trading decisions). Honest pipeline
    # measurement (see module docstring): covers OUR decision work only;
    # market-data poller I/O and the crash-durability persistence below run
    # outside the span (same boundaries as EngineRuntime._tick_once).
    state.record_latency((decisions_emitted - tick_started) * 1000.0)

    broker = state.broker_snapshot()

    # ---- post-span persistence (change-only write paths, §2.4) ---------------
    # The headless process cannot keep a writer thread alive after exit, so
    # the flush runs here — AFTER the recorded span — using the same coalesced
    # write paths as the app (terminal-order skip, indexed fill dedupe,
    # ts-watermarked tape mirror), then attempts one idle WAL checkpoint.
    try:
        if _broker is not None:
            repo = _repo()
            repo.save_broker_snapshot(_broker)
            from engine.tape import TapeLog
            repo.mirror_tape(TapeLog())          # shared stream, single pass
            repo.append_equity(decisions_emitted,
                               float(_broker.equity))
            repo.maybe_checkpoint()
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        print(json.dumps({"warn": f"equity/tape flush failed: "
                                  f"{type(exc).__name__}: {exc}"}), file=sys.stderr)

    risk = state.risk_snapshot()
    latency = state.latency_snapshot()
    fair = state.fair_snapshot()

    summary = {
        "ok": True,
        "ts": int(decisions_emitted),
        "mode": "degraded" if offline else "live",
        "read_only": False,
        "windows": len(state.windows_snapshot()),
        "spots": {k: v.get("price") for k, v in state.spots_snapshot().items()},
        # 7 named feature vectors + Fair P(Up) per active window (§2.2)
        "features": {wid: blk.get("features") or {}
                     for wid, blk in fair.items()},
        "fair": {wid: {"p_up": blk.get("p_up"),
                       "confidence": blk.get("confidence"),
                       "contributions": blk.get("contributions") or {}}
                 for wid, blk in fair.items()},
        "broker": {
            "deposited": float(broker.get("deposited", 0.0)),
            "cash": float(broker.get("cash", 0.0)),
            "realized_pnl": float(broker.get("realized_pnl", 0.0)),
            "unrealized_pnl": float(broker.get("unrealized_pnl", 0.0)),
            "equity": float(broker.get("equity", 0.0)),
        },
        "risk": {"drawdown_index": float(risk.get("drawdown_index", 0.0))},
        "strategy_orders": _strategy_emitted,
        "latency": {"median_ms": float(latency["median_ms"]),
                    "p95_ms": float(latency["p95_ms"])},
        "tape_tail": [
            {"id": e["id"], "kind": e["kind"], "text": e["text"]}
            for e in state.tape_snapshot(limit=5)
        ],
    }
    # Release the tick-scoped ownership claim: a short-lived CLI process must
    # never leave an owner row behind (the next --once or app boot would
    # otherwise wait out a stale-owner takeover for nothing).
    if _owner_guard is not None:
        try:
            from engine import ownership as _ow
            _ow.release_ownership(_owner_guard)
        except Exception:                 # noqa: BLE001 — best-effort release
            pass
        _owner_guard = None
    return summary


def attribution(db_path: str) -> dict:
    """Per-leg PnL attribution (FIFO lots) over the persisted fill ledger.

    Read-only: answers "which behavior makes/loses money" — hedge vs taker
    vs maker, with share-weighted hit rate vs breakeven per leg. TAKER is
    further split by order-size tier (``TAKER@5/10/15``) so the edge-weighted
    sizing ladder (``technique: "edge_size"`` tape rows) can be judged per
    tier; TRIM skips from the directional ban (``technique: "trim_ban"``)
    are counted under ``TRIM_skipped``.
    """
    import sqlite3 as _sqlite

    con = _sqlite.connect(f"file:{db_path}?mode=ro", uri=True)
    tok = {r[0]: (r[1], r[2]) for r in
           con.execute("SELECT id, up_token, down_token FROM engine_windows")}
    out = {r[0]: r[1] for r in
           con.execute("SELECT id, settled_outcome FROM engine_windows")}
    pnl: dict = {}
    fee: dict = {}
    won_sh: dict = {}
    lost_sh: dict = {}
    cost: dict = {}
    books: dict = {}

    def leg_of(kind, size):
        # Size IS the technique marker: base micro-bets are 5 shares, the
        # edge ladder only ever emits 10/15 (broker floor is 5, ceiling far
        # above, so no other taker size exists in practice).
        if kind == "TAKER" and size in (10, 15):
            return f"TAKER@{size}"
        return kind

    rows = con.execute(
        "SELECT f.window_id, f.side, f.size, f.price_cents, f.fee_usd, "
        "o.kind, o.token_id FROM engine_fills f "
        "JOIN engine_orders o ON o.id=f.order_id ORDER BY f.ts").fetchall()
    for wid, side, size, px, f, kind, token in rows:
        leg = leg_of(kind, size)
        fee[leg] = fee.get(leg, 0.0) + (f or 0.0)
        ut, dt = tok.get(wid, (None, None))
        sk = "UP" if token == ut else ("DOWN" if token == dt else "?")
        book = books.setdefault((wid, sk), [])
        if side == "BUY":
            cost[leg] = cost.get(leg, 0.0) + size * px / 100.0
            book.append([size, px, leg])
            if out.get(wid) == sk:
                won_sh[leg] = won_sh.get(leg, 0) + size
            elif out.get(wid) in ("UP", "DOWN"):
                lost_sh[leg] = lost_sh.get(leg, 0) + size
        else:
            need = size
            while need > 0 and book:
                lot = book[0]
                take = min(need, lot[0])
                pnl[lot[2]] = pnl.get(lot[2], 0.0) + take * (px - lot[1]) / 100.0
                lot[0] -= take
                need -= take
                if lot[0] == 0:
                    book.pop(0)
    for (wid, sk), book in books.items():
        won = out.get(wid) == sk
        for size, px, leg in book:
            pnl[leg] = pnl.get(leg, 0.0) + size * (
                (100 - px) / 100.0 if won else -px / 100.0)
    con.close()
    legs = {}
    for leg in sorted(set(pnl) | set(fee)):
        w, l = won_sh.get(leg, 0), lost_sh.get(leg, 0)
        n = w + l
        avg_px = (cost.get(leg, 0.0) / n * 100) if n else 0.0
        legs[leg] = {
            "ex_fee_usd": round(pnl.get(leg, 0.0), 2),
            "fees_usd": round(fee.get(leg, 0.0), 2),
            "net_usd": round(pnl.get(leg, 0.0) - fee.get(leg, 0.0), 2),
            "shares": n,
            "avg_buy_cents": round(avg_px, 1),
            "hit_rate": round(w / n, 4) if n else None,
            "breakeven_rate": round(avg_px / 100, 4) if n else None,
        }
    return {"ok": True, "legs": legs}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="engine.cli",
        description="Headless trading-engine control (paper trading only).",
    )
    parser.add_argument("--once", action="store_true",
                        help="run one strategy tick and print a JSON summary")
    parser.add_argument("--attribution", action="store_true",
                        help="print per-leg PnL attribution (read-only)")
    parser.add_argument("--db", default=None,
                        help="DB path for --attribution "
                             "(default: configured ENGINE_DB_PATH)")
    args = parser.parse_args(argv)

    if args.attribution:
        from engine.config import config as _cfg
        try:
            print(json.dumps(attribution(args.db or _cfg.ENGINE_DB_PATH)))
            return 0
        except Exception as exc:  # noqa: BLE001 — CLI reports, not crashes
            print(json.dumps({"ok": False,
                              "error": f"{type(exc).__name__}: {exc}"}))
            return 1

    if not args.once:
        print(json.dumps({"ok": False,
                          "error": "nothing to do; pass --once"}))
        return 1

    try:
        summary = run_once(offline=False)
        print(json.dumps(summary))
        return 0
    except Exception as exc:  # noqa: BLE001 — CLI boundary must report, not crash
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
