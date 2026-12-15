from flask import Flask, jsonify, render_template, send_from_directory, request
import sqlite3
import logging
import json
import os
import threading
import time

app = Flask(__name__, template_folder='templates', static_folder='static')
# ponytail: same file as the engine/fetcher (see main.py) in every env.
DB_PATH = os.environ.get("ENGINE_DB_PATH", "polymarket.db")
STATUS_PATH = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)),
                           "system_status.json")

def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

# ---------------------------------------------------------------------------
# Engine process wiring (feature app-engine-wiring)
# ---------------------------------------------------------------------------
# The trading engine's background threads run INSIDE this Flask process,
# started exactly once at boot (guarded singleton in engine.appwiring) from
# the __main__ entrypoint below. use_reloader=False per architecture §2.5:
# the Werkzeug reloader would fork a second interpreter and duplicate every
# engine thread/poller. Importing api.py (e.g. tests, wsgi servers) never
# boots the engine implicitly.
_engine_started = False

#: Crash-reboot recovery (VAL-CROSS-106 live seam defect): a SIGKILLed
#: predecessor's ownership heartbeat stays intentionally fresh for up to
#: ``ownership.STALE_AFTER_S`` (PID-reuse protection), so an immediately
#: relaunched process is refused once and used to stay web-only forever.
#: Degraded boots now schedule bounded background retries until the stale
#: heartbeat frees the claim — no operator second-restart required.
_BOOT_RETRY_INTERVAL_S = 5.0
_BOOT_RETRY_MAX_S = 300.0
_engine_boot_retry_thread: threading.Thread | None = None


def _ownership_refusal_types() -> tuple:
    """TYPED ownership-refusal classes (misc-polish), resolved lazily so
    importing api.py (tests, wsgi) never boots engine modules.

    Keying on exception TYPE instead of substring-matching ``str(e)`` keeps
    boot self-heal working no matter how any ownership message is worded
    (:class:`~engine.ownership.OwnershipError` carries the owner row as
    ``.owner``; :class:`~engine.storage.OwnershipWriteRefused` subclasses
    PermissionError, so storage-layer write refusals are covered alike).
    """
    from engine import storage as _storage
    from engine.ownership import OwnershipError
    return (OwnershipError, _storage.OwnershipWriteRefused)


def _engine_boot_retry_loop() -> None:
    """Retry engine startup in the background after a degraded boot."""
    global _engine_started, _engine_boot_retry_thread
    deadline = time.time() + _BOOT_RETRY_MAX_S
    while time.time() < deadline:
        time.sleep(_BOOT_RETRY_INTERVAL_S)
        try:
            from engine.appwiring import ensure_started
            ensure_started()
            _engine_started = True
            # Success terminal path: drop the handle here exactly like the
            # give-up path below, so the documented module invariant
            # "None == no retry loop running" holds at rest on BOTH exits.
            _engine_boot_retry_thread = None
            logging.info("engine startup recovered on background retry "
                         "after degraded boot (stale owner aged out)")
            return
        except Exception:
            # Still refused (owner heartbeat not yet stale) or transient —
            # keep retrying until the deadline; refusal writes nothing.
            logging.debug("engine boot retry still waiting", exc_info=True)
    logging.error("engine boot retry gave up after %.0fs without ownership",
                  _BOOT_RETRY_MAX_S)
    _engine_boot_retry_thread = None


def start_engine_once() -> bool:
    """Boot the engine runtime at most once per process (idempotent).

    Returns True when the engine was started by this call or earlier; False
    only when startup raised (degraded boot — the web app stays up and a
    bounded background retry recovers the engine once any stale owner
    heartbeat ages out, e.g. right after a SIGKILL crash-restart).
    """
    global _engine_started, _engine_boot_retry_thread
    if _engine_started:
        return True
    try:
        from engine.appwiring import ensure_started
        ensure_started()
        _engine_started = True
    except Exception as e:
        # degraded boot must not take the web app down; engine retries are
        # per-stage inside the workers themselves — except for ownership
        # refusals, which need THIS process-level retry (the refusal is
        # about another PROCESS, not our own stages).
        logging.error("engine startup failed (degraded): %s", e, exc_info=True)
        # TYPED refusal detection (misc-polish): key on exception type — a
        # live foreign owner raises engine.ownership.OwnershipError and
        # storage-layer write refusals raise OwnershipWriteRefused (a
        # PermissionError subclass) — never on message wording. The broad
        # catch stays: any other failure degrades web-only without retry.
        if isinstance(e, _ownership_refusal_types()) \
                and (_engine_boot_retry_thread is None
                     or not _engine_boot_retry_thread.is_alive()):
            _engine_boot_retry_thread = threading.Thread(
                target=_engine_boot_retry_loop,
                name="engine-boot-retry", daemon=True)
            _engine_boot_retry_thread.start()
    return _engine_started


def _reset_engine_boot_for_tests() -> None:
    """Test scaffolding: clear boot flags/retry state (never production)."""
    global _engine_started, _engine_boot_retry_thread
    _engine_started = False
    t, _engine_boot_retry_thread = _engine_boot_retry_thread, None
    if t is not None and t.is_alive():
        t.join(timeout=2.0)


@app.route('/classic')
def index_classic():
    # Legacy dashboard preserved verbatim (architecture §2.5 / VAL-API-001).
    return render_template('index.html')


@app.route('/api/engine/health', methods=['GET'])
def get_engine_health():
    """Minimal liveness probe over the in-process engine (placeholder for the
    streaming-api REST surface; JSON even while the engine is still booting)."""
    payload = {"ok": True, "running": _engine_started, "windows": 0}
    try:
        from engine.appwiring import get_runtime
        runtime = get_runtime(create=False)
        if runtime is not None:
            payload = runtime.health()
            payload["ok"] = True
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "windows": 0}), 503
    return jsonify(payload)

@app.route('/market/<string:market_id>')
def market_detail(market_id):
    # Pass the market_id to the template, JS will fetch the data
    return render_template('market_detail.html', market_id=market_id)

@app.route('/api/markets', methods=['GET'])
def get_all_markets():
    try:
        conn = get_db_connection()
        markets = conn.execute('SELECT id, question, slug, liquidity, active, end_date FROM markets ORDER BY liquidity DESC').fetchall()
        results = []
        for m in markets:
            market_dict = dict(m)
            outcomes = conn.execute('SELECT name, price FROM outcomes WHERE market_id = ?', (m['id'],)).fetchall()
            market_dict['outcomes'] = [{'name': r['name'], 'price': r['price']} for r in outcomes]
            results.append(market_dict)
        conn.close()
        return jsonify(results)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/markets/<string:market_id>', methods=['GET'])
def get_market_by_id(market_id):
    try:
        conn = get_db_connection()
        market = conn.execute('SELECT * FROM markets WHERE id = ?', (market_id,)).fetchone()
        if market is None:
            return jsonify({"error": "Market not found"}), 404
        outcomes = conn.execute('SELECT name, price FROM outcomes WHERE market_id = ?', (market_id,)).fetchall()
        conn.close()
        market_dict = dict(market)
        market_dict['outcomes'] = [{'name': row['name'], 'price': row['price']} for row in outcomes]
        return jsonify(market_dict)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/markets/<string:market_id>/history', methods=['GET'])
def get_market_history(market_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT outcome_name, timestamp, price FROM market_history WHERE market_id = ? ORDER BY timestamp ASC", (market_id,))
        rows = cursor.fetchall()
        conn.close()
        
        history_by_outcome = {}
        for row in rows:
            outcome_name, timestamp, price = row
            if outcome_name not in history_by_outcome:
                history_by_outcome[outcome_name] = []
            history_by_outcome[outcome_name].append({'x': timestamp * 1000, 'y': price})
            
        return jsonify(history_by_outcome)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
        
@app.route('/api/status', methods=['GET'])
def get_system_status():
    try:
        if os.path.exists(STATUS_PATH):
            with open(STATUS_PATH, "r") as f:
                status = json.load(f)
            return jsonify(status)
        else:
            return jsonify({"error": "Status file not found."}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/predictions', methods=['GET'])
def get_predictions():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.market_id, p.question, p.probability_yes, p.probability_no,
                   p.confidence, p.reasoning, p.key_factors, p.model, p.predicted_at,
                   p.market_price_yes, p.edge, p.recommended_side, p.kelly_fraction,
                   m.end_date, m.liquidity
            FROM predictions p
            INNER JOIN (
                SELECT market_id, MAX(predicted_at) AS max_ts
                FROM predictions GROUP BY market_id
            ) latest ON p.market_id = latest.market_id AND p.predicted_at = latest.max_ts
            LEFT JOIN markets m ON p.market_id = m.id
            ORDER BY p.predicted_at DESC
            LIMIT 50
        """)
        rows = cursor.fetchall()
        conn.close()
        results = []
        for r in rows:
            results.append({
                "market_id": r[0], "question": r[1],
                "probability_yes": r[2], "probability_no": r[3],
                "confidence": r[4], "reasoning": r[5],
                "key_factors": json.loads(r[6]) if r[6] else [],
                "model": r[7], "predicted_at": r[8],
                "market_price_yes": r[9], "edge": r[10],
                "recommended_side": r[11], "kelly_fraction": r[12],
                "end_date": r[13], "liquidity": r[14],
            })
        return jsonify(results)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/predictions/<string:market_id>', methods=['GET'])
def get_market_predictions(market_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT probability_yes, probability_no, confidence, bull_argument,
                   bear_argument, reasoning, key_factors, model, predicted_at,
                   market_price_yes, edge, recommended_side, kelly_fraction
            FROM predictions WHERE market_id = ? ORDER BY predicted_at DESC
        """, (market_id,))
        rows = cursor.fetchall()
        conn.close()
        return jsonify([{
            "probability_yes": r[0], "probability_no": r[1],
            "confidence": r[2], "bull_argument": r[3], "bear_argument": r[4],
            "reasoning": r[5], "key_factors": json.loads(r[6]) if r[6] else [],
            "model": r[7], "predicted_at": r[8],
            "market_price_yes": r[9], "edge": r[10],
            "recommended_side": r[11], "kelly_fraction": r[12],
        } for r in rows])
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/predictions/trigger/<string:market_id>', methods=['POST'])
def trigger_prediction(market_id):
    """Trigger an on-demand prediction for a specific market."""
    def run():
        try:
            from polymarket_fetcher.storage import Storage
            from polymarket_fetcher.predictor import predict_market
            from polymarket_fetcher.models import Market
            storage = Storage(db_path=DB_PATH)
            conn = get_db_connection()
            row = conn.execute(
                "SELECT id, question, slug, category, active, liquidity FROM markets WHERE id=?",
                (market_id,)
            ).fetchone()
            outcome_rows = conn.execute(
                "SELECT name, price FROM outcomes WHERE market_id=?", (market_id,)
            ).fetchall()
            outcomes = [r[0] for r in outcome_rows]
            outcome_prices = [r[1] for r in outcome_rows if r[1] is not None]
            conn.close()
            if not row:
                return
            market = Market(
                id=row["id"], question=row["question"], slug=row["slug"],
                category=row["category"], active=bool(row["active"]),
                liquidity=row["liquidity"] or 0.0, outcomes=outcomes, volume=0.0,
                outcome_prices=outcome_prices,
            )
            prediction = predict_market(market)
            storage.save_prediction(prediction)
            logging.info(f"On-demand prediction complete for {market_id}")
        except Exception as e:
            logging.error(f"On-demand prediction failed: {e}", exc_info=True)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"status": "triggered", "market_id": market_id})


@app.route('/api/graph-status', methods=['GET'])
def get_graph_status():
    """Return count of exported prediction markdown files and whether graph HTML exists."""
    try:
        mem_dir = os.path.join(os.path.dirname(__file__), 'prediction_memory')
        md_files = len([f for f in os.listdir(mem_dir) if f.endswith('.md')]) if os.path.exists(mem_dir) else 0
        graph_html = os.path.exists(os.path.join(mem_dir, 'graphify-out', 'graph.html'))
        return jsonify({"prediction_docs": md_files, "graph_built": graph_html,
                        "graph_url": "/prediction_memory/graphify-out/graph.html" if graph_html else None})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/prediction_memory/graphify-out/<path:filename>')
def serve_graph(filename):
    graph_dir = os.path.join(os.path.dirname(__file__), 'prediction_memory', 'graphify-out')
    return send_from_directory(graph_dir, filename)


# ---------------------------------------------------------------------------
# Streaming API surface (feature api-streaming-layer-debug-hooks)
# ---------------------------------------------------------------------------
# Flask-SocketIO in threading mode wraps the SAME app object: legacy routes
# keep working unchanged and Socket.IO serves namespace /terminal beside
# them. socketio.run(use_reloader=False) replaces app.run in __main__ — it
# always serves threaded=True, fixing the round-1 user-testing stall where
# the single-threaded dev server blocked health responses mid-tick.

try:                                    # degraded boot keeps legacy parity
    from flask_socketio import SocketIO
    # threading_mode + async handlers=None → threading async mode; no eventlet
    # / gevent monkey-patching anywhere in this process.
    socketio = SocketIO(app, async_mode="threading",
                        cors_allowed_origins="*", json=json)
except Exception as _e:                 # pragma: no cover — install failure
    logging.error("flask-socketio unavailable (%s); REST-only boot", _e)
    socketio = None


@socketio.on("connect", namespace="/terminal")
def _terminal_connect():                # noqa: F811 — Socket.IO handler
    """Accept any /terminal client; first state_tick arrives ≤1 s later."""
    return True


@socketio.on("disconnect", namespace="/terminal")
def _terminal_disconnect():
    pass


# ---------------------------------------------------------------------------
# pinned-shape snapshot plumbing
# ---------------------------------------------------------------------------

def _engine_snapshot() -> dict:
    """Consolidated EngineState snapshot in the pinned /api/engine/state
    shape (build_state_payload owns the schema). Falls back to an empty but
    shape-complete payload when the runtime never booted or degraded."""
    try:
        from engine.appwiring import build_state_payload, get_runtime
        runtime = get_runtime(create=False)
        if runtime is not None:
            return build_state_payload(state=runtime.state,
                                       spot_feed=runtime.spot_feed)
        return build_state_payload()
    except Exception as e:              # noqa: BLE001 — degrade, never 500
        logging.warning("engine snapshot unavailable: %s", e)
        from engine.appwiring import build_state_payload
        return build_state_payload()


def _stamp_ts(body: dict) -> dict:
    body = dict(body)
    body["ts"] = time.time()
    return body


def _parse_limit(field: str, default: int, maximum: int = 10000):
    """Query-param → int or (None, error_response) on malformed input.

    Contract (VAL-API-014): malformed params yield a 400 JSON error, huge
    values clamp to ``maximum`` — never a 500.
    """
    raw = request.args.get(field, "")
    if raw == "":
        if field in request.args:      # explicit ?limit= is malformed
            return None, (jsonify({"error": f"invalid {field}: {raw!r}"}),
                          400)
        return default, None
    try:
        value = int(float(raw))
    except (TypeError, ValueError, OverflowError):
        return None, (jsonify({"error": f"invalid {field}: {raw!r}"}), 400)
    if value < 0:
        return None, (jsonify({"error": f"{field} must be >= 0"}), 400)
    return min(value, maximum), None


_ORDER_STATUSES = ("OPEN", "FILLED", "CANCELLED")


def _repo():
    """Engine repository bound to the configured DB (read paths only)."""
    from engine.config import config as cfg
    from engine.storage import EngineRepository
    return EngineRepository(cfg.ENGINE_DB_PATH)


_ADVISOR_MAX_BODY_BYTES = 64 * 1024


def _advisor_source():
    """Runtime-owned source in production; boot-equivalent fallback for WSGI tests."""
    from engine.advisor import AdvisorSource
    from engine.appwiring import get_runtime
    runtime = get_runtime(create=False)
    if runtime is not None and getattr(runtime, "advisor_source", None) is not None:
        return runtime.advisor_source
    return AdvisorSource(_repo())


@app.route('/api/engine/advisor/seed', methods=['GET'])
def get_engine_advisor_seed():
    """Public compact forecast seed: spots + live 5m/15m windows/model/quotes.

    Deliberately no broker, cash, positions, orders, fills, keys, or engine
    configuration. The host producer can run with this payload alone.
    """
    import math
    from engine.appwiring import get_runtime
    from engine.state import get_state

    runtime = get_runtime(create=False)
    state = runtime.state if runtime is not None else get_state()

    def number(value):
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return result if math.isfinite(result) else None

    def book_ts(book):
        received = number(book.get("received_ts"))
        if received is not None:
            return received
        raw = number(book.get("timestamp") or book.get("ts"))
        if raw is not None and raw > 100_000_000_000:
            raw /= 1000.0  # venue wire timestamp is milliseconds
        return raw

    spots = {}
    for asset, tick in (state.spots_snapshot() or {}).items():
        if str(asset).upper() not in ("BTC", "ETH"):
            continue
        spots[str(asset).upper()] = {
            "price": number(tick.get("price")),
            "ts": number(tick.get("ts")),
        }

    windows = []
    records = [rec for rec in (state.live_windows_snapshot() or {}).values()
               if isinstance(rec, dict)
               and rec.get("status") in ("ACTIVE", "EXPIRING")
               and str(rec.get("timeframe") or "") in ("5m", "15m")
               and str(rec.get("asset") or "").upper() in ("BTC", "ETH")]
    fairs = state.fair_blocks([str(rec.get("id")) for rec in records])
    books = state.books_snapshot()
    for rec in sorted(records, key=lambda row: str(row.get("id"))):
        wid = str(rec.get("id"))
        fair = fairs.get(wid) or {}
        quotes = {}
        for key in ("up_token", "down_token"):
            token = str(rec.get(key) or "")
            book = dict(books.get(token) or {}) if token else {}
            quotes[key] = {
                "best_bid": number(book.get("best_bid")),
                "best_ask": number(book.get("best_ask")),
                "mid": number(book.get("mid")),
                "ts": book_ts(book),
            }
        windows.append({
            "id": wid,
            "asset": str(rec.get("asset")).upper(),
            "timeframe": str(rec.get("timeframe")),
            "status": rec.get("status"),
            "window_start": number(rec.get("window_start")),
            "window_end": number(rec.get("window_end")),
            "strike": number(rec.get("strike")),
            "up_token": str(rec.get("up_token") or ""),
            "down_token": str(rec.get("down_token") or ""),
            "condition_id": str(rec.get("condition_id") or ""),
            "model": {
                "p_up": number(fair.get("p_up")),
                "confidence": number(fair.get("confidence")),
            },
            "quotes": quotes,
        })
    return jsonify({"as_of": time.time(), "spots": spots,
                    "windows": windows})


@app.route('/api/engine/advisor/artifact', methods=['POST'])
def post_engine_advisor_artifact():
    """Authenticated, body-bounded, immutable artifact ingest."""
    import hmac
    from engine.advisor import (AdvisorArtifactConflict,
                                ArtifactValidationError)
    from engine.config import config as cfg

    expected = str(getattr(cfg, "ENGINE_MIROFISH_INGEST_TOKEN", ""))
    if not expected:
        return jsonify({"error": "advisor ingest unavailable"}), 503
    authorization = request.headers.get("Authorization", "")
    scheme, separator, provided = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not provided:
        response = jsonify({"error": "bearer token required"})
        response.headers["WWW-Authenticate"] = "Bearer"
        return response, 401
    try:
        authenticated = hmac.compare_digest(
            provided.encode("utf-8"), expected.encode("utf-8"))
    except (TypeError, UnicodeError):
        authenticated = False
    if not authenticated:
        response = jsonify({"error": "invalid bearer token"})
        response.headers["WWW-Authenticate"] = "Bearer"
        return response, 401

    if request.content_length is not None \
            and request.content_length > _ADVISOR_MAX_BODY_BYTES:
        return jsonify({"error": "advisor artifact body too large"}), 413
    raw = request.stream.read(_ADVISOR_MAX_BODY_BYTES + 1)
    if len(raw) > _ADVISOR_MAX_BODY_BYTES:
        return jsonify({"error": "advisor artifact body too large"}), 413
    def no_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    try:
        payload = json.loads(raw.decode("utf-8"),
                             object_pairs_hook=no_duplicate_keys) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return jsonify({"error": "invalid JSON body"}), 400
    if not isinstance(payload, dict):
        return jsonify({"error": "advisor artifact must be a JSON object"}), 400

    try:
        result = _advisor_source().ingest(payload)
    except ArtifactValidationError as exc:
        return jsonify({"error": "invalid advisor artifact",
                        "detail": str(exc)}), 400
    except AdvisorArtifactConflict:
        return jsonify({"error": "advisor artifact run_id conflict"}), 409
    except Exception:  # noqa: BLE001 — fail closed without leaking internals
        logging.exception("advisor artifact ingest failed")
        return jsonify({"error": "advisor artifact persistence unavailable"}), 503
    return jsonify({"ok": True, **result})


@app.route('/api/engine/advisor/status', methods=['GET'])
def get_engine_advisor_status():
    try:
        return jsonify({"ok": True, **_advisor_source().status()})
    except Exception:  # noqa: BLE001 — status must not expose internals
        logging.exception("advisor status unavailable")
        return jsonify({"ok": False, "error": "advisor status unavailable"}), 503


@app.route('/terminal')
def terminal():
    """New V4.2 terminal UI (architecture §2.5/§2.6): `/` (registered below)
    and /terminal serve the terminal; the legacy dashboard stays reachable
    at /classic. Falls back to the classic template only while
    templates/terminal.html does not exist yet (pre-terminal-ui boots)."""
    if os.path.exists(os.path.join(app.template_folder, 'terminal.html')):
        return render_template('terminal.html')
    return render_template('index.html')


# `/` resolves to the TERMINAL UI (architecture §2.5: "old functionality
# preserved" is carried by /classic). Registered via add_url_rule AFTER the
# function definition above; there must be exactly ONE rule for '/' in this
# app — a duplicate registration would shadow it again (the dead-code defect
# scrutiny flagged on the streaming-api milestone).
app.add_url_rule('/', view_func=terminal, endpoint='terminal_root')


@app.route('/api/engine/state', methods=['GET'])
def get_engine_state():
    """Full consolidated engine snapshot (pinned shape, VAL-API-003)."""
    return jsonify(_stamp_ts(_engine_snapshot()))


@app.route('/api/engine/summary', methods=['GET'])
def get_engine_summary():
    """Lightweight oversight snapshot (dashboard polls this, not /state).

    /state deep-copies the unbounded window history + fills ledger, so it
    exceeds polling timeouts on long-lived processes. This carries only
    scalars + counts; wire shape is a stable subset contract.
    """
    try:
        from engine.appwiring import get_runtime
        from engine.state import get_state
        runtime = get_runtime(create=False)
        state = get_state()
        counts = state.window_counts()
        spots = state.spots_snapshot()
        body = {
            "ok": True,
            "running": bool(runtime is not None and runtime.is_running),
            "uptime_s": round(max(0.0, time.time() - (
                runtime.started_at or time.time())), 3) if runtime is not None else None,
            "windows": counts["windows"],
            "active_windows": counts["active_windows"],
            "spots": {a: {"price": s.get("price"), "ts": s.get("ts")}
                      for a, s in sorted(spots.items())},
            "broker": state.broker_scalars(),
            "risk": state.risk_snapshot(),
            "latency": state.latency_snapshot(),
            "gas": state.gas_snapshot(),
        }
    except Exception as e:              # noqa: BLE001 — degrade, never 500
        logging.warning("engine summary unavailable: %s", e)
        body = {"ok": False, "running": False, "uptime_s": None,
                "windows": 0, "active_windows": 0, "spots": {},
                "broker": {"deposited": 0.0, "cash": 0.0,
                           "realized_pnl": 0.0, "unrealized_pnl": 0.0,
                           "equity": 0.0},
                "risk": {}, "latency": None, "gas": {}}
    return jsonify(_stamp_ts(body))


@app.route('/api/engine/windows', methods=['GET'])
def get_engine_windows():
    """Window registry snapshot (VAL-API-004 countdown consistency).

    Windows-only build (Dec-15): the full state payload deep-copies the
    fills ledger + fair history — one /windows probe froze the strategy
    loop ~75s live (Dec-12 incident). Rows come from the same
    _window_api_record builder build_state_payload uses, so the wire
    shape is unchanged; only the unrelated snapshot sections are skipped.
    """
    try:
        from engine.appwiring import _window_api_record
        from engine.state import get_state
        state = get_state()
        wins = [_window_api_record(rec, books=state.books_snapshot())
                for rec in state.windows_snapshot().values()]
    except Exception as e:              # noqa: BLE001 — degrade, never 500
        logging.warning("engine windows unavailable: %s", e)
        wins = []
    wins = sorted(wins, key=lambda w: str(w.get("id")))
    return jsonify({"windows": wins, "count": len(wins),
                    "ts": time.time()})


@app.route('/api/engine/tape', methods=['GET'])
def get_engine_tape():
    """Execution tape, newest-first, capped by ?limit= (VAL-API-005)."""
    limit, err = _parse_limit("limit", default=50, maximum=500)
    if err is not None:
        return err
    try:
        from engine.state import get_state
        events = get_state().tape.snapshot(limit=limit)   # ascending ids
    except Exception as e:              # noqa: BLE001 — degraded tape
        logging.warning("tape read failed: %s", e)
        events = []
    events.reverse()                    # newest-first wire order
    return jsonify(events)


@app.route('/api/engine/orders', methods=['GET'])
def get_engine_orders():
    """Order book rows; ?status=OPEN|FILLED|CANCELLED filters (VAL-API-007)."""
    status = (request.args.get("status") or "").strip().upper()
    if status and status not in _ORDER_STATUSES:
        return jsonify({"error": f"invalid status: {status!r}; expected one "
                                 f"of {list(_ORDER_STATUSES)}"}), 400
    sql = ("SELECT id, window_id, token_id, side, price_cents, size, kind, "
           "status, created_at, filled_at FROM engine_orders")
    params: tuple = ()
    if status:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY created_at DESC LIMIT 2000"
    try:
        rows = _repo().query(sql, params)
    except Exception as e:              # noqa: BLE001 — degraded DB read
        logging.warning("orders read failed: %s", e)
        rows = []
    orders = []
    for r in rows:
        d = dict(r)
        d["created_at"] = float(d.get("created_at") or 0.0)
        if d.get("filled_at") is not None:
            d["filled_at"] = float(d["filled_at"])
        orders.append(d)
    return jsonify(orders)


@app.route('/api/engine/fills', methods=['GET'])
def get_engine_fills():
    """Fill ledger, newest-first, capped by ?limit= (VAL-API-006)."""
    limit, err = _parse_limit("limit", default=100, maximum=10000)
    if err is not None:
        return err
    sql = ("SELECT f.id, f.order_id, f.window_id, f.side, f.price_cents, "
           "f.size, f.fee_usd, f.gas_usd, f.liquidity, f.ts, "
           "o.token_id, o.kind FROM engine_fills f "
           "LEFT JOIN engine_orders o ON o.id = f.order_id "
           "ORDER BY f.ts DESC "
           f"LIMIT {int(limit)}")
    try:
        rows = _repo().query(sql)
    except Exception as e:              # noqa: BLE001 — degraded DB read
        logging.warning("fills read failed: %s", e)
        rows = []
    fills = []
    for r in rows:
        d = dict(r)
        d["id"] = int(d.get("id") or 0)
        d["price_cents"] = float(d.get("price_cents") or 0.0)
        d["size"] = int(d.get("size") or 0)
        d["fee_usd"] = float(d.get("fee_usd") or 0.0)
        d["gas_usd"] = float(d.get("gas_usd") or 0.0)
        d["ts"] = float(d.get("ts") or 0.0)
        fills.append(d)
    return jsonify(fills)


@app.route('/api/engine/equity', methods=['GET'])
def get_engine_equity():
    """Full equity curve, oldest-first, capped by ?limit=.

    ?daily=1&days=N returns the last sample per UTC day over the trailing
    N days instead (dashboard 7d/30d P&L; the raw curve's newest-window cap
    spans only ~3d at the append rate, so week-old baselines never ship).
    """
    if request.args.get("daily") in ("1", "true"):
        try:
            days = int(request.args.get("days") or 32)
        except (TypeError, ValueError):
            return jsonify({"error": "invalid days"}), 400
        if days < 1 or days > 366:
            return jsonify({"error": "invalid days"}), 400
        try:
            return jsonify(_repo().equity_daily(days=days))
        except Exception as e:          # noqa: BLE001 — degraded DB read
            logging.warning("equity daily read failed: %s", e)
            return jsonify([])
    limit, err = _parse_limit("limit", default=20000, maximum=100000)
    if err is not None:
        return err
    try:
        curve = _repo().equity_curve(limit=limit)
    except Exception as e:              # noqa: BLE001 — degraded DB read
        logging.warning("equity read failed: %s", e)
        curve = []
    return jsonify(curve)


@app.route('/api/engine/positions', methods=['GET'])
def get_engine_positions():
    """Open position book (VAL-API-006 aggregation consistency)."""
    try:
        rows = _repo().query(
            "SELECT window_id, side, shares, avg_price_cents "
            "FROM engine_positions WHERE shares > 0 "
            "ORDER BY window_id, side")
    except Exception as e:              # noqa: BLE001 — degraded DB read
        logging.warning("positions read failed: %s", e)
        rows = []
    positions = []
    for r in rows:
        wid = r["window_id"]
        side = r["side"]
        shares = int(r["shares"])
        avg = float(r["avg_price_cents"] or 0.0)
        positions.append({
            "window_id": wid,
            "side": side,
            "shares": shares,
            "avg_price_cents": avg,
            "cost_basis_usd": round(shares * avg / 100.0, 6),
            "mark_mid_cents": _position_mark(wid, side),
        })
    return jsonify(positions)


def _position_mark(window_id, side):
    """Live book mid in the row's side terms (None when unquoted/degraded).

    Read-only against the in-process broker (no DB, no venue): O(1) per row
    via window_copy + single-token book lookup. mark_mid() quotes UP-space,
    so DOWN rows mirror (100 − up). Anything unresolved — no runtime (tests),
    unknown window, dead book — is None, never fabricated.
    """
    try:
        from engine.appwiring import get_runtime
        rt = get_runtime(create=False)
        broker = rt.broker if rt is not None else None
        if broker is None:
            return None
        up_mid = broker.mark_mid(str(window_id))
        if up_mid is None:
            return None
        up_mid = float(up_mid)
        if str(side).upper() == "DOWN":
            up_mid = 100.0 - up_mid
        return round(up_mid, 4)
    except Exception:  # noqa: BLE001 — marks are advisory, never fatal
        return None


@app.route('/api/engine/telemetry', methods=['GET'])
def get_engine_telemetry():
    """Footer-panel numbers (VAL-API-008): trade sizes, VWAP, deposits,
    volume, fill count + poller debug-seam states."""
    deposits = 0.0
    try:
        rows = _repo().query(
            "SELECT deposited, cash, realized_pnl, peak_equity "
            "FROM engine_cash WHERE id=1")
        if rows:
            deposits = float(rows[0]["deposited"] or 0.0)
    except Exception as e:              # noqa: BLE001 — fresh/degraded DB
        logging.debug("engine_cash read failed: %s", e)

    sizes, vwap_sum, volume, fill_count = [], 0.0, 0.0, 0
    # Aggregate in SQL: pulling every engine_fills row into Python is O(n)
    # per request and degraded past curl timeouts once the table reached
    # ~200k rows during long paper sessions.
    try:
        agg = _repo().query(
            "SELECT COUNT(*) AS n, "
            "COALESCE(SUM(size), 0) AS total_size, "
            "COALESCE(SUM(price_cents * size), 0) AS px_size_sum, "
            "MIN(price_cents * size) AS min_px_size, "
            "MAX(price_cents * size) AS max_px_size "
            "FROM engine_fills")
        if agg:
            row = agg[0]
            fill_count = int(row["n"] or 0)
            volume = float(row["px_size_sum"] or 0) / 100.0
            vwap_sum = volume
    except Exception as e:              # noqa: BLE001 — degraded DB read
        logging.debug("fills telemetry read failed: %s", e)

    median_size, avg_size = 0.0, 0.0
    try:
        rows = _repo().query(
            "SELECT size FROM engine_fills ORDER BY size LIMIT 2 OFFSET ("
            "SELECT COUNT(*)/2 - 1 FROM engine_fills)")
        vals = [int(r["size"] or 0) for r in rows]
        if len(vals) == 1:
            median_size = float(vals[0])
        elif len(vals) >= 2:
            median_size = (vals[0] + vals[1]) / 2.0
        total = _repo().query(
            "SELECT COALESCE(AVG(CAST(size AS REAL)), 0) AS a FROM engine_fills")
        avg_size = float(total[0]["a"]) if total else 0.0
    except Exception as e:              # noqa: BLE001 — degraded DB read
        logging.debug("fill size stats read failed: %s", e)

    latency = {"median_ms": 0.0, "p95_ms": 0.0}
    pollers = {}
    try:
        from engine.appwiring import get_runtime
        runtime = get_runtime(create=False)
        if runtime is not None:
            latency = _engine_snapshot().get("latency") or latency
            pollers = runtime.pollers_health()
    except Exception as e:              # noqa: BLE001 — degraded probe
        logging.debug("runtime telemetry probe failed: %s", e)

    return jsonify({
        "median_size": median_size,
        "avg_size": avg_size,
        "vwap_sum": round(vwap_sum, 6),
        "deposits": round(deposits, 6),
        "volume": round(volume, 6),
        "fill_count": fill_count,
        "latency": latency,
        "pollers": pollers,
        "ts": time.time(),
    })


# ---------------------------------------------------------------------------
# live pilot surface (Gate 5) — read-only, no keys, no trading actions
# ---------------------------------------------------------------------------
# The dashboard is a read-only oversight consumer: it needs live outcome
# rows + halt/slot/notional state to render real trading results. These two
# endpoints expose exactly that and nothing else — no key material, no
# arm/confirm/send, no chain queries (recon owns dollar-truth via its own
# jobs). Both degrade to empty/zero JSON on DB errors, never 500.

@app.route('/api/engine/live/fills', methods=['GET'])
def get_engine_live_fills():
    """Live outcome rows, newest-first, capped by ?limit= (Gate 5 pilot)."""
    limit, err = _parse_limit("limit", default=100, maximum=1000)
    if err is not None:
        return err
    try:
        rows = _repo().live_fill_rows(limit=limit)
    except Exception as e:              # noqa: BLE001 — degraded DB read
        logging.warning("live fills read failed: %s", e)
        rows = []
    fills = []
    for r in rows:
        try:
            fills.append({
                "id": int(r.get("id") or 0),
                "arm_id": r.get("arm_id"),
                "window_id": r.get("window_id"),
                "token_id": r.get("token_id"),
                "side": r.get("side"),
                "kind": r.get("kind"),
                "limit_cents": r.get("limit_cents"),
                "size": r.get("size"),
                "avg_fill_cents": r.get("avg_fill_cents"),
                "status": r.get("status"),
                "reason": r.get("reason"),
                "polymarket_order_id": r.get("polymarket_order_id"),
                "tx_hash": r.get("tx_hash"),
                "ts": float(r.get("ts") or 0.0),
            })
        except Exception:               # noqa: BLE001 — skip bad row
            continue
    return jsonify(fills)


@app.route('/api/engine/live/status', methods=['GET'])
def get_engine_live_status():
    """Live pilot state: enabled/auto flags, halt, slot, notional, counts."""
    import os as _os
    try:
        from engine.config import config as cfg
        from engine import storage as _storage
        repo = _storage.EngineRepository(cfg.ENGINE_DB_PATH)
        try:
            halt = repo.get_halt()
        except Exception:               # noqa: BLE001 — degraded read
            halt = {"reason": "halt unreadable", "ts": 0.0}
        try:
            slots = repo.slot_held()
        except Exception:               # noqa: BLE001 — degraded read
            slots = []
        try:
            notional = float(repo.live_notional_today())
        except Exception:               # noqa: BLE001 — degraded read
            notional = 0.0
        try:
            count_rows = repo.query(
                "SELECT status, COUNT(*) c FROM engine_live_fills "
                "GROUP BY status")
            counts = {str(r["status"]): int(r["c"] or 0) for r in count_rows}
        except Exception:               # noqa: BLE001 — degraded read
            counts = {}
        try:
            bets_today = int(repo.live_bets_today())
        except Exception:               # noqa: BLE001 — degraded read
            bets_today = 0
        body = {
            "live_enabled": _os.environ.get(
                "ENGINE_LIVE_TRADING_ENABLED", "0") not in (
                    "0", "", "false", "False"),
            "auto_pilot": _os.environ.get(
                "ENGINE_LIVE_AUTO_PILOT", "0") not in (
                    "0", "", "false", "False"),
            "parity_mode": bool(getattr(cfg, "ENGINE_LIVE_PARITY_MODE", False)),
            "halt": halt,
            "slot_held": slots,
            "live_notional_today_usd": notional,
            "bets_today_utc": bets_today,
            "daily_cap_usd": float(cfg.ENGINE_LIVE_DAILY_NOTIONAL_CAP_USD),
            "max_gross_usd": float(cfg.ENGINE_LIVE_MAX_GROSS_USD),
            "max_single_shares": int(cfg.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES),
            "taker_max_price_cents": int(cfg.ENGINE_LIVE_TAKER_MAX_PRICE_CENTS),
            "max_open_windows": int(getattr(cfg, "ENGINE_LIVE_MAX_OPEN_WINDOWS", 1)),
            "max_window_usd": float(getattr(cfg, "ENGINE_LIVE_MAX_WINDOW_USD", 200.0)),
            "max_daily_bets": int(getattr(cfg, "ENGINE_LIVE_MAX_DAILY_BETS", 0)),
            "equity_floor_usd": float(getattr(cfg, "ENGINE_LIVE_EQUITY_FLOOR_USD", 0.0)),
            "counts_by_status": counts,
            "total_fills": sum(counts.values()),
        }
    except Exception as e:              # noqa: BLE001 — degrade, never 500
        logging.warning("live status unavailable: %s", e)
        body = {"live_enabled": False, "auto_pilot": False, "halt": None,
                "slot_held": [], "live_notional_today_usd": 0.0,
                "daily_cap_usd": 0.0, "max_gross_usd": 0.0,
                "max_single_shares": 0, "taker_max_price_cents": 0,
                "counts_by_status": {}, "total_fills": 0}
    return jsonify(_stamp_ts(body))


# paper-mirror-live shadow lane — read-only, no keys, no trading actions
# ---------------------------------------------------------------------------
# Same degrade-to-empty contract as the live surface: what the pilot WOULD
# have done on paper flow (accepts + skip funnel). Settled P&L stays offline
# (scripts/mirror_live.py Gamma pass over the mirror ledger); these endpoints
# carry counts, funnel, and raw rows only — never dollar-truth.

@app.route('/api/engine/mirror/fills', methods=['GET'])
def get_engine_mirror_fills():
    """Mirror verdict rows, newest-first, capped by ?limit=."""
    limit, err = _parse_limit("limit", default=100, maximum=1000)
    if err is not None:
        return err
    try:
        rows = _repo().mirror_fill_rows(limit=limit)
    except Exception as e:              # noqa: BLE001 — degraded DB read
        logging.warning("mirror fills read failed: %s", e)
        rows = []
    fills = []
    for r in rows:
        try:
            fills.append({
                "id": int(r.get("id") or 0),
                "window_id": r.get("window_id"),
                "token_id": r.get("token_id"),
                "side": r.get("side"),
                "kind": r.get("kind"),
                "limit_cents": r.get("limit_cents"),
                "avg_fill_cents": (
                    float(r["avg_fill_cents"])
                    if r.get("avg_fill_cents") is not None else None),
                "size": r.get("size"),
                "paper_size": (
                    int(r["paper_size"])
                    if r.get("paper_size") is not None else None),
                "status": r.get("status"),
                "reason": r.get("reason"),
                "ts": float(r.get("ts") or 0.0),
            })
        except Exception:               # noqa: BLE001 — skip bad row
            continue
    return jsonify(fills)


@app.route('/api/engine/mirror/status', methods=['GET'])
def get_engine_mirror_status():
    """Mirror lane state, logic version and explicit comparison scope."""
    try:
        from engine.config import config as cfg
        from engine.mirror import mirror_scope, mirror_version
        from engine import storage as _storage
        repo = _storage.EngineRepository(cfg.ENGINE_DB_PATH)
        try:
            count_rows = repo.query(
                "SELECT status, COUNT(*) c FROM engine_mirror_fills "
                "GROUP BY status")
            counts = {str(r["status"]): int(r["c"] or 0) for r in count_rows}
        except Exception:               # noqa: BLE001 — degraded read
            counts = {}
        try:
            funnel_rows = repo.query(
                "SELECT reason, COUNT(*) c FROM engine_mirror_fills "
                "WHERE status = 'MIRROR_SKIP' GROUP BY reason "
                "ORDER BY c DESC LIMIT 20")
            funnel = [{str(r["reason"]): int(r["c"] or 0)}
                      for r in funnel_rows]
        except Exception:               # noqa: BLE001 — degraded read
            funnel = []
        try:
            today_rows = repo.query(
                "SELECT COUNT(*) c FROM engine_mirror_fills "
                "WHERE status = 'MIRROR_ACCEPT' "
                "AND date(ts, 'unixepoch') = date('now')")
            today = int(today_rows[0]["c"] or 0) if today_rows else 0
        except Exception:               # noqa: BLE001 — degraded read
            today = 0
        body = {
            "mirror_enabled": bool(cfg.ENGINE_PAPER_MIRROR_LIVE),
            "logic_version": mirror_version(),
            "scope": mirror_scope(),
            "counts_by_status": counts,
            "total_verdicts": sum(counts.values()),
            "accepts_today_utc": today,
            "skip_funnel": funnel,
        }
    except Exception as e:              # noqa: BLE001 — degrade, never 500
        logging.warning("mirror status unavailable: %s", e)
        body = {"mirror_enabled": False, "logic_version": 3,
                "scope": "TAKER entries only; hold to official settlement; "
                         "paper TRIM/MINT exits excluded; no online FOK-kill model",
                "counts_by_status": {}, "total_verdicts": 0,
                "accepts_today_utc": 0, "skip_funnel": []}
    return jsonify(_stamp_ts(body))


# ---------------------------------------------------------------------------
# debug hooks (architecture §2.7) — gated behind ENGINE_DEBUG=1
# ---------------------------------------------------------------------------
# Sanctioned validation surfaces: kill/revive a named poller (spot|gamma|
# clob) and runtime config overrides. POST /reset is FORBIDDEN by design
# (restart-recovery invariant §3.4) and exists nowhere.
#
# The three POST routes are always REGISTERED so their refusal behavior is
# observable (404 JSON when ENGINE_DEBUG is unset), but _guard_debug_when_
# disabled() rejects every request unless config.ENGINE_DEBUG is on right
# now (VAL-API-015).

def _debug_enabled() -> bool:
    from engine.config import config as cfg
    return bool(cfg.ENGINE_DEBUG)


def _debug_refused():
    """404 JSON (route effectively absent when ENGINE_DEBUG is unset)."""
    return jsonify({"error": "debug endpoints disabled "
                             "(set ENGINE_DEBUG=1 to enable)"}), 404


def _debug_json_body():
    """Parsed JSON object or None (malformed/absent body → caller 400s)."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


_POLLER_TARGETS = ("spot", "gamma", "clob")


def _poller_for(target: str):
    """Resolve a poller target to its kill/revive seam owner, or None."""
    from engine.appwiring import get_runtime
    runtime = get_runtime(create=False)
    if runtime is None:
        return None
    return {"spot": lambda: runtime.spot_feed,
            "gamma": lambda: runtime.shortwindow,
            "clob": lambda: runtime.clob_client}[target]()


def do_kill_poller():
    data = _debug_json_body()
    target = str((data or {}).get("target") or "").strip().lower()
    if target not in _POLLER_TARGETS:
        return jsonify({"error": f"invalid target: {target!r}; expected "
                                 f"one of {list(_POLLER_TARGETS)}"}), 400
    poller = _poller_for(target)
    if poller is None:
        return jsonify({"ok": False,
                        "error": "engine not running"}), 503
    poller.kill_loop()
    return jsonify({"ok": True, "target": target, "action": "kill",
                    "killed": True})


def do_revive_poller():
    data = _debug_json_body()
    target = str((data or {}).get("target") or "").strip().lower()
    if target not in _POLLER_TARGETS:
        return jsonify({"error": f"invalid target: {target!r}; expected "
                                 f"one of {list(_POLLER_TARGETS)}"}), 400
    poller = _poller_for(target)
    if poller is None:
        return jsonify({"ok": False,
                        "error": "engine not running"}), 503
    poller.revive_loop()
    return jsonify({"ok": True, "target": target, "action": "revive",
                    "killed": False})


def do_set_config():
    data = _debug_json_body()
    key = str((data or {}).get("key") or "").strip()
    if not key:
        return jsonify({"error": "'key' is required"}), 400
    if "value" not in data:
        return jsonify({"error": "'value' is required"}), 400
    from engine.config import resolve_config_key, DOCUMENTED_KEYS, config
    canon = resolve_config_key(key)
    if canon is None:
        return jsonify({"error": f"undocumented config key: {key!r}",
                        "documented": sorted(DOCUMENTED_KEYS)}), 400
    try:
        old = getattr(config, canon)
        config.set_value(canon, data["value"])
    except (KeyError, TypeError, ValueError) as e:
        return jsonify({"error": f"cannot set {key!r}: {e}"}), 400
    return jsonify({"ok": True, "key": canon, "old": old,
                    "value": getattr(config, canon)})


def do_shadow_all():
    """Gate 2: read the live shadow log (intended-live order mirror)."""
    from engine.appwiring import get_runtime
    runtime = get_runtime(create=False)
    if runtime is None:
        return jsonify({"ok": False,
                        "error": "engine not running"}), 503
    entries = runtime.live_executor.shadow_all()
    return jsonify({"ok": True, "count": len(entries), "shadow": entries})


app.add_url_rule("/api/engine/debug/kill-poller", view_func=do_kill_poller,
                 methods=["POST"], endpoint="debug_kill_poller")
app.add_url_rule("/api/engine/debug/revive-poller",
                 view_func=do_revive_poller, methods=["POST"],
                 endpoint="debug_revive_poller")
app.add_url_rule("/api/engine/debug/set-config", view_func=do_set_config,
                 methods=["POST"], endpoint="debug_set_config")
app.add_url_rule("/api/engine/debug/shadow", view_func=do_shadow_all,
                 methods=["GET"], endpoint="debug_shadow")


@app.before_request
def _guard_debug_when_disabled():
    """Runtime gate: debug routes refuse unless config.ENGINE_DEBUG is on
    right now (VAL-API-015). /reset is refused even in debug mode — the
    restart-recovery invariant (§3.4) forbids it unconditionally."""
    if request.path.startswith("/api/engine/debug/"):
        if not _debug_enabled():
            return _debug_refused()
        if request.path.rstrip("/").endswith("/reset"):
            return jsonify({"error": "/reset is forbidden by design "
                             "(restart-recovery invariant)"}), 403
    return None


# ---------------------------------------------------------------------------
# JSON error contracts (VAL-API-013 / VAL-API-014)
# ---------------------------------------------------------------------------

@app.errorhandler(404)
def _not_found(err):
    """JSON 404 everywhere under /api/* (unknown engine routes included);
    HTML pages keep their normal 404 handling outside the API tree."""
    if request.path.startswith(("/api/", "/prediction_memory/")):
        return jsonify({"error": "not found",
                        "path": request.path}), 404
    return err


@app.errorhandler(405)
def _method_not_allowed(err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "method not allowed",
                        "path": request.path}), 405
    return err


@app.errorhandler(Exception)
def _unhandled_error(err):
    """Last-resort JSON errors on the API tree — malformed input must never
    surface an HTML stack trace page (VAL-API-014)."""
    from werkzeug.exceptions import HTTPException
    if isinstance(err, HTTPException):
        if request.path.startswith("/api/") \
                and err.code is not None and err.code >= 400:
            return jsonify({"error": err.description or err.name}), err.code
        return err
    logging.exception("unhandled error on %s", request.path)
    if request.path.startswith("/api/"):
        return jsonify({"error": "internal server error"}), 500
    return err


# ---------------------------------------------------------------------------
# Broadcaster ⇄ Socket.IO bridge
# ---------------------------------------------------------------------------
# The engine's Broadcaster thread fans out into the /terminal namespace via
# plain callbacks; socket emissions happen on that thread exactly like the
# architecture sketch (§2.3 Broadcaster → socketio.emit). In test clients /
# non-socket contexts the same callbacks stay safe (Flask-SocketIO queues
# through its own message queue).

def _emit_to_terminal(event: str, payload: dict) -> None:
    if socketio is None:
        return
    try:
        socketio.emit(event, payload, namespace="/terminal")
    except Exception:                   # noqa: BLE001 — streaming never fatal
        logging.exception("socket emit failed for %s", event)


_BROADCAST_WIRED = False
_BRIDGE_ATTACHED = False


def wire_broadcaster_for_tests() -> bool:
    """Subscribe Socket.IO emitters to the live Broadcaster (idempotent).

    Called automatically after start_engine_once() in __main__; exposed so
    tests can attach the bridge to a runtime they control. The sink is
    attached to every NEW runtime's broadcaster while the bridge is armed:
    ``_BRIDGE_ATTACHED`` only prevents duplicate subscriptions on the SAME
    broadcaster (a second wire call must not double-emit), so a fresh
    runtime (tests, restart) picks the bridge up automatically.
    """
    global _BROADCAST_WIRED
    if socketio is None:
        return False

    def sink(name: str, payload: dict) -> None:
        mapping = {"state_tick": "state_tick", "tape_event": "tape_event",
                   "fill_event": "fill_event",
                   "lifecycle_event": "lifecycle_event"}
        event = mapping.get(name)
        if event is not None:
            _emit_to_terminal(event, payload)

    def subscribe_once(broadcaster) -> None:
        """Attach the sink unless THIS broadcaster already has it."""
        for existing in getattr(broadcaster, "_subs", []):
            if getattr(existing, "_bridge_sink", False):
                return
        sink._bridge_sink = True
        broadcaster.subscribe(sink)

    try:
        from engine import appwiring as aw
        runtime = aw.get_runtime(create=False)
        if runtime is not None:
            subscribe_once(runtime.broadcaster)
        else:
            # no runtime yet: arm the construction hook (idempotent) so the
            # bridge attaches to whichever runtime is created next.
            from engine import appwiring as _aw
            if not getattr(_aw.EngineRuntime.__init__, "_bridge_hook", False):
                original_init = _aw.EngineRuntime.__init__

                def patched_init(self, *args, **kwargs):
                    global _BRIDGE_ATTACHED
                    original_init(self, *args, **kwargs)
                    if not _BRIDGE_ATTACHED:
                        subscribe_once(self.broadcaster)
                        _BRIDGE_ATTACHED = True

                patched_init._bridge_hook = True
                _aw.EngineRuntime.__init__ = patched_init
        _BROADCAST_WIRED = True
    except Exception:                   # noqa: BLE001 — degraded streaming
        logging.exception("broadcaster bridge wiring failed")
    return _BROADCAST_WIRED


def _shutdown_runtime(*_args):
    """Graceful engine stop: final durable flush + DB ownership release.

    Without this, SIGTERM (systemd / `kill PID`) hard-exits the dev
    server and skips EngineRuntime.stop() entirely — the final ledger
    flush never runs and the advisory ledger_owner row is left behind
    (the next boot then waits out a stale-owner takeover).
    """
    try:
        from engine.appwiring import get_runtime
        rt = get_runtime(create=False)
        if rt is not None:
            rt.stop()
    except Exception as e:
        logging.error("engine shutdown failed (degraded): %s", e)


def _on_sigterm(signum, _frame):
    # Named (not inline) so the next clean exit identifies itself in
    # Loki: an external SIGTERM (kubelet/human kill — Gate-1 clock
    # resets) logs signum+pid+engine-uptime, while a silent exit 0 with
    # NO such line means an in-app exit path. 2026-10-23: the 10-22
    # restart exited 0 with zero log context and cost a full forensics
    # drill to attribute.
    uptime = "?"
    try:
        from engine.appwiring import get_runtime
        rt = get_runtime(create=False)
        started = getattr(rt, "started_at", None) if rt is not None else None
        if started:
            uptime = f"{time.time() - started:.0f}s"
    except Exception:
        pass
    logging.warning("SIGTERM received (signum=%s pid=%s engine_uptime=%s) — clean shutdown, Gate-1 clock resets",
                    signum, os.getpid(), uptime)
    _shutdown_runtime()
    exit(0)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
    # Engine threads live in THIS process (exactly once) — feature
    # app-engine-wiring; must run before serving so /api/engine/* sees state.
    start_engine_once()
    wire_broadcaster_for_tests()

    import atexit
    import signal

    atexit.register(_shutdown_runtime)
    signal.signal(signal.SIGTERM, _on_sigterm)

    # socketio.run (architecture §2.5): Werkzeug serving with threads —
    # use_reloader=False keeps the engine single-process deterministic, and
    # threaded=True (SocketIO's default here) stops one slow tick from
    # SocketIO's default here) stops one slow tick from
    # stalling unrelated health/state responses (round-1 user testing).
    # ponytail: debug off unless FLASK_DEBUG=1 — the debugger in prod is a
    # remote-code-execution hole behind a PIN.
    socketio.run(app, host='0.0.0.0', port=5002,
                 debug=os.environ.get("FLASK_DEBUG", "0") == "1",
                 use_reloader=False, allow_unsafe_werkzeug=True)
