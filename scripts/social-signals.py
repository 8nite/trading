#!/usr/bin/env python3
"""Social-triggered trading engine for the MT4 signal strategies.

Evaluates StockTwits SVC signals (sentiment × volume change) for the MT4
instruments and, when an opportunity fires, publishes OPEN/CLOSE signals to
signal-api (the MT4 executor EA polls and executes them with the SL/TP baked
into the order).

Research basis:
- Polarity alone tracks same-day price; polarity × volume spike predicts
  next-day returns (Springer 2023; arXiv 2508.02089: +70% vs B&H in 2023).
- Horizon 1–3 days, fast decay → time stop + momentum-decay exits.
- Unconditional sentiment has ~zero edge — trade ONLY at volume-spike events
  with PRICE CONFIRMATION (digest 2026-08-14: Ranco 2015, Digital Finance
  2023, arXiv 2504.10078 — ~4% of symbol-days carry signal; sparse is correct).
- Per-trade cost floor: SL distance ≥ COST_FLOOR_MULT × live spread — a scalp
  whose stop is a few spreads away is structurally net-negative (WTI ~4bps RT).

Exit plans (all three are active):
1. Hard SL/TP on the order — ATR14(H1) multiples, RR 2:1 (broker-enforced).
2. Time stop — CLOSE after SOCIAL_HOLD_HOURS (default 48h, the SVC decay point;
   research ceiling is 3 days — 48h is within it).
3. Momentum stop — CLOSE when current |SVC| decays >60% or flips sign vs entry.

Safety:
- DRY RUN by default (SOCIAL_TRADING_DRYRUN=1): logs decisions, never publishes.
- Live requires SOCIAL_TRADING_DRYRUN=0 explicitly.
- Never enters when: crowd flag (fade risk), open position on the SAME symbol
  (matches executor EA per-symbol semantics), signal cooldown not elapsed,
  daily cap reached, FOMC/CPI ±24h blackout, price does not confirm the
  sentiment direction, or SL distance < cost floor.

Usage: social-signals.py [signal-api-url] [api-key]
Env:   SOCIAL_TRADING_DRYRUN (default 1), SOCIAL_SVC_ENTRY, SOCIAL_POLARITY_ENTRY,
       SOCIAL_MIN_MSGS, SOCIAL_HOLD_HOURS, SOCIAL_COOLDOWN_HOURS,
       SOCIAL_ATR_SL, SOCIAL_ATR_TP, SOCIAL_MAX_DAILY,
       SOCIAL_CONFIRM_ATR (default 0.5 — confirmation move ≥ this × ATR),
       SOCIAL_COST_FLOOR_MULT (default 5 — SL distance ≥ this × spread),
       SOCIAL_ECON_BLACKOUT (default 1 — FOMC/CPI ±24h entry blackout),
       SOCIAL_CONTRARIAN_GATE (default 1 — block crowded-spike fades when
         volume z AND polarity z both ≥ |SOCIAL_CONTRARIAN_Z_THRESHOLD|),
       SOCIAL_CONTRARIAN_Z_THRESHOLD (default 2.0 — |z| for "extreme"),
       SOCIAL_HYSTERESIS (default 1 — alert on band transitions not level crossings),
       DASHBOARD_URL, INGEST_API_KEY (optional — pushes trade state to the dashboard)
"""
import json, os, random, sys, time, math, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import pull_social as ps  # noqa: E402  (reuses StockTwits fetch + SVC computation)

# Module-level config from ENV ONLY (not sys.argv) — sys.argv overrides apply
# only when the file is executed as a script (see _apply_cli_args in main()).
# This keeps the import side-effect-safe: no NameError, no sys.exit, no
# misconfigured values from pytest's own argv.
API = os.environ.get("SIGNAL_API_BASE_URL", "https://signal-api.nexvision.cc")
KEY = os.environ.get("SIGNAL_API_KEY", "")
DASH = os.environ.get("DASHBOARD_URL", "http://127.0.0.1:3010")
INGEST_KEY = os.environ.get("INGEST_API_KEY", "")

DRYRUN = os.environ.get("SOCIAL_TRADING_DRYRUN", "1") == "1"
SVC_ENTRY = float(os.environ.get("SOCIAL_SVC_ENTRY", "0.25"))
POLARITY_ENTRY = float(os.environ.get("SOCIAL_POLARITY_ENTRY", "0.05"))
MIN_MSGS = int(os.environ.get("SOCIAL_MIN_MSGS", "20"))
HOLD_HOURS = float(os.environ.get("SOCIAL_HOLD_HOURS", "48"))
COOLDOWN_HOURS = float(os.environ.get("SOCIAL_COOLDOWN_HOURS", "4"))
ATR_SL = float(os.environ.get("SOCIAL_ATR_SL", "1.5"))
ATR_TP = float(os.environ.get("SOCIAL_ATR_TP", "3.0"))
MAX_DAILY = int(os.environ.get("SOCIAL_MAX_DAILY", "2"))
CONFIRM_ATR = float(os.environ.get("SOCIAL_CONFIRM_ATR", "0.5"))
COST_FLOOR_MULT = float(os.environ.get("SOCIAL_COST_FLOOR_MULT", "5"))
ECON_BLACKOUT = os.environ.get("SOCIAL_ECON_BLACKOUT", "1") == "1"
BLACKOUT_HOURS = 24
STRATEGY_ID = os.environ.get("SOCIAL_STRATEGY_ID", "sr-breakout-v1")
SOURCE = os.environ.get("SOCIAL_SOURCE", "social-svc")
STATE_FILE = os.path.join(ps.CACHE_DIR, "social-trades.json")

# ── Gates v3 env kill switches (default ON for pure-risk additions per arch D1) ──
# Contrarian gate: block entries when volume z AND polarity z both extreme.
CONTRARIAN_GATE = os.environ.get("SOCIAL_CONTRARIAN_GATE", "1") == "1"
# Band hysteresis: alert/state changes on band transitions, not level crossings.
HYSTERESIS = os.environ.get("SOCIAL_HYSTERESIS", "1") == "1"
# |z| threshold for "extreme" in the contrarian gate.
CONTRARIAN_Z = float(os.environ.get("SOCIAL_CONTRARIAN_Z_THRESHOLD", "2.0"))
# Rolling history window size for z-score computation.
HISTORY_WINDOW = int(os.environ.get("SOCIAL_HISTORY_WINDOW", "30"))
# Band thresholds for hysteresis (SVC-based: bearish / neutral / bullish).
BAND_BOUNDS = [(-float("inf"), -SVC_ENTRY, "bearish"),
               (-SVC_ENTRY, SVC_ENTRY, "neutral"),
               (SVC_ENTRY, float("inf"), "bullish")]

# Per-symbol strategy timeframe (mirrors signal-api strategyTimeframe(): the
# poll endpoint auto-overrides the timeframe, so signals must match).
STRAT_TF = {"XAUUSD": "M1", "BTCUSD": "H1", "USDINDEX": "H1", "WTI": "M1"}

# Price-confirmation lookback (bars) per timeframe: the sentiment spike must
# be confirmed by a same-direction move over the last ~30-60 minutes.
CONFIRM_BARS = {"M1": 45, "H1": 1}

# High-impact macro events — entry blackout ±BLACKOUT_HOURS (research rule:
# short-horizon crowd euphoria around events mean-reverts). FOMC = decision
# day (2nd day of each 2026 meeting, statement 14:00 ET ≈ 18/19:00 UTC — the
# ±24h window makes the hour irrelevant). CPI = BLS 2026 release schedule
# (8:30 ET); dates after Sep 2026 should be re-verified quarterly from BLS.
ECON_BLACKOUT_EVENTS = {
    # FOMC decision days 2026
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
    "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
    # US CPI releases 2026
    "2026-01-13", "2026-02-11", "2026-03-11", "2026-04-10",
    "2026-05-12", "2026-06-10", "2026-07-14", "2026-08-12",
    "2026-09-11", "2026-10-13", "2026-11-10", "2026-12-10",
}


def econ_blackout_event(now):
    """Return the event date-string if `now` is within ±BLACKOUT_HOURS of any
    high-impact macro event, else None."""
    for d in ECON_BLACKOUT_EVENTS:
        ev = datetime.strptime(d, "%Y-%m-%d").replace(
            hour=13, tzinfo=timezone.utc)  # ~release time in UTC
        if abs((now - ev).total_seconds()) <= BLACKOUT_HOURS * 3600:
            return d
    return None

# ── Gates v3: pure functions (tested directly, integration via main) ──

def compute_zscore(value, history):
    """Z-score of *value* relative to a history list of prior readings.

    Returns 0.0 when history is too short or has zero variance (no
    crowding signal can be extracted → gate stays open).
    """
    if not history or len(history) < 2:
        return 0.0
    mean = sum(history) / len(history)
    var = sum((x - mean) ** 2 for x in history) / len(history)
    std = var ** 0.5
    if std == 0:
        return 0.0
    return (value - mean) / std


def contrarian_gate(volume_z, polarity_z, threshold=None):
    """Block entries when both volume z-score AND polarity z-score are extreme
    (crowding). Returns (blocked: bool, reason: str|None).

    Reason precedence: this gate is checked *before* price-confirmation in the
    entry chain, so when both would fire only the contrarian reason is emitted.
    Blocked candidates consume no SOCIAL_MAX_DAILY quota and set no
    cooldown/hold (they ``continue`` before the publish/state-mutation step).
    """
    thr = CONTRARIAN_Z if threshold is None else threshold
    if abs(volume_z) >= thr and abs(polarity_z) >= thr:
        return True, "contrarian-crowding-block"
    return False, None


class BandHysteresis:
    """State machine: emit alerts only on band *transitions*, not level
    crossings. Suppresses repeated alerts when the metric oscillates within
    the same band (plateau).

    ``evaluate(value)`` → (alert: bool, band: str). First call always alerts
    (transition from ``None``). Same-band re-evaluations return alert=False.
    """

    def __init__(self, bounds=None, current_band=None, state_file=None):
        self.bounds = bounds or BAND_BOUNDS
        # Accept both the persisted row shape {"band": ..., "as_of": ...}
        # and a legacy bare band string.
        if isinstance(current_band, dict):
            current_band = current_band.get("band")
        self.current_band = current_band
        self.state_file = state_file
        if current_band is None and state_file:
            self.current_band = self._load_band()

    def _load_band(self):
        try:
            with open(self.state_file) as f:
                d = json.load(f)
                # Tolerate both the current {"band": ..., "as_of": ...} row
                # shape and legacy bare-string band values.
                if isinstance(d, dict):
                    return d.get("band")
                return d
        except Exception:
            return None

    def _save_band(self, band, as_of):
        if not self.state_file:
            return
        try:
            os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
            with open(self.state_file, "w") as f:
                json.dump({"band": band, "as_of": as_of}, f)
        except Exception:
            pass

    def _classify(self, value):
        for lo, hi, name in self.bounds:
            if lo <= value < hi:
                return name
        return self.bounds[-1][2]  # clamp to last band

    def evaluate(self, value, as_of=None):
        """Returns (alert, band). Alert=True only on a band transition."""
        new_band = self._classify(value)
        alert = (new_band != self.current_band)
        if alert:
            self.current_band = new_band
            if as_of:
                self._save_band(new_band, as_of)
        return alert, new_band


def get_history(state, symbol):
    """Load rolling vol_ratio and polarity history for *symbol* from state.

    Returns (vol_ratios: list, polarities: list). Empty lists when no
    history has been accumulated yet (cold start).
    """
    hist = (state.get("history") or {}).get(symbol, {})
    return list(hist.get("vol_ratios", [])), list(hist.get("polarities", []))


def update_history(state, symbol, vol_ratio, polarity, window=None):
    """Append current reading to per-symbol history, capped to *window* size."""
    w = window if window is not None else HISTORY_WINDOW
    state.setdefault("history", {}).setdefault(symbol, {})
    h = state["history"][symbol]
    vr = h.setdefault("vol_ratios", [])
    pol = h.setdefault("polarities", [])
    if vol_ratio is not None:
        vr.append(vol_ratio)
        del vr[: max(0, len(vr) - w)]
    if polarity is not None:
        pol.append(polarity)
        del pol[: max(0, len(pol) - w)]

HEADERS = {"X-API-Key": KEY, "Content-Type": "application/json"}
_RETRIES = 3
_BACKOFF_BASE = 5.0


def _post_with_retry(url, body_bytes, headers, timeout=30):
    """POST with exponential-backoff retry for transient errors (timeouts, 5xx).
    Returns (True, response_bytes) on success, (False, error_message) on failure.
    """
    last_err = ""
    for attempt in range(_RETRIES):
        try:
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = r.read()
            return True, resp
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:200]
            last_err = f"HTTP {e.code} — {body}"
            if e.code not in (502, 503, 504) and e.code < 500:
                return False, last_err  # 4xx: don't retry
        except Exception as e:
            msg = str(e)
            last_err = msg
            if "timed out" not in msg.lower() and "timeout" not in msg.lower():
                return False, last_err
        if attempt < _RETRIES - 1:
            base = _BACKOFF_BASE * (2 ** attempt)
            jitter = base * 0.3 * (2 * random.random() - 1)
            wait = base + jitter
            log(f"  retry {attempt+1}/{_RETRIES} in {wait:.1f}s ({last_err})")
            time.sleep(wait)
    return False, f"gave up after {_RETRIES} attempts: {last_err}"


def log(msg):
    print(f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _warn_misconfig():
    """Warn if dash push is misconfigured — avoids silent failures in cron.
    Called from main() (not at import time) so importing the module never
    crashes even when DASHBOARD_URL is unset/localhost."""
    if "127.0.0.1" in DASH or "localhost" in DASH:
        if not INGEST_KEY:
            log(f"⚠ DASHBOARD_URL={DASH} (default) and INGEST_API_KEY unset — dashboard push will fail.")
            log(f"  Set env DASHBOARD_URL + INGEST_API_KEY or pass as args 3+4.")
        else:
            log(f"⚠ DASHBOARD_URL={DASH} looks like localhost — push may not reach the deployed dashboard.")


def _apply_cli_args():
    """Override module-level config from sys.argv — only when run as a script.
    sys.argv[1..4] map to signal-api URL, API key, dashboard URL, ingest key.
    This keeps the import path free of sys.argv dependencies."""
    global API, KEY, DASH, INGEST_KEY, HEADERS
    if len(sys.argv) > 1:
        API = sys.argv[1]
    if len(sys.argv) > 2:
        KEY = sys.argv[2]
        HEADERS = {"X-API-Key": KEY, "Content-Type": "application/json"}
    if len(sys.argv) > 3:
        DASH = sys.argv[3]
    if len(sys.argv) > 4:
        INGEST_KEY = sys.argv[4]


def api_get(path):
    req = urllib.request.Request(f"{API}{path}", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def api_post(path, payload):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(f"{API}{path}", data=body, headers=HEADERS, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def atr14(symbol, tf, limit=200):
    """ATR(14) on the strategy timeframe, from signal-api bar history."""
    try:
        d = api_get(f"/api/v1/bars/history?symbol={symbol}&timeframe={tf}&limit={limit}")
        bars = d.get("bars") or []
    except Exception as e:
        log(f"  {symbol}: bars fetch failed ({e})")
        return None
    if len(bars) < 16:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-14:]) / 14


def check_bar_quality(symbol, tf="M1", lookback=60, max_gap_pct=0.25):
    """Check bar frequency/density for a symbol's M1 feed.

    Fetches the last `lookback` bars from signal-api and measures how many
    bars are missing vs expected (every bar should arrive once per timeframe
    interval). Returns a dict with:
      - ok: bool (True if density ≥ 1-max_gap_pct)
      - density: float (actual/expected bars)
      - expected: int (bars that should exist in the time window)
      - actual: int (bars received)
      - gaps: int (count of gaps > 1×timeframe interval)
      - first_time, last_time: ISO strings

    Logs a warning when density drops below threshold.
    Used by the entry evaluation loop to suppress trades on degraded data.
    """
    try:
        d = api_get(f"/api/v1/bars/history?symbol={symbol}&timeframe={tf}&limit={lookback}")
        bars = d.get("bars") or []
    except Exception as e:
        log(f"  {symbol}: bar-quality check failed ({e})")
        return {"ok": False, "density": 0, "expected": 0, "actual": 0, "gaps": 0,
                "first_time": None, "last_time": None, "reason": str(e)[:80]}

    if len(bars) < 2:
        return {"ok": False, "density": 0, "expected": 0, "actual": len(bars), "gaps": 0,
                "first_time": None, "last_time": None, "reason": "too few bars"}

    # Compute timeframe duration in seconds
    tf_duration = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
                   "H1": 3600, "H4": 14400, "D1": 86400}.get(tf)
    if tf_duration is None:
        tf_duration = 60  # default to M1

    first = bars[0]["open_time"]
    last = bars[-1]["open_time"]
    try:
        t0 = datetime.fromisoformat(first.replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(last.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return {"ok": True, "density": 1, "expected": len(bars), "actual": len(bars),
                "gaps": 0, "first_time": first, "last_time": last, "reason": "unparseable times"}

    window_s = (t1 - t0).total_seconds()
    if window_s <= 0:
        return {"ok": True, "density": 1, "expected": len(bars), "actual": len(bars),
                "gaps": 0, "first_time": first, "last_time": last}

    expected = int(window_s / tf_duration) + 1
    actual = len(bars)
    density = actual / expected if expected > 0 else 1.0

    # Count gaps ≥ 2× the timeframe interval
    gaps = 0
    for i in range(1, len(bars)):
        try:
            pt = datetime.fromisoformat(bars[i-1]["open_time"].replace("Z", "+00:00"))
            ct = datetime.fromisoformat(bars[i]["open_time"].replace("Z", "+00:00"))
            diff = (ct - pt).total_seconds()
            if diff > tf_duration * 1.5:
                gaps += 1
        except (ValueError, AttributeError):
            continue

    ok = density >= (1.0 - max_gap_pct)

    if not ok:
        log(f"  {symbol}: BAR QUALITY DEGRADED — density={density:.0%} "
            f"({actual}/{expected} bars, {gaps} gaps over {window_s/60:.0f}m window)")

    return {"ok": ok, "density": round(density, 4), "expected": expected,
            "actual": actual, "gaps": gaps, "first_time": first, "last_time": last}


def calculate_risk_lots(symbol, sl_dist, equity=10000.0, risk_pct=1.0):
    """Calculate lot size based on 1.0% equity risk and expected SL distance,
    clamped to instrument min_lot, max_lot, and rounded to lot_step.

    Reads broker spec fields from the nested `spec` sub-object of the
    /api/v1/symbol-spec response (the server nests under "spec", not at the
    top level). Falls back to hardcoded guesses when the spec is missing."""
    try:
        resp = api_get(f"/api/v1/symbol-spec?symbol={symbol}")
    except Exception:
        resp = {}

    # The server returns {"success":true, "symbol":..., "spec":{...}}.
    # Read from the nested spec object, not the top-level response keys.
    spec = resp.get("spec") if isinstance(resp, dict) else None
    if not isinstance(spec, dict):
        spec = {}

    tick_size = spec.get("tick_size") or (0.01 if "BTC" in symbol or "XAU" in symbol else 0.0001)
    tick_value = spec.get("tick_value") or (1.0 if "BTC" in symbol or "XAU" in symbol else 10.0)
    min_lot = spec.get("min_lot") or 0.01
    max_lot = spec.get("max_lot") or 100.0
    lot_step = spec.get("lot_step") or 0.01

    if sl_dist <= 0 or tick_size <= 0:
        return min_lot

    # Loss per 1.0 lot for this SL distance
    loss_per_lot = (sl_dist / tick_size) * tick_value
    if loss_per_lot <= 0:
        return min_lot

    risk_usd = equity * (risk_pct / 100.0)
    raw_lots = risk_usd / loss_per_lot

    # Round to lot step
    steps = round(raw_lots / lot_step)
    lots = steps * lot_step
    lots = max(min_lot, min(max_lot, lots))

    # Decimal places from lot_step
    decimals = max(0, int(round(-math.log10(lot_step)))) if lot_step < 1 else 0
    return round(lots, decimals)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"trades": [], "last_trigger": {}}


def save_state(state):
    os.makedirs(ps.CACHE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE_FILE)


def open_positions():
    try:
        d = api_get("/api/v1/positions")
        return [p for p in (d.get("positions") or []) if p.get("status") == "OPEN"]
    except Exception as e:
        log(f"  positions fetch failed ({e})")
        return None  # unknown → treat as blocked


def fetch_account_equity():
    """Read the latest recorded account equity from signal-api's consumers
    endpoint (populated by the EA's POST /api/v1/positions/sync). Returns
    None if no equity is recorded — the caller then falls back to min_lot."""
    try:
        d = api_get("/api/v1/consumers")
        consumers = d.get("consumers") or []
        equities = [c.get("equity") for c in consumers
                    if isinstance(c.get("equity"), (int, float)) and c.get("equity") > 0]
        if equities:
            return max(equities)  # use the highest reported equity
    except Exception as e:
        log(f"  account equity fetch failed ({e})")
    return None


def publish(payload, tag):
    """Publish a signal; dry-run logs instead of posting.
    Catches both HTTPError (server returned an HTTP error status) and
    URLError (transport-level failure: connection refused, timeout, DNS)
    so a transport error never aborts the run."""
    if DRYRUN:
        log(f"  [DRY-RUN] would publish {tag}: {json.dumps(payload)[:220]}")
        return {"dryrun": True}
    try:
        res = api_post("/api/v1/signals", payload)
        dup = res.get("duplicate", False)
        log(f"  published {tag}: {res.get('message', 'ok')}{' (dup ignored)' if dup else ''}")
        return res
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        body = raw[:200]
        log(f"  publish failed {tag}: HTTP {e.code} {body}")
        res = {"error": f"HTTP {e.code}", "http_status": e.code, "error_body": body}
        # Risk-gate denials carry a machine-readable denial_code
        # ({"success":false,"denied":true,"denial_code":...}). Surface it so
        # the caller can tell TERMINAL evidence (UNKNOWN_POSITION: the MT4
        # position provably does not exist — retrying cannot change that)
        # apart from transient or refusable states. Parsed from the untruncated
        # body so a long denial_reason cannot push the code out of the slice.
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("denial_code"):
            res["denied"] = True
            res["denial_code"] = str(parsed["denial_code"])
            if parsed.get("denial_reason"):
                res["denial_reason"] = str(parsed["denial_reason"])
        return res
    except urllib.error.URLError as e:
        log(f"  publish failed {tag}: transport error {e}")
        return {"error": f"transport: {e.reason}"}


CONFIG_SNAPSHOT = {
    "SVC_ENTRY": SVC_ENTRY, "POLARITY_ENTRY": POLARITY_ENTRY, "MIN_MSGS": MIN_MSGS,
    "HOLD_HOURS": HOLD_HOURS, "COOLDOWN_HOURS": COOLDOWN_HOURS,
    "ATR_SL": ATR_SL, "ATR_TP": ATR_TP, "MAX_DAILY": MAX_DAILY, "DRYRUN": DRYRUN,
    "CONFIRM_ATR": CONFIRM_ATR, "COST_FLOOR_MULT": COST_FLOOR_MULT,
    "ECON_BLACKOUT": ECON_BLACKOUT,
    "CONTRARIAN_GATE": CONTRARIAN_GATE,
    "HYSTERESIS": HYSTERESIS, "CONTRARIAN_Z": CONTRARIAN_Z,
}


def trace(traces, now, mt4_sym, decision, reason, inputs, outcome_ref=None):
    """Append a decision trace — the full input vector + config for every
    evaluated decision (open/block/close/hold) so trades are attributable.

    Every trace row carries an ``as_of`` timestamp (design principle 6:
    point-in-time correctness).
    """
    i = len(traces) + 1
    traces.append({
        "id": f"mt4-social-{now.strftime('%Y%m%d%H%M%S')}-{mt4_sym}-{i}",
        "ts": now.isoformat(), "as_of": now.isoformat(),
        "system": "mt4-social", "symbol": mt4_sym,
        "decision": decision, "reason": reason,
        "inputs": inputs, "config": dict(CONFIG_SNAPSHOT),
        "outcome_ref": outcome_ref, "outcome": None,
    })


def push_traces(traces):
    if not traces:
        return
    key = INGEST_KEY if INGEST_KEY else ("" if ("127.0.0.1" in DASH or "localhost" in DASH) else None)
    if key is None:
        return
    body = json.dumps({"traces": traces}).encode("utf-8")
    ok, result = _post_with_retry(
        f"{DASH}/api/ingest/decision-trace", body,
        {"Content-Type": "application/json", "X-API-Key": key},
        timeout=30,
    )
    if ok:
        log(f"traces pushed: {json.loads(result.decode())}")
    else:
        log(f"traces push failed: {result}")


def fetch_dashboard_readings():
    """Readings from the collector's latest snapshot (single source of truth).

    The engine previously recomputed volume-change from its own stale cache
    copy, which disagreed with the collector's published spike/svc values.
    Gate decisions now use exactly what the dashboard shows (traceable).
    Falls back to local StockTwits computation if the API is unreachable.
    """
    try:
        req = urllib.request.Request(f"{DASH}/api/social/summary", headers={"X-API-Key": INGEST_KEY or ""})
        with urllib.request.urlopen(req, timeout=15) as r:
            payload = json.loads(r.read().decode("utf-8"))
        by_st = {t.get("symbol"): t for t in payload.get("tickers", [])}
        out = {}
        for m in ps.MT4_SOCIAL:
            t = by_st.get(m["st"])
            if not t or t.get("svc") is None:
                continue
            out[m["mt4"]] = {
                "st": m["st"], "msgs": int(t.get("msgs") or 0),
                "polarity": t.get("polarity"), "svc": t.get("svc"),
                "vol_ratio": t.get("volumeChange"),
                "spike": bool(t.get("spike")), "crowd": bool(t.get("crowd")),
                "asOf": payload.get("asOf"),
            }
        if out:
            log(f"readings from dashboard snapshot (asOf {payload.get('asOf')})")
            return out
    except urllib.error.HTTPError as e:
        log(f"dashboard snapshot fetch HTTP {e.code} — falling back to local computation")
    except Exception as e:
        log(f"dashboard snapshot fetch failed ({type(e).__name__}) — falling back to local computation")
    return None


def main():
    _apply_cli_args()
    _warn_misconfig()
    now = datetime.now(timezone.utc)
    state = load_state() if not DRYRUN else {"trades": [], "last_trigger": {}, "history": {}, "bands": {}}
    trades = state.get("trades", [])
    cache = ps.load_cache()
    today = now.date().isoformat()
    traces = []
    publish_failures = 0  # machine-detectable failure counter (VAL-PUBLISH-046/048)

    # ── Fresh sentiment for all MT4 instruments ──
    # Primary: the collector's published snapshot (one truth for gate decisions).
    # Fallback: local StockTwits fetch with the legacy cache-based vol estimate.
    readings = fetch_dashboard_readings()
    if not readings:
        readings = {}
        for m in ps.MT4_SOCIAL:
            res = ps.fetch_stocktwits(m["st"])
            time.sleep(ps.THROTTLE)
            if not res:
                continue
            stats, _recent, msg_ids = res
            total = stats["msgs"]
            polarity = stats["polarity"]
            base = ps.baseline_for(cache, m["st"], today)
            frac = min(1.0, max(0.1, (now.hour * 3600 + now.minute * 60 + now.second) / 86400))
            equiv = total / frac
            vol_ratio = round(equiv / base, 3) if base else (1 + (stats["volumeChange"] or 0) / 100.0 if stats["volumeChange"] is not None else None)
            svc = round(polarity * (vol_ratio - 1), 4) if polarity is not None and vol_ratio else None
            readings[m["mt4"]] = {
                "st": m["st"], "msgs": total, "polarity": polarity, "svc": svc,
                "vol_ratio": vol_ratio, "spike": bool(vol_ratio and vol_ratio >= 3.0),
                "crowd": bool(polarity is not None and polarity > 0.5 and vol_ratio and vol_ratio >= 5.0),
            }
    for mt4, r in readings.items():
        log(f"  {mt4:9s} {r['st']:9s} msgs={r['msgs']:3d} pol={r['polarity']} svc={r['svc']} vol={r['vol_ratio']} spike={r['spike']} crowd={r['crowd']}")

    # ── Bar feed quality quick-check (one symbol sample) ──
    bq_sample = check_bar_quality("XAUUSD", tf="M1", lookback=60, max_gap_pct=0.25)
    if not bq_sample["ok"]:
        log(f"⚠ M1 BAR FEED DEGRADED — XAUUSD density={bq_sample['density']:.0%} "
            f"({bq_sample['actual']}/{bq_sample['expected']} bars, {bq_sample['gaps']} gaps "
            f"over window {bq_sample['first_time']}→{bq_sample['last_time']})")

    # ── Exit management (time stop, then momentum decay / flip) ──
    for t in trades:
        if t.get("status") != "OPEN":
            continue
        age_h = (now - datetime.fromisoformat(t["triggered_at"])).total_seconds() / 3600
        reason = None
        if age_h >= HOLD_HOURS:
            reason = "time-stop"
            log(f"EXIT {t['symbol']}: time stop ({age_h:.0f}h ≥ {HOLD_HOURS:.0f}h)")
        else:
            r = readings.get(t["symbol"])
            if r and r["svc"] is not None:
                svc_now, svc_entry = r["svc"], t.get("svc_at_entry")
                flip = svc_entry and (svc_now * svc_entry < 0)
                decay = svc_entry and svc_entry != 0 and abs(svc_now) < 0.4 * abs(svc_entry)
                if flip or decay:
                    reason = "svc-flip" if flip else "svc-decay"
                    log(f"EXIT {t['symbol']}: momentum {reason} (svc {svc_entry} → {svc_now})")
        if reason:
            # CLOSE idempotency_key is derived from the open trade's signal_id
            # (NOT signal_time) — the server fingerprint hashes signal_time at
            # nanosecond resolution, so retries with a fresh signal_time would
            # mint duplicate CLOSE signals. Using signal_id makes retries dedup.
            close_idempotency = f"close-{t['signal_id']}"
            # Explicit expires_at sized to the consumer's 60s poll cadence:
            # >=120s (two cycles) so a single missed poll does not expire the
            # exit. The server default is 5m, but CLOSE signals are urgent.
            close_expires = (now + timedelta(seconds=180)).isoformat()
            close_res = publish({"strategy_id": STRATEGY_ID, "source": SOURCE, "action": "CLOSE",
                     "symbol": t["symbol"], "timeframe": t["timeframe"],
                     "signal_time": now.isoformat(),
                     "idempotency_key": close_idempotency,
                     "expires_at": close_expires,
                     "metadata": {"social_reason": reason, "social_signal_id": t["signal_id"]}},
                    f"CLOSE {t['symbol']} ({reason})")
            # Only mark CLOSED when the publish actually succeeded — a failed
            # CLOSE publish leaves the trade OPEN so the next run retries it.
            if DRYRUN:
                trace(traces, now, t["symbol"], "close", reason, {
                    "age_hours": round(age_h, 2),
                    "svc_at_entry": t.get("svc_at_entry"),
                    "svc_now": (readings.get(t["symbol"]) or {}).get("svc"),
                    "polarity_now": (readings.get(t["symbol"]) or {}).get("polarity"),
                    "entry": t.get("entry"), "sl": t.get("sl"), "tp": t.get("tp"),
                }, outcome_ref=t.get("signal_id"))
            elif close_res.get("denial_code") == "UNKNOWN_POSITION":
                # TERMINAL disposition. The server's risk gate denied the
                # CLOSE with UNKNOWN_POSITION — hard evidence the MT4
                # position provably does not exist (e.g. the OPEN was
                # cancelled pre-install). No amount of retrying changes that,
                # so mark the ledger trade CLOSED with a terminal reason
                # instead of leaving it OPEN to retry forever (the Friday
                # 2026-08-22 loop: time-stop → 409 → "remains OPEN" → repeat).
                t["status"] = "CLOSED"
                t["closed_at"] = now.isoformat()
                t["close_reason"] = "unknown-position-orphan"
                trace(traces, now, t["symbol"], "close-orphan",
                      f"{reason} + unknown-position", {
                          "age_hours": round(age_h, 2),
                          "svc_at_entry": t.get("svc_at_entry"),
                          "svc_now": (readings.get(t["symbol"]) or {}).get("svc"),
                          "polarity_now": (readings.get(t["symbol"]) or {}).get("polarity"),
                          "entry": t.get("entry"), "sl": t.get("sl"), "tp": t.get("tp"),
                          "denial_code": close_res.get("denial_code"),
                          "denial_reason": close_res.get("denial_reason"),
                      }, outcome_ref=t.get("signal_id"))
                log(f"  {t['symbol']}: CLOSE publish returned UNKNOWN_POSITION — "
                    f"MT4 position does not exist; marking trade CLOSED "
                    f"(unknown-position-orphan), no further retries")
            elif close_res.get("error"):
                # Failed CLOSE — use a failure decision so detectors don't
                # count this as a successful exit. Transient failures (5xx,
                # timeouts, 429) and other denial codes keep M1 semantics:
                # the trade stays OPEN and the next run retries.
                publish_failures += 1
                trace(traces, now, t["symbol"], "close-failed", reason, {
                    "age_hours": round(age_h, 2),
                    "svc_at_entry": t.get("svc_at_entry"),
                    "svc_now": (readings.get(t["symbol"]) or {}).get("svc"),
                    "polarity_now": (readings.get(t["symbol"]) or {}).get("polarity"),
                    "entry": t.get("entry"), "sl": t.get("sl"), "tp": t.get("tp"),
                    "error": close_res.get("error"),
                    "denial_code": close_res.get("denial_code"),
                }, outcome_ref=t.get("signal_id"))
                log(f"  CLOSE publish failed for {t['symbol']} — trade remains OPEN for retry")
            else:
                close_sid = (close_res.get("signal") or {}).get("id")
                t["status"] = "CLOSED"
                t["closed_at"] = now.isoformat()
                t["close_reason"] = reason
                trace(traces, now, t["symbol"], "close", reason, {
                    "age_hours": round(age_h, 2),
                    "svc_at_entry": t.get("svc_at_entry"),
                    "svc_now": (readings.get(t["symbol"]) or {}).get("svc"),
                    "polarity_now": (readings.get(t["symbol"]) or {}).get("polarity"),
                    "entry": t.get("entry"), "sl": t.get("sl"), "tp": t.get("tp"),
                    "close_signal_id": close_sid,
                }, outcome_ref=t.get("signal_id"))

    # ── Entry evaluation ──
    # Per-symbol one-trade guard (matches the executor EA: SignalTrader.mq4
    # HasManagedOpenTrade() filters by OrderSymbol()). Account-wide blocking
    # was over-restrictive — the other strategies kept the account busy and
    # social entries could never fire.
    open_pos = open_positions()
    if open_pos is None:
        log("open positions unknown — blocking entries this cycle")
        open_pos = [{"symbol": m["mt4"]} for m in ps.MT4_SOCIAL]
    open_symbols = {p.get("symbol") for p in open_pos if p.get("symbol")}
    if open_symbols:
        log(f"open positions on: {sorted(open_symbols)} (per-symbol one-trade guard)")

    day = now.date().isoformat()
    blackout = econ_blackout_event(now) if ECON_BLACKOUT else None
    if blackout:
        log(f"ECON BLACKOUT active (±{BLACKOUT_HOURS}h around {blackout}) — no sentiment entries")
    for mt4_sym, r in readings.items():
        vec = {k: r.get(k) for k in ("svc", "polarity", "vol_ratio", "msgs", "spike", "crowd")}
        # ── Load prior history for z-score computation (before current is added) ──
        vol_hist, pol_hist = get_history(state, mt4_sym)
        # Accumulate current reading into history for the next run's z-scores.
        update_history(state, mt4_sym, r.get("vol_ratio"), r.get("polarity"))

        # ── Band hysteresis (v3): suppress plateau alerts ──
        # State changes on band *transitions*, not level crossings. While the
        # SVC stays in the same band, no new alert/entry evaluation fires.
        # First evaluation (band_state is None) always proceeds.
        if HYSTERESIS and r["svc"] is not None:
            band_state = (state.get("bands") or {}).get(mt4_sym)
            bh = BandHysteresis(bounds=BAND_BOUNDS, current_band=band_state)
            alert, new_band = bh.evaluate(r["svc"], as_of=now.isoformat())
            if not alert and band_state is not None:
                trace(traces, now, mt4_sym, "hold", "hysteresis-plateau",
                      {**vec, "band": new_band})
                continue
            state.setdefault("bands", {})[mt4_sym] = {
                "band": new_band, "as_of": now.isoformat()}

        if not r["spike"] or r["svc"] is None or r["polarity"] is None:
            trace(traces, now, mt4_sym, "hold", "no-spike", vec)
            continue
        if r["crowd"]:
            log(f"  {mt4_sym}: opportunity but CROWD flag — blocking (fade risk)")
            trace(traces, now, mt4_sym, "blocked", "crowd-fade-risk", vec)
            continue
        direction = "LONG" if (r["svc"] >= SVC_ENTRY and r["polarity"] >= POLARITY_ENTRY) else \
                     "SHORT" if (r["svc"] <= -SVC_ENTRY and r["polarity"] <= -POLARITY_ENTRY) else None
        if not direction:
            trace(traces, now, mt4_sym, "hold", "svc-below-entry", vec)
            continue

        # ── Contrarian gate (v3): block crowded-spike fades ──
        # When both volume z AND polarity z are extreme (|z| ≥ CONTRARIAN_Z),
        # the spike is crowded → entering is a fade of mean-reversion → block.
        # REASON PRECEDENCE: this gate sits *before* price-confirmation in the
        # entry chain, so when both would fire only the contrarian reason is
        # emitted (exactly ONE trace reason).  Blocked candidates consume no
        # SOCIAL_MAX_DAILY quota and set no cooldown/hold (they ``continue``
        # before the publish / state-mutation step).
        if CONTRARIAN_GATE:
            vol_z = compute_zscore(r["vol_ratio"], vol_hist)
            pol_z = compute_zscore(r["polarity"], pol_hist)
            blocked, creason = contrarian_gate(vol_z, pol_z)
            if blocked:
                log(f"  {mt4_sym}: CONTRARIAN BLOCK — vol_z={vol_z:.2f} "
                    f"pol_z={pol_z:.2f} both ≥ |{CONTRARIAN_Z}| (crowding)")
                trace(traces, now, mt4_sym, "blocked", creason, {
                    **vec, "direction": direction,
                    "vol_z": round(vol_z, 4), "pol_z": round(pol_z, 4),
                })
                continue

        if r["msgs"] < MIN_MSGS:
            log(f"  {mt4_sym}: signal but msgs {r['msgs']} < {MIN_MSGS}")
            trace(traces, now, mt4_sym, "blocked", "msgs-below-min", {**vec, "direction": direction})
            continue
        if blackout:
            log(f"  {mt4_sym}: skipped — econ blackout ({blackout} ±{BLACKOUT_HOURS}h)")
            trace(traces, now, mt4_sym, "blocked", "econ-blackout", {**vec, "direction": direction, "event": blackout})
            continue
        if mt4_sym in open_symbols:
            log(f"  {mt4_sym}: skipped — open position on this symbol")
            trace(traces, now, mt4_sym, "blocked", "open-position-same-symbol", {**vec, "direction": direction})
            continue
        last = state.get("last_trigger", {}).get(mt4_sym)
        if last:
            age_h = (now - datetime.fromisoformat(last)).total_seconds() / 3600
            if age_h < COOLDOWN_HOURS:
                log(f"  {mt4_sym}: skipped — cooldown ({age_h:.0f}h < {COOLDOWN_HOURS:.0f}h)")
                trace(traces, now, mt4_sym, "blocked", "cooldown", {**vec, "direction": direction, "age_hours": round(age_h, 1)})
                continue
        daily = [t for t in trades if t["symbol"] == mt4_sym and t.get("triggered_at", "").startswith(day)]
        if len(daily) >= MAX_DAILY:
            log(f"  {mt4_sym}: skipped — daily cap ({MAX_DAILY}) reached")
            trace(traces, now, mt4_sym, "blocked", "daily-cap", {**vec, "direction": direction, "daily_count": len(daily)})
            continue

        # Entry price + confirmation window + ATR-based SL/TP
        tf = STRAT_TF.get(mt4_sym, "M1")
        conf_n = CONFIRM_BARS.get(tf, 45)
        bars = None
        try:
            bars = api_get(f"/api/v1/bars/history?symbol={mt4_sym}&timeframe={tf}&limit={conf_n + 2}").get("bars") or []
        except Exception:
            pass
        if not bars:
            log(f"  {mt4_sym}: skipped — no current bar")
            trace(traces, now, mt4_sym, "blocked", "no-current-bar", {**vec, "direction": direction})
            continue

        # Bar quality gate: suppress trades when M1 feed is degraded.
        # M1 bars arriving at <75% density mean the EA is dropping bars,
        # which corrupts ATR and price-confirmation windows.
        if tf == "M1":
            bq = check_bar_quality(mt4_sym, tf="M1", lookback=60, max_gap_pct=0.25)
            if not bq["ok"]:
                log(f"  {mt4_sym}: skipped — bar feed degraded (density {bq['density']:.0%}, {bq['gaps']} gaps)")
                trace(traces, now, mt4_sym, "blocked", "bar-feed-degraded", {
                    **vec, "direction": direction,
                    "bar_density": bq["density"], "bar_gaps": bq["gaps"],
                    "bar_expected": bq["expected"], "bar_actual": bq["actual"],
                })
                continue

        entry = bars[-1]["close"]
        atr = atr14(mt4_sym, tf)
        if not atr or atr <= 0:
            log(f"  {mt4_sym}: skipped — no ATR")
            trace(traces, now, mt4_sym, "blocked", "no-atr", {**vec, "direction": direction, "entry": entry})
            continue

        # Cost floor: SL distance must clear the live spread by COST_FLOOR_MULT×
        # (spread comes in POINTS on each bar; RT cost ≈ spread × point_size).
        # A stop only a couple of spreads away is structurally net-negative.
        spreads = [b.get("spread") for b in bars if isinstance(b.get("spread"), (int, float)) and b.get("spread") > 0]
        pt = bars[-1].get("point_size") or 0
        if spreads and pt > 0:
            spread_cost = sorted(spreads)[len(spreads) // 2] * pt  # median spread × point
            sl_dist = ATR_SL * atr
            if sl_dist < COST_FLOOR_MULT * spread_cost:
                log(f"  {mt4_sym}: skipped — SL dist {sl_dist:.5f} < {COST_FLOOR_MULT:g}×spread ({spread_cost:.5f})")
                trace(traces, now, mt4_sym, "blocked", "cost-floor", {
                    **vec, "direction": direction, "entry": entry, "atr": atr,
                    "sl_dist": round(sl_dist, 6), "spread_cost": round(spread_cost, 6)})
                continue

        # Price confirmation: last ~30-60 min must move WITH the sentiment
        # ≥ CONFIRM_ATR × ATR. Unconfirmed spikes are fade candidates, not
        # entries (unconditional polarity has no next-day edge).
        if len(bars) > conf_n:
            ref = bars[-(conf_n + 1)]["close"]
            move = entry - ref
            need = CONFIRM_ATR * atr
            ok_move = (move >= need) if direction == "LONG" else (-move >= need)
            if not ok_move:
                log(f"  {mt4_sym}: skipped — no price confirmation "
                    f"(move {move:+.5f} vs need {need:+.5f} over {conf_n} bars)")
                trace(traces, now, mt4_sym, "blocked", "no-price-confirmation", {
                    **vec, "direction": direction, "entry": entry, "atr": atr,
                    "move": round(move, 6), "need": round(need, 6), "bars": conf_n})
                continue

        sl = entry - ATR_SL * atr if direction == "LONG" else entry + ATR_SL * atr
        tp = entry + ATR_TP * atr if direction == "LONG" else entry - ATR_TP * atr
        # sanity: SL must be a real distance (avoid tick-level SLs)
        sl_dist = abs(sl - entry)
        if sl_dist < 1e-9:
            log(f"  {mt4_sym}: skipped — SL degenerate")
            trace(traces, now, mt4_sym, "blocked", "sl-degenerate", {**vec, "direction": direction, "entry": entry, "atr": atr})
            continue

        # Real account equity from signal-api's consumers endpoint (populated
        # by the EA's position sync). Falls back to min_lot when unavailable.
        account_equity = fetch_account_equity()
        if account_equity and account_equity > 0:
            suggested_lots = calculate_risk_lots(mt4_sym, sl_dist, equity=account_equity, risk_pct=1.0)
        else:
            # No equity recorded — use min_lot rather than fabricating a size
            # against a default literal.
            suggested_lots = calculate_risk_lots(mt4_sym, sl_dist, equity=0, risk_pct=1.0)
        max_spread_pips = 60.0 if "BTC" in mt4_sym else (6.0 if "XAU" in mt4_sym else (8.0 if "WTI" in mt4_sym else 3.0))
        slippage = 50 if "BTC" in mt4_sym else 10
        expires = (now + timedelta(hours=HOLD_HOURS)).isoformat()
        payload = {
            "strategy_id": STRATEGY_ID,
            "source": SOURCE,
            "action": "OPEN",
            "symbol": mt4_sym,
            "timeframe": tf,
            "direction": direction,
            "signal_time": now.isoformat(),
            "entry_price": round(entry, 4),
            "stop_loss": round(sl, 4),
            "take_profit": round(tp, 4),
            "suggested_lots": suggested_lots,
            "expires_at": expires,
            "idempotency_key": f"social-{mt4_sym}-{now.strftime('%Y%m%d%H%M')}",
            "metadata": {
                "social_engine": "svc-v1",
                "social_svc": str(round(r["svc"], 4)),
                "social_polarity": str(round(r["polarity"], 4)),
                "social_volume_ratio": str(round(r["vol_ratio"], 3)),
                "social_msgs": str(r["msgs"]),
                "social_atr": str(round(atr, 4)),
                "lots": str(suggested_lots),
                "suggested_lots": str(suggested_lots),
                "max_spread_pips": str(max_spread_pips),
                "slippage": str(slippage),
                "risk_percent": "1.0",
            },
        }
        res = publish(payload, f"OPEN {mt4_sym} {direction} @ {entry:.4f} sl {sl:.4f} tp {tp:.4f} lots {suggested_lots} max_spread {max_spread_pips}p")
        if DRYRUN:
            trace(traces, now, mt4_sym, "open", "dryrun", {**vec, "direction": direction, "entry": entry, "sl": sl, "tp": tp, "lots": suggested_lots, "atr": atr, "timeframe": tf})
            continue  # never mutate state in dry-run
        if res.get("error"):
            # Distinguish a risk-engine refusal (non-2xx, e.g. 409
            # max_positions_per_symbol) from a 400 validation failure in the
            # trace, so a detector can tell a correct risk refusal from a bug.
            publish_failures += 1
            status = res.get("http_status")
            err_detail = res.get("error_body") or res.get("error")
            if status == 400:
                trace(traces, now, mt4_sym, "open", "publish-error",
                      {**vec, "direction": direction, "entry": entry, "sl": sl, "tp": tp,
                       "error": err_detail})
            else:
                trace(traces, now, mt4_sym, "open", "risk-refused",
                      {**vec, "direction": direction, "entry": entry, "sl": sl, "tp": tp,
                       "error": err_detail, "http_status": status})
            continue
        # A duplicate OPEN (200 duplicate:true) does not append a second
        # ledger row — the signal was already recorded on the first publish.
        if res.get("duplicate"):
            dup_sid = (res.get("signal") or {}).get("id")
            trace(traces, now, mt4_sym, "open", "duplicate",
                  {**vec, "direction": direction, "entry": entry, "sl": sl, "tp": tp},
                  outcome_ref=dup_sid)
            continue
        sid = (res.get("signal") or {}).get("id")
        if not sid:
            # No signal id in the response — do not fabricate "unknown".
            # The ledger invariant: every signal_id must exist in signal-api.
            trace(traces, now, mt4_sym, "open", "publish-error",
                  {**vec, "direction": direction, "entry": entry, "sl": sl, "tp": tp,
                   "error": "no signal id in publish response"})
            continue
        trades.append({
            "signal_id": sid, "symbol": mt4_sym, "direction": direction,
            "timeframe": tf, "entry": entry, "sl": sl, "tp": tp,
            "lots": suggested_lots,
            "svc_at_entry": r["svc"], "polarity_at_entry": r["polarity"],
            "vol_ratio_at_entry": r["vol_ratio"], "msgs_at_entry": r["msgs"],
            "atr_at_entry": round(atr, 4),
            "config_at_entry": dict(CONFIG_SNAPSHOT),
            "as_of": now.isoformat(),
            "triggered_at": now.isoformat(), "expires_at": expires,
            "status": "OPEN",
        })
        trace(traces, now, mt4_sym, "open", "svc-signal", {**vec, "direction": direction, "entry": entry, "sl": sl, "tp": tp, "atr": atr, "timeframe": tf}, outcome_ref=sid)
        state["last_trigger"][mt4_sym] = now.isoformat()

    if not DRYRUN:
        save_state(state)  # dry-run loads fresh state — saving would wipe live trades

    # ── Push traces (full decision vector for every evaluation) ──
    push_traces(traces)

    # ── Push trade state to the dashboard (with retry) ──
    INGEST_KEY_FINAL = INGEST_KEY if INGEST_KEY else ("" if ("127.0.0.1" in DASH or "localhost" in DASH) else None)
    if INGEST_KEY_FINAL is not None:
        body = json.dumps({"asOf": now.isoformat(), "as_of": now.isoformat(),
                           "trades": trades,
                           "dryrun": DRYRUN, "readings": readings,
                           "publish_failures": publish_failures}).encode("utf-8")
        ok, result = _post_with_retry(
            f"{DASH}/api/ingest/social-trades", body,
            {"Content-Type": "application/json", "X-API-Key": INGEST_KEY_FINAL},
            timeout=30,
        )
        if ok:
            log(f"dashboard state pushed: {json.loads(result.decode())}")
        else:
            log(f"dashboard push failed: {result}")

    open_ct = sum(1 for t in trades if t.get("status") == "OPEN")
    log(f"done — {open_ct} open social trade(s), dryrun={DRYRUN}")


if __name__ == "__main__":
    main()
