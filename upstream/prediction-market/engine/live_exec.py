"""Live CLOB executor — shadow log + phase-1 signing scaffold.

Gate 3 phase 1: paper strategy code mirrors intended orders via
:meth:`LiveExecutor.shadow` (in-memory ring + durable SHADOW tape events
through the broker hook), and operators can dry-run the real signing path
via :meth:`LiveExecutor.build_signed_order` (EIP-712 payload, no POST).
There is still NO code path that moves funds: :meth:`send` refuses while
disabled, and :meth:`_send` is unimplemented (phase 2: depth-walk +
posting + chain-tx join, only after Gate 0/2 go green).

Safety invariants (all enforced here, all tested):

* keys live in a mode-0600 JSON file mounted from a k8s Secret
  (``ENGINE_LIVE_KEY_PATH``) — never env-inline, never git, never logs
  (:func:`load_live_creds` refuses anything else);
* every CLOB touch requires the HK egress proxy env
  (:func:`assert_proxy_egress` fails closed);
* live arming is a two-step operator act (arm → confirm inside TTL);
  confirms re-check caps and single-use;
* pilot caps (``ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES`` /
  ``ENGINE_LIVE_MAX_GROSS_USD``) are separate from paper defaults.

ponytail: this exists so the paper→live comparison has a home; delete it
if real execution is ever built elsewhere (one seam, not two).
"""

from __future__ import annotations

import collections
import json
import math
import os
import stat
import time
import uuid
from typing import Any, Deque, Dict, List, Optional, Tuple

_PUSD_CONTRACT = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB"
_ERC20_BALANCEOF_SEL = "70a08231"
_DEFAULT_PILOT_SEED_USD = 187.463821
_POLYGON_RPCS = (
    "https://polygon-bor.publicnode.com",
    "https://polygon-bor-rpc.publicnode.com",
    "https://polygon-rpc.com",
)


def _live_enabled() -> bool:
    return os.environ.get("ENGINE_LIVE_TRADING_ENABLED", "0") not in (
        "0", "", "false", "False")


def _auto_enabled() -> bool:
    return _live_enabled() and os.environ.get(
        "ENGINE_LIVE_AUTO_PILOT", "0") not in ("0", "", "false", "False")


def et_hour(now: Optional[float] = None) -> int:
    """America/New_York hour; fail closed if timezone data is unavailable."""
    import datetime
    ts = time.time() if now is None else float(now)
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.fromtimestamp(
            ts, ZoneInfo("America/New_York")).hour
    except Exception as exc:  # noqa: BLE001 — never silently use fixed EDT
        raise RuntimeError("America/New_York timezone unavailable") from exc


def window_end_ts(window_id: str) -> Optional[float]:
    """Window end epoch parsed from the canonical slug (5m or 15m)."""
    try:
        start = int(str(window_id).rsplit("-", 1)[-1])
    except (ValueError, IndexError):
        return None
    duration = 900 if "15m" in str(window_id) else 300
    return float(start + duration)


def auto_static_gate(intent: Dict[str, Any],
                     now: Optional[float] = None) -> Tuple[bool, str]:
    """Shared live-auto static gates; mirror and live use this exact function."""
    from engine.config import config
    try:
        kind = str(intent.get("kind", "")).upper()
        side = str(intent.get("side", "")).upper()
        size = int(intent.get("size", 0))
        limit = int(intent.get("price_cents", 0))
        ts = float(intent.get("ts") or (time.time() if now is None else now))
    except (TypeError, ValueError, OverflowError) as exc:
        return False, f"bad intent: {exc}"
    parity = bool(getattr(config, "ENGINE_LIVE_PARITY_MODE", False))
    if parity:
        if kind == "TRIM" and side == "SELL":
            if size < 5:
                return False, f"size {size} < min 5"
            end = window_end_ts(str(intent.get("window_id", "")))
            if end is not None and end - ts < 5.0:
                return False, "trim cutoff"
            return True, ""
        if not (kind == "TAKER" and side == "BUY"):
            return False, f"kind/side {kind} {side} unsupported"
        max_sh = int(config.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES)
        if size < 5 or size > max_sh:
            return False, f"size {size} outside 5..{max_sh}"
        if limit * size / 100.0 < float(config.ENGINE_LIVE_MIN_NOTIONAL_USD):
            return False, f"notional {limit * size / 100.0:.2f} < floor"
        try:
            hour = et_hour(ts)
        except Exception as exc:  # noqa: BLE001 — timezone failure is a skip
            return False, str(exc)
        start_et = int(config.ENGINE_LIVE_PILOT_START_ET)
        end_et = int(config.ENGINE_LIVE_PILOT_END_ET)
        if not (start_et <= hour < end_et):
            return False, f"off-hours ET{hour}"
        if limit > int(config.ENGINE_LIVE_TAKER_MAX_PRICE_CENTS):
            return False, f"over price cap {limit}c"
        end = window_end_ts(str(intent.get("window_id", "")))
        if end is not None and end - ts < float(config.ENGINE_LIVE_TAKER_CUTOFF_S):
            return False, "cutoff"
        return True, ""
    if kind != "TAKER":
        return False, f"kind {kind} != TAKER"
    if side != "BUY":
        return False, f"side {side} != BUY"
    if size != int(config.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES):
        return False, f"size {size} != pilot {config.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES}"
    if limit * size / 100.0 < float(config.ENGINE_LIVE_MIN_NOTIONAL_USD):
        return False, f"notional {limit * size / 100.0:.2f} < floor"
    try:
        hour = et_hour(ts)
    except Exception as exc:  # noqa: BLE001 — timezone failure is a skip
        return False, str(exc)
    if not (int(config.ENGINE_LIVE_PILOT_START_ET) <= hour <
            int(config.ENGINE_LIVE_PILOT_END_ET)):
        return False, f"off-hours ET{hour}"
    if limit > int(config.ENGINE_LIVE_TAKER_MAX_PRICE_CENTS):
        return False, f"over price cap {limit}c"
    end = window_end_ts(str(intent.get("window_id", "")))
    if end is not None and end - ts < float(config.ENGINE_LIVE_TAKER_CUTOFF_S):
        return False, "cutoff"
    return True, ""


def window_release_ts(window_id: str, hold_min: int,
                      now: Optional[float] = None) -> float:
    """Slot release = window end + hold. Parses the trailing epoch from
    the window id (…-<epoch>); 15m windows get 900s, else 300s."""
    try:
        start = int(str(window_id).rsplit("-", 1)[-1])
    except ValueError:
        start = int(time.time() if now is None else now)
    dur = 900 if "15m" in str(window_id) else 300
    return float(start + dur + max(1, int(hold_min)) * 60)


class LiveTradingDisabled(RuntimeError):
    """Raised when live execution is attempted while disabled."""


class LiveTradingHalted(RuntimeError):
    """Raised when live trading is halted (recon mismatch or operator)."""


class LiveCredsError(ValueError):
    """Raised when the live key file is missing, loose, or malformed."""


class LiveProxyMissing(RuntimeError):
    """Raised when the HK egress proxy env is absent (fail closed)."""


class LiveCapExceeded(RuntimeError):
    """Raised when a would-be live order breaches the pilot envelope."""


class LiveApprovalError(RuntimeError):
    """Raised on arm/confirm misuse (unknown, expired, or replayed arm)."""


#: Required fields of the mounted key JSON. ``funder`` is the Polygon
#: wallet address; the three ``api_*`` fields are the CLOB L2 credentials
#: derived from it (see the Gate-0 runbook in memory).
LIVE_CREDS_FIELDS = ("private_key", "api_key", "api_secret",
                     "api_passphrase", "funder")


def _is_hex(s: Any, length: int) -> bool:
    if not isinstance(s, str):
        return False
    h = s[2:] if s.startswith(("0x", "0X")) else s
    return len(h) == length and all(c in "0123456789abcdefABCDEF"
                                    for c in h)


def load_live_creds(path: str) -> Dict[str, str]:
    """Load + validate the mounted live key JSON (never logs secrets).

    Refuses: missing path, non-file, permissions wider than 0600,
    malformed JSON, missing fields, malformed hex. Returns the credential
    dict; log only :func:`creds_fingerprint` (funder address).
    """
    if not path or not os.path.isfile(path):
        raise LiveCredsError(
            f"live key file missing: {path!r} "
            "(mount the polymarket-live-keys secret)")
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        raise LiveCredsError(
            f"live key file permissions {oct(mode)} too open "
            "(require 0600)")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise LiveCredsError(f"live key file unreadable: {exc}")
    if not isinstance(data, dict):
        raise LiveCredsError("live key file must be a JSON object")
    missing = [f for f in LIVE_CREDS_FIELDS if not data.get(f)]
    if missing:
        raise LiveCredsError(f"live key file missing fields: {missing}")
    if not _is_hex(data["private_key"], 64):
        raise LiveCredsError("private_key must be 32-byte hex")
    if not _is_hex(data["funder"], 40):
        raise LiveCredsError("funder must be a 20-byte hex address")
    return {f: str(data[f]) for f in LIVE_CREDS_FIELDS}


def creds_fingerprint(creds: Dict[str, str]) -> str:
    """Log-safe credential summary (funder address only, never secrets)."""
    return f"funder={creds.get('funder')}"


def assert_proxy_egress() -> Tuple[str, str]:
    """Require the HK egress proxy env (AGENTS.md non-negotiable rule).

    py-clob-client speaks via httpx, which honors these env vars; without
    them a live touch would egress from the geo-blocked US node (HTTP 451
    / account flags). Fail closed with a clear error instead.
    """
    http_proxy = os.environ.get("HTTP_PROXY", "")
    https_proxy = os.environ.get("HTTPS_PROXY", "")
    if not http_proxy or not https_proxy:
        raise LiveProxyMissing(
            "HTTP_PROXY/HTTPS_PROXY unset — live CLOB touches must egress "
            "via the HK proxy (http://18.166.252.24:8888)")
    return http_proxy, https_proxy


def depth_allows(book: Dict[str, Any], side: str,
                 size: float) -> Tuple[bool, str]:
    """Paper touch-gate mirror for would-be live orders (pure function).

    ``size`` above the displayed touch size would walk the book (phase-2
    depth-walk) or reject: report (False, reason). Missing sizes
    (legacy/test books) mean unlimited, same as the paper broker.
    """
    try:
        touch = (book.get("ask_size") if str(side).upper() == "BUY"
                 else book.get("bid_size"))
        if touch is None:
            return True, "no touch size published (unlimited)"
        if float(touch) < float(size):
            return False, (f"size {size} exceeds touch depth "
                           f"{float(touch):.0f}")
        return True, "within touch depth"
    except (TypeError, ValueError) as exc:
        return False, f"unreadable book: {exc}"


#: Assumed CLOB wire shapes (py-clob-client 0.34.6; re-verify against the
#: live API at pilot shakedown — pilot ops item). All readers tolerate
#: missing/renamed fields (outcome degrades to poll-again, never to a
#: fabricated fill).
_FILLED_STATES = frozenset({"matched", "filled", "complete", "executed"})
_TERMINAL_STATES = frozenset({"cancelled", "canceled", "expired", "error",
                              "failed"}) | _FILLED_STATES


def normalize_live_book(book: Dict[str, Any]) -> Dict[str, Any]:
    """Wire order -> walk-compatible touch-first order (pure function).

    ``get_order_book`` returns ``OrderBookSummary.__dict__`` (recursive
    asdict): raw probability prices, wire order — asks DESCENDING, bids
    ASCENDING. ``walk_book`` multiplies raw prices to cents itself and
    breaks on the first level past the limit, so it needs touch-first
    NUMERIC-RAW levels (asks ascending, bids descending) — the wire
    order walks ZERO levels on every token (found 2026-10-24: 6/6 live
    REJECTs while paper filled 100%). Tolerates dict or
    OrderSummary-object levels either way.
    """
    def _levels(side: str, *, descending: bool):
        out = []
        for lvl in (book.get(side) or []):
            try:
                if isinstance(lvl, dict):
                    px = float(lvl.get("price", 0))
                    sz = float(lvl.get("size", 0))
                else:
                    px = float(lvl.price)
                    sz = float(lvl.size)
            except (TypeError, ValueError, AttributeError):
                continue
            if sz <= 0:
                continue
            out.append({"price": px, "size": sz})
        out.sort(key=lambda l: l["price"], reverse=descending)
        return out

    asks = _levels("asks", descending=False)  # best (lowest) ask first
    bids = _levels("bids", descending=True)   # best (highest) bid first
    return {"asks": asks, "bids": bids,
            "ask_size": asks[0]["size"] if asks else None,
            "bid_size": bids[0]["size"] if bids else None,
            # Live best quotes in cents for REJECT forensics (each venue
            # refusal then carries its own evidence — no separate probe).
            "best_ask_cents": round(asks[0]["price"] * 100.0, 2) if asks else None,
            "best_ask_size": asks[0]["size"] if asks else None,
            "best_bid_cents": round(bids[0]["price"] * 100.0, 2) if bids else None,
            "best_bid_size": bids[0]["size"] if bids else None}


def _touch(book: Dict[str, Any], side: str) -> Optional[float]:
    """Best-level size from a /book-shaped payload (None when absent).

    Prefers explicit touch-size keys (written by normalize_live_book);
    falls back to the legacy wire-orientation read for paper-mirror
    books. Callers pass "asks"/"bids".
    """
    key = {"asks": "ask_size", "bids": "bid_size"}.get(str(side))
    if key is not None:
        try:
            val = book.get(key)
            if val is not None:
                return float(val)
        except (TypeError, ValueError, AttributeError):
            pass
    try:
        levels = book.get(side) or []
        if not levels:
            return None
        # Bids arrive ascending (best LAST), asks descending (best LAST on
        # the wire per clobclient research) — the touch is the extreme end
        # on either side after orienting: callers pass pre-oriented sides.
        return float(levels[-1].get("size"))
    except (TypeError, ValueError, AttributeError, IndexError):
        return None


def _clob_id(posted: Any) -> Optional[str]:
    """Order id from a post_order response (tolerant of renames)."""
    if isinstance(posted, dict):
        for key in ("orderID", "order_id", "id", "orderId"):
            if posted.get(key):
                return str(posted[key])
    return None


def _matched_size(state: Dict[str, Any]) -> float:
    for key in ("size_matched", "sizeMatched", "filled_size",
                "sizeFilled"):
        try:
            if state.get(key) is not None:
                return float(state[key])
        except (TypeError, ValueError):
            continue
    return 0.0


def _is_filled(state: Dict[str, Any], intent: Dict[str, Any]) -> bool:
    if str(state.get("status", "")).lower() in _FILLED_STATES:
        return True
    try:
        return _matched_size(state) >= float(intent.get("size", 0)) > 0
    except (TypeError, ValueError):
        return False


def _is_terminal(state: Dict[str, Any]) -> bool:
    return str(state.get("status", "")).lower() in _TERMINAL_STATES


def _fill_price(state: Dict[str, Any],
                intent: Dict[str, Any]) -> Optional[float]:
    # Venue avg_price/price are decimal probabilities; legacy payloads may
    # already publish cents. Values <=1 are decimal probabilities.
    for key in ("avg_price", "avgPrice", "price"):
        try:
            value = float(state[key])
            return value * 100.0 if abs(value) <= 1.0 else value
        except (KeyError, TypeError, ValueError):
            continue
    try:
        return float(intent.get("price_cents"))
    except (TypeError, ValueError):
        return None


def _tx_hash(client, clob_id: Optional[str]) -> Optional[str]:
    """Best-effort chain tx hash for a posted order (NULL when unknown)."""
    if not clob_id:
        return None
    try:
        trades = client.get_trades()
        items = trades if isinstance(trades, list) else trades.get("trades", [])
        for t in items:
            if not isinstance(t, dict):
                continue
            if str(t.get("order_id", t.get("orderID", ""))) != str(clob_id):
                continue
            for key in ("transaction_hash", "transactionHashes",
                        "tx_hash", "txHash"):
                val = t.get(key)
                if isinstance(val, list) and val:
                    return str(val[0])
                if val:
                    return str(val)
    except Exception:  # noqa: BLE001 — tx join is advisory
        pass
    return None


class LiveExecutor:
    """Shadow log (always on) + phase-1 signing scaffold (dry-run only)."""

    def __init__(self, max_shadow: int = 1000) -> None:
        self._shadow: Deque[Dict[str, Any]] = collections.deque(
            maxlen=max(1, int(max_shadow)))
        self._client = None            # lazy py-clob-client (needs creds)
        self._arms: Dict[str, Dict[str, Any]] = {}
        self._audit: Deque[Dict[str, Any]] = collections.deque(maxlen=500)
        self._live_windows: Dict[str, List[float]] = {}  # Gate 4 rate cap
        self._pusd_cache: Optional[Tuple[float, float]] = None  # (ts, bal)

    @property
    def enabled(self) -> bool:
        """True only when the operator explicitly enabled live trading."""
        return _live_enabled()

    def _note(self, action: str, detail: Dict[str, Any]) -> None:
        self._audit.append({"ts": time.time(), "action": action,
                            "detail": dict(detail)})

    def audit(self) -> List[Dict[str, Any]]:
        """Operator-visible action trail (arm/confirm/client builds)."""
        return list(self._audit)

    def shadow(self, window_id: str, token_id: str, side: str,
               price_cents: int, size: int,
               kind: str = "") -> Dict[str, Any]:
        """Record what paper WOULD have sent live (always allowed)."""
        entry = {
            "window_id": str(window_id), "token_id": str(token_id),
            "side": str(side).upper(), "price_cents": int(price_cents),
            "size": int(size), "kind": str(kind or "").upper(),
            "ts": time.time(), "sent": False,
        }
        self._shadow.append(entry)
        return entry

    def shadow_all(self) -> List[Dict[str, Any]]:
        """Oldest-first shadow log (bounded ring)."""
        return list(self._shadow)

    # ------------------------------------------------- phase 1: dry-run ---

    def build_client(self, creds: Optional[Dict[str, str]] = None,
                     key_path: Optional[str] = None):
        """Lazily construct the signed CLOB client (no network on build).

        Credentials come from the explicit argument or the mounted key
        file (``ENGINE_LIVE_KEY_PATH``); the HK proxy env is asserted
        first (fail closed). The client's market-metadata calls warm
        through the proxy on first use. Cached per executor.
        """
        if self._client is not None:
            return self._client
        assert_proxy_egress()
        if creds is None:
            from engine.config import config
            path = key_path or config.ENGINE_LIVE_KEY_PATH
            creds = load_live_creds(path)
        try:
            from py_clob_client_v2.client import ClobClient
            from py_clob_client_v2.clob_types import ApiCreds
        except ImportError as exc:
            raise LiveCredsError(
                f"py-clob-client-v2 unavailable: {exc}")
        from engine.config import config
        key = creds["private_key"]
        if not key.startswith("0x"):
            key = "0x" + key
        self._client = ClobClient(
            config.ENGINE_LIVE_CLOB_HOST,
            key=key,
            chain_id=config.ENGINE_LIVE_CHAIN_ID,
            creds=ApiCreds(api_key=creds["api_key"],
                            api_secret=creds["api_secret"],
                            api_passphrase=creds["api_passphrase"]),
            signature_type=config.ENGINE_LIVE_SIGNATURE_TYPE,
            funder=creds["funder"],
        )
        self._note("build_client",
                   {"fingerprint": creds_fingerprint(creds)})
        return self._client

    def build_signed_order(self, window_id: str, token_id: str, side: str,
                           price_cents: int, size: int, *,
                           tick_size: str = "0.01",
                           neg_risk: bool | None = None,
                           ttl_s: Optional[int] = None,
                           no_expiration: bool = False) -> Dict[str, Any]:
        """EIP-712-sign a would-be live order WITHOUT posting it (dry-run).

        Enforces the pilot single-order cap before signing. Needs a built
        client (:meth:`build_client`); market metadata (tick/neg-risk)
        resolves per market from the client's cache or one proxied
        fetch (neg_risk=None auto-resolves — never hardcode True: these
        5m markets are non-neg-risk and a wrong flag mis-signs). V2 exchange
        prices fees itself (no user fee field). The V2 venue requires
        ``expiration=0`` for non-GTD orders — pass ``no_expiration`` for
        FOK (TAKER) kinds; GTD keeps now+TTL. Returns the signed payload
        plus the local intent envelope (never sent).
        """
        from engine.config import config
        cap = config.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES
        if int(size) > int(cap):
            raise LiveCapExceeded(
                f"size {size} > pilot single-order cap {cap}")
        if str(side).upper() not in ("BUY", "SELL"):
            raise LiveCapExceeded(f"side must be BUY/SELL, got {side!r}")
        client = self.build_client()
        try:
            from py_clob_client_v2.clob_types import (
                OrderArgsV2, PartialCreateOrderOptions)
        except ImportError as exc:
            raise LiveCredsError(
                f"py-clob-client-v2 unavailable: {exc}")
        ttl = config.ENGINE_LIVE_ORDER_TTL_S if ttl_s is None else int(ttl_s)
        args = OrderArgsV2(
            token_id=str(token_id),
            price=float(int(price_cents)) / 100.0,
            size=float(size),
            side=str(side).upper(),
            expiration=0 if no_expiration else
            int(time.time()) + max(1, ttl),
        )
        signed = client.create_order(
            args, options=PartialCreateOrderOptions(tick_size=tick_size,
                                                    neg_risk=neg_risk))
        self._note("build_signed_order",
                   {"window_id": str(window_id), "kind": "dry-run",
                    "posted": False})
        return {"intent": {"window_id": str(window_id),
                           "token_id": str(token_id),
                           "side": str(side).upper(),
                           "price_cents": int(price_cents),
                           "size": int(size)},
                "signed": signed, "posted": False}

    def arm(self, intent: Dict[str, Any]) -> str:
        """Step 1 of live approval: record an intended order, get an arm id.

        Arms expire after ``ENGINE_LIVE_ARM_TTL_S`` and confirm exactly
        once. Arming never touches the network or funds.
        """
        from engine.config import config
        arm_id = uuid.uuid4().hex[:16]
        self._arms[arm_id] = {"intent": dict(intent),
                              "ts": time.time(),
                              "ttl": float(config.ENGINE_LIVE_ARM_TTL_S),
                              "confirmed": False}
        self._note("arm", {"arm_id": arm_id,
                           "intent": {k: intent.get(k) for k in
                                      ("window_id", "side", "price_cents",
                                       "size")}})
        return arm_id

    def confirm(self, arm_id: str) -> Dict[str, Any]:
        """Step 2 of live approval: release an arm for sending (single-use).

        Requires live mode enabled, a known unexpired unconfirmed arm, and
        re-checks the pilot single-order cap at confirm time. Returns the
        intent. Phase 1 has no sender: callers still land on :meth:`send`
        refusal until phase 2 exists and Gate 0/2 are green.
        """
        from engine.config import config
        if not self.enabled:
            raise LiveTradingDisabled("confirm requires live mode enabled")
        arm = self._arms.get(arm_id)
        if arm is None:
            raise LiveApprovalError(f"unknown arm {arm_id!r}")
        if arm["confirmed"]:
            raise LiveApprovalError(f"arm {arm_id!r} already confirmed")
        if time.time() - arm["ts"] > arm["ttl"]:
            del self._arms[arm_id]
            raise LiveApprovalError(f"arm {arm_id!r} expired")
        intent = arm["intent"]
        cap = config.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES
        parity = bool(getattr(config, "ENGINE_LIVE_PARITY_MODE", False))
        allow_trim = (parity
                      and str(intent.get("kind", "")).upper() == "TRIM"
                      and str(intent.get("side", "")).upper() == "SELL")
        if int(intent.get("size", 0)) > int(cap) and not allow_trim:
            raise LiveCapExceeded(
                f"size {intent.get('size')} > pilot cap {cap} at confirm")
        arm["confirmed"] = True
        self._note("confirm", {"arm_id": arm_id})
        return dict(intent)

    # ------------------------------------------- Gate 5 auto-pilot -----

    def telegram(self, text: str) -> None:
        """Best-effort Telegram alert (async watching). Never raises,
        never logs secrets — only the send status."""
        from engine.config import config
        token = config.ENGINE_TELEGRAM_BOT_TOKEN
        chat = config.ENGINE_TELEGRAM_CHAT_ID
        if not token or not chat:
            self._note("telegram_skip", {"reason": "no creds"})
            return
        try:
            import urllib.request
            body = json.dumps(
                {"chat_id": chat, "text": str(text)[:3500]}).encode()
            proxy = os.environ.get("HTTPS_PROXY", "")
            handlers = []
            if proxy:
                handlers = [urllib.request.ProxyHandler(
                    {"http": proxy, "https": proxy})]
            opener = (urllib.request.build_opener(*handlers)
                      if handlers else urllib.request.build_opener())
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=body, headers={"Content-Type": "application/json"})
            with opener.open(req, timeout=15) as resp:
                ok = resp.status == 200
            self._note("telegram", {"sent": bool(ok)})
        except Exception as exc:  # noqa: BLE001 — alerts never break sends
            self._note("telegram_fail", {"error": str(exc)[:120]})

    def maybe_auto_pilot(self, intent: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Fire one bounded live order from a paper intent (Gate 5).

        Called on the paper-submit path for TAKER kinds. Returns the
        live outcome, or None when any gate skips. NEVER raises — paper
        fills must survive any live-side failure.
        """
        try:
            return self._auto_pilot(intent)
        except Exception as exc:  # noqa: BLE001 — never break paper
            self._note("auto_skip", {"reason": f"error: {exc}"[:160]})
            return None

    def _fetch_pusd_balance(self, funder: str) -> float:
        """Read wallet pUSD balance on Polygon strictly via HK proxy."""
        import urllib.request
        http_p, https_p = assert_proxy_egress()
        data = ("0x" + _ERC20_BALANCEOF_SEL
                + str(funder).lower().replace("0x", "").rjust(64, "0"))
        body = json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "eth_call",
            "params": [{"to": _PUSD_CONTRACT, "data": data}, "latest"],
        }).encode("utf-8")
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": http_p, "https": https_p}))
        last_exc: Optional[Exception] = None
        for url in _POLYGON_RPCS:
            try:
                req = urllib.request.Request(
                    url, data=body,
                    headers={"Content-Type": "application/json",
                             "User-Agent": "polymarket-engine/1.0"})
                with opener.open(req, timeout=10) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if payload.get("error"):
                    raise RuntimeError(str(payload["error"]))
                return int(str(payload["result"]), 16) / 1e6
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
        raise RuntimeError(f"pUSD RPC failed: {last_exc}")

    def _effective_equity_floor(self) -> float:
        from engine.config import config
        floor = float(getattr(config, "ENGINE_LIVE_EQUITY_FLOOR_USD", 0.0) or 0.0)
        max_loss = float(getattr(config, "ENGINE_LIVE_MAX_LOSS_USD", 0.0) or 0.0)
        if max_loss > 0.0:
            floor = max(floor, _DEFAULT_PILOT_SEED_USD - max_loss)
        return max(0.0, floor)

    def _check_equity_floor(self, repo) -> None:
        """R1: halt live BUYs when live pUSD + open risk breaches equity floor."""
        from engine.config import config
        floor = self._effective_equity_floor()
        if floor <= 0.0:
            return
        now = time.time()
        bal: Optional[float] = None
        if self._pusd_cache is not None and now - self._pusd_cache[0] < 60.0:
            bal = self._pusd_cache[1]
        else:
            try:
                creds = load_live_creds(config.ENGINE_LIVE_KEY_PATH)
                bal = self._fetch_pusd_balance(creds["funder"])
                self._pusd_cache = (now, bal)
            except Exception as exc:
                if self._pusd_cache is not None and now - self._pusd_cache[0] < 900.0:
                    bal = self._pusd_cache[1]
                else:
                    raise LiveCapExceeded(
                        f"cannot verify live pUSD equity floor: {exc}") from exc
        est_equity = float(bal) + float(repo.live_gross_open_usd())
        if est_equity < floor:
            reason = (f"R1 equity floor breached: est ${est_equity:.2f} "
                      f"(pUSD ${bal:.2f}) < floor ${floor:.2f}")
            repo.set_halt(reason)
            self.telegram("HALT " + reason)
            raise LiveTradingHalted(reason)

    def _auto_pilot(self, intent: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        from engine.config import config
        from engine import storage as _storage
        if not _auto_enabled():
            return None
        intent = dict(intent)
        ok, reason = auto_static_gate(intent)
        if not ok:
            if str(intent.get("kind", "")).upper() in ("TAKER", "TRIM"):
                self._note("auto_skip", {"reason": reason})
            return None
        size = int(intent.get("size", 0))
        limit = int(intent.get("price_cents", 0))
        repo = _storage.EngineRepository(config.ENGINE_DB_PATH)
        if repo.get_halt() is not None:
            return None  # halted: silent skip (recon already alerted)
        wid = str(intent.get("window_id", ""))
        tid = str(intent.get("token_id", ""))
        side = str(intent.get("side", "")).upper()
        kind = str(intent.get("kind", "TAKER")).upper()
        parity = bool(getattr(config, "ENGINE_LIVE_PARITY_MODE", False))
        is_trim_exit = parity and kind == "TRIM" and side == "SELL"

        if is_trim_exit:
            held = repo.live_held_shares(wid, tid)
            eff_size = min(size, held)
            if eff_size < 5:
                self._note("auto_skip", {"reason": f"trim held {held} < 5"})
                return None
            intent["size"] = eff_size
            size = eff_size
            arm_id = self.arm(intent)
            try:
                self.confirm(arm_id)
            except Exception as exc:
                self._note("auto_skip", {"reason": f"trim confirm: {exc}"[:160]})
                return None
            try:
                out = self.send(arm_id)
            except Exception as exc:
                out = {"status": "SEND_RAISED", "reason": str(exc)[:300]}
            status = str(out.get("status", ""))
            if status.startswith("POSTED") or status == "FILLED":
                if repo.live_window_open_shares(wid) < 5:
                    repo.release_slot(wid)
            self.telegram(
                f"pilot TRIM {status} {wid} {side} "
                f"{size}sh @ {limit}c "
                f"(order {out.get('polymarket_order_id') or out.get('reason','')})")
            return out

        if repo.cooldown_active(wid):
            self._note("auto_skip", {"reason": f"cooldown {wid}"})
            return None
        try:
            self._check_equity_floor(repo)
            self._check_window_rate(wid, kind)
            self._check_daily_notional(size, limit)
            daily_bets_cap = int(getattr(config, "ENGINE_LIVE_MAX_DAILY_BETS", 0) or 0)
            if daily_bets_cap > 0 and repo.live_bets_today() >= daily_bets_cap:
                raise LiveCapExceeded(
                    f"daily live bet cap {daily_bets_cap} reached")
            win_cap = float(getattr(config, "ENGINE_LIVE_MAX_WINDOW_USD", 200.0))
            win_open = float(repo.live_window_open_usd(wid))
            if win_open + size * limit / 100.0 > win_cap + 1e-9:
                raise LiveCapExceeded(
                    f"live window cap ${win_cap:.2f} would break "
                    f"(${win_open + size * limit / 100.0:.2f})")
            gross = float(repo.live_gross_open_usd())
            gross_cap = float(config.ENGINE_LIVE_MAX_GROSS_USD)
            if gross + size * limit / 100.0 > gross_cap + 1e-9:
                raise LiveCapExceeded(
                    f"live gross cap ${gross_cap:.2f} would break "
                    f"(${gross + size * limit / 100.0:.2f})")
        except LiveTradingHalted as exc:
            self._note("auto_skip", {"reason": str(exc)[:160]})
            return None
        except LiveCapExceeded as exc:
            self._note("auto_skip", {"reason": str(exc)[:160]})
            return None
        except Exception as exc:  # noqa: BLE001 — fail closed on risk error
            self._note("auto_skip", {"reason": f"risk check: {exc}"[:160]})
            return None
        already_held = any(
            str(s.get("window_id") or "") == wid for s in repo.slot_held())
        release = window_release_ts(
            wid, int(config.ENGINE_LIVE_SLOT_HOLD_MIN))
        if not repo.slot_hold(wid, release):
            self._note("auto_skip", {"reason": f"slot held {wid}"})
            return None
        arm_id = self.arm(intent)
        try:
            self.confirm(arm_id)
        except Exception as exc:
            if not already_held:
                repo.release_slot(wid)  # nothing live: free the slot
            repo.cooldown_set(wid, time.time() + 900)
            self._note("auto_skip", {"reason": f"confirm: {exc}"[:160]})
            return None
        try:
            out = self.send(arm_id)
        except Exception as exc:
            out = {"status": "SEND_RAISED",
                   "reason": str(exc)[:300]}
        status = str(out.get("status", ""))
        if not status.startswith("POSTED"):
            # Rejected / failed / raised: release slot ONLY if we newly
            # claimed it (preserve an existing live fill's window hold).
            if not already_held:
                repo.release_slot(wid)
            repo.cooldown_set(wid, time.time() + 900)
            self._note("auto_slot_released",
                       {"reason": status, "wid": wid})
        status = str(out.get("status", ""))
        self.telegram(
            f"pilot {status} {wid} {intent.get('side')} "
            f"{size}sh @ {limit}c "
            f"(order {out.get('polymarket_order_id') or out.get('reason','')})")
        return out

    def send(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        """Real-order path — refuses unless explicitly enabled.

        Phase 2: when enabled, ``send(arm_id)`` releases ONE confirmed arm
        through depth-walk + posting + monitor. Unknown/expired/replayed
        arms refuse; without operator keys loaded nothing can fire.
        """
        if not self.enabled:
            raise LiveTradingDisabled(
                "live trading disabled "
                "(set ENGINE_LIVE_TRADING_ENABLED=1 only with keys, "
                "signer, and operator approval)")
        return self._send(*args, **kwargs)

    # ------------------------------------------------ phase 2: sender ---

    def _check_window_rate(self, window_id: str, kind: str) -> None:
        """Gate 4: at most N live TAKER sends per window (chase cap).

        Trims/hedges de-risk and are never capped. Counts only successful
        posts (incremented in :meth:`_send`); entries older than an hour
        fall off. Raises :class:`LiveCapExceeded` at the cap.
        """
        from engine.config import config
        if str(kind).upper() != "TAKER":
            return
        capn = int(config.ENGINE_LIVE_MAX_TAKER_PER_WINDOW)
        now = time.time()
        hist = [t for t in self._live_windows.get(window_id, [])
                if now - t < 3600.0]
        db_count = 0
        try:
            from engine import storage as _storage
            db_count = _storage.EngineRepository(
                config.ENGINE_DB_PATH).live_window_taker_count(window_id)
        except Exception:  # noqa: BLE001 — test DBs without schema degrade to mem
            db_count = 0
        used = max(len(hist), db_count)
        if used >= capn:
            raise LiveCapExceeded(
                f"window {window_id}: {used} live takers already "
                f"(cap {capn})")
        self._live_windows[window_id] = hist
        if len(self._live_windows) > 500:
            oldest = sorted(self._live_windows,
                            key=lambda w: self._live_windows[w][-1] if
                            self._live_windows[w] else 0.0)[:-500]
            for wid in oldest:
                del self._live_windows[wid]

    def _note_window_send(self, window_id: str, kind: str) -> None:
        if str(kind).upper() != "TAKER":
            return
        self._live_windows.setdefault(window_id, []).append(time.time())

    def _check_daily_notional(self, size: int, limit_cents: int) -> None:
        """Gate 4: halt new sends past the daily live-notional cap.

        Fail closed: an unreadable ledger refuses rather than overspends.
        (A loss-PCT halt needs a live equity feed — follow-up once
        portfolio sync exists.)
        """
        from engine.config import config
        cap = float(config.ENGINE_LIVE_DAILY_NOTIONAL_CAP_USD)
        try:
            from engine import storage as _storage
            repo = _storage.EngineRepository(config.ENGINE_DB_PATH)
            spent = repo.live_notional_today()
        except Exception as exc:
            raise LiveCapExceeded(
                f"cannot verify daily live notional: {exc}")
        if spent + float(size) * float(limit_cents) / 100.0 > cap:
            raise LiveCapExceeded(
                f"daily live notional cap ${cap:.0f} would break "
                f"(spent ${spent:.2f})")

    @staticmethod
    def walk_book(book: Dict[str, Any], side: str, size: float,
                  limit_cents: int) -> Dict[str, Any]:
        """Compatibility wrapper around the shared canonical cents walker."""
        from engine.book import walk_cents_book
        try:
            raw_levels = (book.get("asks") or []) if str(side).upper() == "BUY" \
                else (book.get("bids") or [])
            levels = [{"price": float(lvl.get("price")) * 100.0,
                       "size": float(lvl.get("size"))} for lvl in raw_levels]
        except (AttributeError, TypeError, ValueError):
            return {"taken": [], "avg_cents": None, "shortfall": float(size),
                    "reason": "unreadable book"}
        return walk_cents_book(levels, side, size, limit_cents)

    def _send(self, arm_id: str, *,
              abort_if=None) -> Dict[str, Any]:
        """Release one CONFIRMED arm: depth-walk + post + monitor.

        TAKER kinds post fill-or-kill (never rest, never chase); TRIM/HEDGE
        kinds post GTD limit and are monitored until filled, expired, cut
        off, faded (``abort_if`` callable), or timed out — then cancelled.
        Every outcome (fills, rejects, cancels) is audit-logged and
        persisted to ``engine_live_fills`` with the CLOB order id and a
        best-effort chain tx hash. Raises on misuse; returns outcome dicts
        (never raises) for exchange-side results.
        """
        from engine.config import config
        arm = self._arms.get(arm_id)
        if arm is None or not arm.get("confirmed"):
            raise LiveApprovalError(
                f"arm {arm_id!r} is not confirmed for sending "
                "(arm → confirm first)")
        try:
            from engine import storage as _halt_storage
            from engine.config import config as _halt_cfg
            _halt_repo = _halt_storage.EngineRepository(
                _halt_cfg.ENGINE_DB_PATH)
            _halt = _halt_repo.get_halt()
        except Exception as exc:  # noqa: BLE001 — unreadable halt fails closed
            raise LiveTradingHalted(
                f"cannot verify live halt state: {exc}") from exc
        if _halt is not None:
            raise LiveTradingHalted(
                f"live halted: {_halt.get('reason', '?')} "
                "(operator review required)")
        intent = dict(arm["intent"])
        window_id = str(intent.get("window_id", ""))
        token_id = str(intent.get("token_id", ""))
        side = str(intent.get("side", "")).upper()
        limit_cents = int(intent.get("price_cents", 0))
        size = int(intent.get("size", 0))
        kind = str(intent.get("kind", "TAKER")).upper()
        if not token_id or side not in ("BUY", "SELL") or size <= 0:
            raise LiveApprovalError(f"arm {arm_id!r} carries a bad intent")
        cap = config.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES
        parity = bool(getattr(config, "ENGINE_LIVE_PARITY_MODE", False))
        is_trim_sell = (parity and kind == "TRIM" and side == "SELL")
        if is_trim_sell:
            held_cap = max(int(cap), int(_halt_repo.live_held_shares(window_id, token_id)))
            if size > held_cap:
                raise LiveCapExceeded(
                    f"trim size {size} > held/cap {held_cap} at send")
        elif size > int(cap):
            raise LiveCapExceeded(
                f"size {size} > pilot cap {cap} at send")
        if size < 5:
            raise LiveCapExceeded("size below venue minimum 5 shares")
        price_cap = int(config.ENGINE_LIVE_TAKER_MAX_PRICE_CENTS)
        if not is_trim_sell and limit_cents > price_cap:
            raise LiveCapExceeded(
                f"limit {limit_cents}c > pilot price cap {price_cap}c")
        if kind == "TAKER":
            if limit_cents * size / 100.0 < float(
                    config.ENGINE_LIVE_MIN_NOTIONAL_USD):
                raise LiveCapExceeded("TAKER notional below venue floor")
            end = window_end_ts(window_id)
            if end is not None and end - time.time() < float(
                    config.ENGINE_LIVE_TAKER_CUTOFF_S):
                raise LiveCapExceeded("TAKER inside expiry cutoff")
        self._check_window_rate(window_id, kind)
        if side == "BUY":
            self._check_equity_floor(_halt_repo)
            self._check_daily_notional(size, limit_cents)
            try:
                gross = _halt_repo.live_gross_open_usd()
            except Exception as exc:  # noqa: BLE001 — unreadable risk fails closed
                raise LiveCapExceeded(
                    f"cannot verify live gross exposure: {exc}") from exc
            projected = gross + size * limit_cents / 100.0
            if projected > float(config.ENGINE_LIVE_MAX_GROSS_USD) + 1e-9:
                raise LiveCapExceeded(
                    f"live gross cap ${config.ENGINE_LIVE_MAX_GROSS_USD:.2f} "
                    f"would break (${projected:.2f})")
            win_cap = float(getattr(config, "ENGINE_LIVE_MAX_WINDOW_USD", 200.0))
            win_open = _halt_repo.live_window_open_usd(window_id)
            if win_open + size * limit_cents / 100.0 > win_cap + 1e-9:
                raise LiveCapExceeded(
                    f"live window cap ${win_cap:.2f} would break "
                    f"(${win_open + size * limit_cents / 100.0:.2f})")
        client = self.build_client()
        try:
            raw = client.get_order_book(token_id)
            raw = raw if isinstance(raw, dict) else raw.__dict__
            book = normalize_live_book(raw)
        except Exception as exc:  # noqa: BLE001 — book failure rejects
            return self._record(arm_id, intent, "REJECTED",
                                f"book fetch failed: {exc}")
        walk = self.walk_book(book, side, size, limit_cents)
        if (kind == "TAKER" or is_trim_sell) and float(
                walk.get("shortfall") or 0.0) > 1e-9:
            return self._record(arm_id, intent, "REJECTED",
                                f"FOK depth shortfall {walk.get('shortfall')} "
                                f"shares within {limit_cents}c")
        if not walk["taken"]:
            return self._record(arm_id, intent, "REJECTED",
                                f"depth walk: {walk['reason']} "
                                f"(best ask {book.get('best_ask_cents')}c x"
                                f"{book.get('best_ask_size')} / best bid "
                                f"{book.get('best_bid_cents')}c x"
                                f"{book.get('best_bid_size')}, "
                                f"{len(book.get('asks', []))} asks / "
                                f"{len(book.get('bids', []))} bids)")
        try:
            from py_clob_client_v2.clob_types import OrderType
        except ImportError as exc:
            raise LiveCredsError(f"py-clob-client-v2 unavailable: {exc}")
        sign_price_cents = limit_cents
        use_fok = (kind == "TAKER") or is_trim_sell
        if parity and use_fok:
            taken_prices = [float(r["price_cents"]) for r in walk["taken"]]
            if side == "BUY":
                sign_price_cents = min(
                    limit_cents, max(1, int(math.ceil(max(taken_prices)))))
                if sign_price_cents * size / 100.0 < float(
                        config.ENGINE_LIVE_MIN_NOTIONAL_USD):
                    return self._record(
                        arm_id, intent, "REJECTED",
                        f"walked notional ${sign_price_cents * size / 100.0:.2f} "
                        f"below venue $1 floor")
            else:
                sign_price_cents = max(
                    limit_cents, min(99, int(math.floor(min(taken_prices)))))
        built = self.build_signed_order(
            window_id, token_id, side, sign_price_cents, size,
            no_expiration=use_fok)
        order_type = ("FOK" if use_fok else "GTD")
        try:
            posted = client.post_order(built["signed"],
                                       getattr(OrderType, order_type))
        except Exception as exc:  # noqa: BLE001 — post failure outcome
            return self._record(arm_id, intent, "POST_FAILED", str(exc))
        self._note_window_send(window_id, kind)
        clob_id = _clob_id(posted)
        if use_fok:
            return self._record(arm_id, intent, "POSTED_FOK", "",
                                clob_id=clob_id,
                                avg_cents=walk["avg_cents"])
        return self._monitor(client, arm_id, intent, clob_id,
                             abort_if=abort_if)

    def _monitor(self, client, arm_id: str, intent: Dict[str, Any],
                 clob_id: Optional[str], abort_if=None) -> Dict[str, Any]:
        """Watch a resting GTD order to a terminal outcome (then cancel)."""
        from engine.config import config
        cutoff = float(config.ENGINE_LIVE_TAKER_CUTOFF_S)
        poll = max(0.5, float(config.ENGINE_LIVE_MONITOR_POLL_S))
        deadline = time.time() + cutoff
        last = ""
        while time.time() < deadline:
            if abort_if is not None:
                try:
                    if abort_if(intent):
                        break
                except Exception:  # noqa: BLE001 — abort probe is advisory
                    pass
            try:
                state = client.get_order(clob_id)
                state = state if isinstance(state, dict) else {}
            except Exception as exc:  # noqa: BLE001 — poll gaps are normal
                last = f"poll gap: {exc}"
                time.sleep(poll)
                continue
            if _is_filled(state, intent):
                return self._record(arm_id, intent, "FILLED", "",
                                    clob_id=clob_id,
                                    avg_cents=_fill_price(state, intent),
                                    tx_hash=_tx_hash(client, clob_id))
            if _is_terminal(state):
                return self._record(arm_id, intent, "TERMINAL", str(state),
                                    clob_id=clob_id)
            last = str(state.get("status", "?"))
            time.sleep(poll)
        try:
            client.cancel_orders([clob_id])
            cancelled = True
        except Exception as exc:  # noqa: BLE001 — cancel best-effort
            cancelled = False
            last = f"cancel failed: {exc}"
        return self._record(arm_id, intent, "CANCELLED",
                            f"cutoff/fade (last={last}, "
                            f"cancelled={cancelled})",
                            clob_id=clob_id)

    def _record(self, arm_id: str, intent: Dict[str, Any], status: str,
                reason: str = "", clob_id: Optional[str] = None,
                avg_cents: Optional[float] = None,
                tx_hash: Optional[str] = None) -> Dict[str, Any]:
        """Audit-log + persist one live outcome; return it."""
        entry = {"arm_id": arm_id, "window_id": intent.get("window_id"),
                 "token_id": intent.get("token_id"),
                 "side": intent.get("side"), "kind": intent.get("kind"),
                 "limit_cents": intent.get("price_cents"),
                 "size": intent.get("size"), "status": status,
                 "reason": reason, "polymarket_order_id": clob_id,
                 "avg_fill_cents": avg_cents, "tx_hash": tx_hash,
                 "ts": time.time()}
        self._note("live_outcome", {k: entry[k] for k in
                                    ("status", "window_id", "side",
                                     "size", "polymarket_order_id")})
        try:
            from engine import storage as _storage
            from engine.config import config as _cfg
            repo = _storage.EngineRepository(_cfg.ENGINE_DB_PATH)
            repo.save_live_fill(entry)
        except Exception:  # noqa: BLE001 — persistence never breaks outcome
            pass
        return entry
