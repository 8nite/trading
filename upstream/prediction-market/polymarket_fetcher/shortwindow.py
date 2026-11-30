"""ShortWindowSource — BTC/ETH 5m/15m Up-or-Down discovery (architecture §2.1).

Discovers active Polymarket short-window binary markets through two paths:

* **slug probe** (primary): ``GET /events?slug={asset}-updown-{tf}-{epoch}``
  where epoch = unix window-start second aligned to the timeframe grid
  (:00/:05/:10… for 5m, :00/:15/:30/:45 for 15m). Slugs are epoch-based and
  computable offline (research §1.2). Both the *current* and the *previous*
  window epoch are probed so a just-expired window can still be observed
  resolving while the next one trades.
* **tag sweep** (fallback): ``GET /markets?closed=false&tag_id=21&
  end_date_min=<now ISO>&order=endDate&ascending=true&limit=50``, filtered to
  slug prefix ``^(btc|eth)-updown-(5m|15m)-\\d+$`` (plain listing endpoints are
  polluted by stale never-resolved markets without ``end_date_min``).

Gamma field contract (research §1.4): ``outcomes`` / ``outcomePrices`` /
``clobTokenIds`` are **JSON-string-encoded** arrays; token order is
``[Up, Down]``; ``bestBid``/``bestAsk`` are 0–1 decimals stored as integer
cents (×100); strikes are extracted from the description text (tolerating
null — live norm for TWAP-vs-open markets).

Lifecycle: ``CREATED`` (before window start) → ``ACTIVE`` → ``EXPIRING``
(final 30 s) → ``SETTLED`` (marked by the settlement worker via
:meth:`ShortWindowSource.set_window_settled`; sticky across re-discovery).
Windows discovered via both paths are deduplicated by slug id and mirrored
into :class:`engine.state.EngineState` via ``upsert_window``.

Poll cadence: ≤2 s normally, ≤0.5 s within the final 30 s of the soonest
unsettled window so rollover appears within seconds of the boundary. A daemon
worker thread (:meth:`start` / :meth:`stop`) drives the loop; headless callers
use :meth:`poll_once` directly.

All outbound HTTP goes through the injected transport (defaults to
``requests``), wrapped with the shared resilience helpers
(:func:`retry_with_backoff`, :class:`RateLimiter`) from ``resilience.py``.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests

from polymarket_fetcher.resilience import RateLimiter, retry_with_backoff

logger = logging.getLogger(__name__)

GAMMA_BASE = "https://gamma-api.polymarket.com"

#: Timeframe label → window length in seconds.
TF_SECONDS = {"5m": 300.0, "15m": 900.0}

#: Inverse map (seconds → label), derived once.
_SECONDS_TF = {int(v): k for k, v in TF_SECONDS.items()}

#: Slug grammar shared by probe and sweep paths (research §1.2).
SLUG_RE = re.compile(r"^(btc|eth)-updown-(5m|15m)-(\d+)$")

#: Plausibility bounds for a slug-encoded epoch. Windows are ephemeral
#: (5m/15m); an epoch whose window ended more than MAX_EPOCH_AGE_S ago (or
#: that lies implausibly far ahead) cannot be a live tradable window — such
#: slugs (e.g. ``btc-updown-5m-100`` surfaced by the tag sweep) previously
#: half-parsed into state and then failed feature computation every tick.
MAX_EPOCH_AGE_S = 365 * 86400.0
MIN_PLAUSIBLE_EPOCH_S = 1500000000          # 2017-07-08Z, well before series

#: Strike extraction from description text ("$63,000", "$2,518.45"); the live
#: norm is TWAP-vs-open descriptions with no dollar figure → None is expected.
_STRIKE_RE = re.compile(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)")

#: Final-stretch thresholds (architecture §2.1).
EXPIRING_FINAL_S = 30.0
FAST_POLL_S = 0.5
MAX_POLL_S = 2.0


def window_epoch(now: float, tf: int) -> int:
    """Unix window-start second for the timeframe grid containing *now*.

    Uses exact integer floor division (no float rounding drift): the 15m
    epoch base (1787359200) is divisible by 900 and every aligned boundary
    stays on the grid.
    """
    tf = int(tf)
    return int(int(now) // tf * tf)


def current_slug(asset: str, tf: str, now: float) -> str:
    """Slug for the window covering *now*: ``{asset}-updown-{tf}-{epoch}``."""
    return f"{asset.lower()}-updown-{tf}-{window_epoch(now, TF_SECONDS[tf])}"


def probe_epochs(tf: int, now: Optional[float] = None) -> List[int]:
    """Epochs to probe: the current window and the previous one."""
    ref = time.time() if now is None else float(now)
    cur = window_epoch(ref, tf)
    return [cur, cur - int(tf)]


def plausible_slug_epoch(epoch: int, tf_seconds: float,
                         now: Optional[float] = None) -> bool:
    """True when a slug-encoded window-start epoch is physically plausible.

    Windows are ephemeral (5m/15m), so a plausible epoch satisfies:

    * ``epoch >= MIN_PLAUSIBLE_EPOCH_S`` (not 1970-era junk such as the
      sweep's ``btc-updown-5m-100``),
    * ``epoch`` no more than MAX_EPOCH_AGE_S ahead of *now* (no far-future
      fabrications), and
    * the window's end no more than MAX_EPOCH_AGE_S in the past (a year-old
      or older window cannot be live).

    Windows still open or merely upcoming pass (negative ``ref − end``
    included); only archaeologically stale or absurd epochs are dropped.
    """
    ref = time.time() if now is None else float(now)
    epoch = int(epoch)
    end = epoch + float(tf_seconds)
    return (epoch >= MIN_PLAUSIBLE_EPOCH_S
            and epoch - ref <= MAX_EPOCH_AGE_S
            and ref - end <= MAX_EPOCH_AGE_S)


def extract_strike(description: Optional[str]) -> Optional[float]:
    """First ``$X`` price mentioned in *description*, or None (null-tolerant)."""
    if not description:
        return None
    match = _STRIKE_RE.search(str(description))
    if match is None:
        return None
    try:
        return float(match.group(1).replace(",", ""))
    except ValueError:
        return None


@dataclass
class ContractWindow:
    """One discovered binary window (architecture §2.1 emission shape)."""

    id: str                       # slug — globally unique across paths
    asset: str                    # BTC | ETH
    timeframe: str                # 5m | 15m
    window_start: int             # unix s
    window_end: int               # unix s
    up_token: str                 # clobTokenIds[0]
    down_token: str               # clobTokenIds[1]
    best_bid_cents: Optional[int]
    best_ask_cents: Optional[int]
    tick_size_cents: int
    order_min_size: int
    condition_id: Optional[str]
    strike: Optional[float]
    twap_lookback_seconds: Optional[int]
    status: str                   # CREATED | ACTIVE | EXPIRING | SETTLED
    question: Optional[str] = None
    gamma_id: Optional[str] = None
    settled_outcome: Optional[str] = None
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


def _decoded_list(raw: Any) -> List[Any]:
    """Decode a JSON-string-encoded gamma field; reject anything malformed."""
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if not isinstance(raw, str):
        raise ValueError(f"expected JSON-string field, got {type(raw).__name__}")
    decoded = json.loads(raw)
    if not isinstance(decoded, list):
        raise ValueError("encoded field did not decode to a list")
    return decoded


def _int_cents(value: Any) -> Optional[int]:
    """0–1 decimal wire price → integer cents (None-tolerant)."""
    try:
        if value is None or value == "":
            return None
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        return None


def compute_status(window_start: int, window_end: int, now: float) -> str:
    """Lifecycle status for a not-yet-settled window at *now*."""
    if now < window_start:
        return "CREATED"
    if now >= window_end - EXPIRING_FINAL_S:
        return "EXPIRING"
    return "ACTIVE"


def parse_gamma_market(market: Dict[str, Any],
                       fetched_at: float) -> Optional[ContractWindow]:
    """Parse one gamma market object into a :class:`ContractWindow`.

    Returns None for anything off-pattern: slug outside the
    ``{btc|eth}-updown-{5m|15m}-{epoch}`` grammar, an implausible slug epoch
    (window ended more than a year ago or lies far in the future — junk
    sweep rows like ``btc-updown-5m-100`` are dropped at parse time instead
    of poisoning state), or malformed JSON-string fields (research §1.5
    gotcha) — bad rows are skipped loudly in logs, never half-parsed into
    state.
    """
    try:
        slug = str((market or {}).get("slug") or "")
        match = SLUG_RE.match(slug)
        if match is None:
            return None
        asset_slug, tf, epoch = match.group(1), match.group(2), int(match.group(3))
        if not plausible_slug_epoch(epoch, TF_SECONDS[tf], now=fetched_at):
            logger.debug("rejecting gamma market %r: implausible epoch %d",
                         slug, epoch)
            return None

        outcomes = _decoded_list(market.get("outcomes"))
        if len(outcomes) < 2 or str(outcomes[0]).lower() != "up":
            return None
        prices = _decoded_list(market.get("outcomePrices"))
        if len(prices) < 2:
            return None
        tokens = _decoded_list(market.get("clobTokenIds"))
        if len(tokens) < 2:
            return None
        up_token, down_token = str(tokens[0]), str(tokens[1])
        if not up_token or not down_token:
            return None

        cfg = market.get("cryptoMarketConfig") or {}
        lookback = cfg.get("twapLookbackSeconds") if isinstance(cfg, dict) else None

        window_start = epoch
        window_end = epoch + TF_SECONDS[tf]
        return ContractWindow(
            id=slug,
            asset=asset_slug.upper(),
            timeframe=_SECONDS_TF[TF_SECONDS[tf]],
            window_start=window_start,
            window_end=window_end,
            up_token=up_token,
            down_token=down_token,
            best_bid_cents=_int_cents(market.get("bestBid")),
            best_ask_cents=_int_cents(market.get("bestAsk")),
            tick_size_cents=_int_cents(market.get("orderPriceMinTickSize")) or 1,
            order_min_size=int(market.get("orderMinSize") or 5),
            condition_id=market.get("conditionId"),
            strike=extract_strike(market.get("description")),
            twap_lookback_seconds=int(lookback) if lookback is not None else None,
            status=compute_status(window_start, window_end, fetched_at),
            question=market.get("question"),
            gamma_id=str(market.get("id")) if market.get("id") is not None else None,
        )
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        logger.debug("rejecting gamma market %r: %s",
                     (market or {}).get("slug"), exc)
        return None


def _default_http() -> requests.Session:
    """Default outbound transport: a plain requests session."""
    return requests.Session()


class ShortWindowSource:
    """Discovers and tracks BTC/ETH 5m/15m windows; mirrors into EngineState."""

    def __init__(self,
                 state=None,
                 http=None,
                 poll_interval: float = MAX_POLL_S,
                 rate_limiter: Optional[RateLimiter] = None,
                 tape=None):
        self.state = state
        self.http = http if http is not None else _default_http()
        # 8 probes + occasional sweep per cycle → ~8 rps ceiling keeps us far
        # under gamma public limits while leaving headroom inside the 2 s tick.
        self.rate_limiter = rate_limiter or RateLimiter(8.0)
        self.tape = tape
        self.poll_interval = float(poll_interval)

        self._lock = threading.RLock()
        self._windows: Dict[str, Dict[str, Any]] = {}

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._killed = threading.Event()    # kill_loop debug seam (spotfeed parity)

    # ------------------------------------------------------------------ urls

    def _events_url(self, slug: str) -> str:
        return f"{GAMMA_BASE}/events?slug={slug}"

    def _sweep_url(self, now: float) -> str:
        end_date_min = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        return (f"{GAMMA_BASE}/markets?closed=false&tag_id=21"
                f"&end_date_min={end_date_min}"
                f"&order=endDate&ascending=true&limit=50")

    # -------------------------------------------------------------- fetching

    @retry_with_backoff(retries=1, base_delay=0.2, max_delay=1.0)
    def _get_json(self, url: str) -> Any:
        self.rate_limiter.wait()
        resp = self.http.get(url, timeout=5)
        resp.raise_for_status()
        return resp.json()

    def resolve_gamma_winner(self, window_id: str) -> Optional[str]:
        """Return official Gamma winner ('UP'|'DOWN') if closed, else None."""
        try:
            data = self._get_json(self._events_url(str(window_id)))
        except Exception:  # noqa: BLE001 — fallback to SpotFeed TWAP
            return None
        if isinstance(data, list):
            event = data[0] if data else None
        elif isinstance(data, dict):
            event = data
        else:
            return None
        if not isinstance(event, dict):
            return None
        markets = event.get("markets") or []
        if not markets or not isinstance(markets[0], dict):
            return None
        m = markets[0]
        if not m.get("closed"):
            return None
        outcomes = m.get("outcomes")
        prices = m.get("outcomePrices")
        try:
            if isinstance(outcomes, str):
                outcomes = json.loads(outcomes)
            if isinstance(prices, str):
                prices = json.loads(prices)
        except (TypeError, ValueError):
            return None
        if not isinstance(outcomes, list) or not isinstance(prices, list):
            return None
        for outcome, px in zip(outcomes, prices):
            try:
                if float(px) >= 0.99:
                    label = str(outcome).strip().upper()
                    if label in ("UP", "YES"):
                        return "UP"
                    if label in ("DOWN", "NO"):
                        return "DOWN"
            except (TypeError, ValueError):
                continue
        return None

    @staticmethod
    def keep_sweep_row(row: Dict[str, Any]) -> bool:
        """Sweep filter: keep only ``{btc|eth}-updown-{5m|15m}-{epoch}`` rows
        with a plausible epoch (junk epochs like ``...-100`` never enter)."""
        match = SLUG_RE.match(str((row or {}).get("slug") or ""))
        if match is None:
            return False
        return plausible_slug_epoch(int(match.group(3)),
                                    TF_SECONDS[match.group(2)])

    # ---------------------------------------------------------------- ingest

    def _absorb_gamma_market(self, market: Any,
                             fetched_at: Optional[float] = None) -> List[str]:
        """Parse + dedup-merge one gamma event or flat sweep row.

        Accepts either a full event payload (``{"markets": [...]}``) or a bare
        market row (the sweep endpoint returns rows, not events). Windows seen
        on both paths collapse onto their slug id; SETTLED is sticky against
        later re-discovery. Mirrors every merge into EngineState.
        """
        if not isinstance(market, dict):
            return []
        fetched = time.time() if fetched_at is None else float(fetched_at)
        sub_markets = market.get("markets")
        if isinstance(sub_markets, list):
            absorbed: List[str] = []
            for sub in sub_markets:
                absorbed.extend(self._absorb_gamma_market(sub, fetched_at=fetched))
            return absorbed

        window = parse_gamma_market(market, fetched)
        if window is None:
            return []

        with self._lock:
            existing = self._windows.get(window.id)
            if existing is not None and existing.get("status") == "SETTLED":
                # Settlement verdict outranks a fresher-but-unsettled payload.
                window.status = "SETTLED"
                window.settled_outcome = existing.get("settled_outcome")
            window.updated_at = fetched
            record = window.to_dict()
            self._windows[window.id] = record

        if self.state is not None:
            self.state.upsert_window(dict(record))
        return [window.id]

    def _sweep_fallback(self, now: float) -> None:
        """Tag-21 sweep bounded to upcoming end dates, prefix-filtered."""
        payload = self._get_json(self._sweep_url(now))
        rows = payload if isinstance(payload, list) else []
        for row in rows:
            if isinstance(row, dict) and self.keep_sweep_row(row):
                self._absorb_gamma_market(row, fetched_at=now)

    def poll_once(self, now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
        """One discovery cycle: probe all slug candidates, sweep on any miss."""
        ref = time.time() if now is None else float(now)
        missed = False
        for asset in ("btc", "eth"):
            for tf in ("5m", "15m"):
                for epoch in probe_epochs(TF_SECONDS[tf], now=ref):
                    slug = f"{asset}-updown-{tf}-{epoch}"
                    try:
                        payload = self._get_json(self._events_url(slug))
                    except Exception as exc:  # noqa: BLE001 — degraded, sweep below
                        logger.warning("slug probe failed for %s: %s", slug, exc)
                        missed = True
                        continue
                    # /events returns a list; tolerate a bare event object too.
                    events = (payload if isinstance(payload, list)
                              else [payload] if isinstance(payload, dict) else [])
                    if not events:
                        missed = True
                        continue
                    for event in events:
                        self._absorb_gamma_market(event, fetched_at=ref)
        if missed:
            try:
                self._sweep_fallback(ref)
            except Exception as exc:  # noqa: BLE001 — degraded cycle, retry next
                logger.warning("tag sweep failed: %s", exc)
        self.refresh_statuses(now=ref)
        return self.windows_snapshot()

    # ------------------------------------------------------------- lifecycle

    def refresh_statuses(self, now: Optional[float] = None) -> Dict[str, str]:
        """Recompute CREATED/ACTIVE/EXPIRING for all unsettled windows.

        SETTLED is terminal — never recomputed. Mirrors transitions into
        EngineState and returns ``{window_id: status}``.
        """
        ref = time.time() if now is None else float(now)
        out: Dict[str, str] = {}
        with self._lock:
            for wid, record in self._windows.items():
                if record.get("status") == "SETTLED":
                    out[wid] = "SETTLED"
                    continue
                status = compute_status(record["window_start"],
                                        record["window_end"], ref)
                if status != record.get("status"):
                    record["status"] = status
                    record["updated_at"] = ref
                    if self.state is not None:
                        self.state.upsert_window(dict(record))
                out[wid] = status
        return out

    def set_window_settled(self, window_id: str, outcome: str,
                           now: Optional[float] = None) -> None:
        """Mark *window_id* SETTLED with the winning outcome (UP/DOWN)."""
        ref = time.time() if now is None else float(now)
        with self._lock:
            record = self._windows.get(window_id)
            if record is None:
                return
            record["status"] = "SETTLED"
            record["settled_outcome"] = str(outcome).upper()
            record["updated_at"] = ref
            mirrored = dict(record)
        if self.state is not None:
            self.state.upsert_window(mirrored)

    def restore_window(self, record: Dict[str, Any]) -> bool:
        """Re-register a persisted window row (boot recovery / restart).

        Accepts an ``engine_windows``-style dict (or any window record with
        the core identity fields). SETTLED verdicts re-enter as terminal;
        non-SETTLED rows get their lifecycle status recomputed against wall
        time so a window that expired while the process was down lands in
        EXPIRING (settlement worker resolves it from cached ticks within the
        grace period instead of sitting ACTIVE forever). Returns False for
        records lacking a slug-grammar id.

        Re-discovery of a live window later merges over this seed; nothing
        fabricated — only fields actually present in *record* are restored.
        """
        wid = str((record or {}).get("id") or "")
        match = SLUG_RE.match(wid)
        if match is None:
            return False
        if not plausible_slug_epoch(int(match.group(3)),
                                    TF_SECONDS[match.group(2)]):
            return False                     # junk-epoch ids are not windows
        try:
            start = float(record["window_start"])
            end = float(record["window_end"])
        except (KeyError, TypeError, ValueError):
            return False
        ref = time.time()
        with self._lock:
            existing = self._windows.get(wid)
            if existing is not None and existing.get("status") == "SETTLED":
                return False                    # terminal verdicts stay
            merged = dict(existing or {})
            merged.update({k: v for k, v in record.items() if v is not None})
            merged["id"] = wid
            merged["window_start"] = int(start)
            merged["window_end"] = int(end)
            if merged.get("status") != "SETTLED":
                merged["status"] = compute_status(start, end, ref)
                merged["updated_at"] = ref
            self._windows[wid] = merged
            mirrored = dict(merged)
        if self.state is not None:
            self.state.upsert_window(mirrored)
        return True

    # ------------------------------------------------------------ snapshots

    def windows_snapshot(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {wid: dict(rec) for wid, rec in self._windows.items()}

    def prune_settled(self, max_age_s: float, now: float) -> int:
        """Drop SETTLED windows that ended over *max_age_s* ago.

        In-place under one lock hold (no copy): the registry otherwise
        grows forever and every settlement scan deep-copies it. Only
        terminal SETTLED rows go — expired-but-unsettled rows (deferred
        settlement retries) are kept regardless of age, and the durable
        verdicts live in storage.
        """
        cutoff = float(now) - float(max_age_s)
        with self._lock:
            stale = [wid for wid, rec in self._windows.items()
                     if isinstance(rec, dict)
                     and rec.get("status") == "SETTLED"
                     and rec.get("window_end") is not None
                     and float(rec["window_end"]) < cutoff]
            for wid in stale:
                del self._windows[wid]
            return len(stale)

    def get_window(self, window_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            record = self._windows.get(window_id)
            return dict(record) if record is not None else None

    # --------------------------------------------------------------- cadence

    def next_poll_delay(self, now: Optional[float] = None) -> float:
        """Seconds to sleep before the next poll.

        ≤2 s base cadence, collapsing to ≤0.5 s within the final 30 s before
        the soonest unsettled window ends (rollover responsiveness).
        """
        ref = time.time() if now is None else float(now)
        with self._lock:
            ends = [rec["window_end"] for rec in self._windows.values()
                    if rec.get("status") != "SETTLED"]
        soonest = min(ends) if ends else None
        if soonest is not None and ref >= soonest - EXPIRING_FINAL_S:
            return max(0.01, min(self.poll_interval, FAST_POLL_S))
        # Base cadence honors poll_interval above the 2 s discovery floor
        # (default poll_interval == MAX_POLL_S keeps the old behavior).
        return max(0.01, max(float(MAX_POLL_S), float(self.poll_interval)))

    # ------------------------------------------------ worker (kill/revive seam)

    @property
    def loop_killed(self) -> bool:
        """True while the discovery loop is parked by the debug seam."""
        return self._killed.is_set()

    def kill_loop(self) -> None:
        """Sanctioned debug seam: park the discovery poller in place.

        The thread stays alive but stops polling (no gamma probes, no sweep,
        no rollover) until :meth:`revive_loop` — simulating a discovery
        outage for degradation tests without destroying the window registry.
        """
        logger.info("shortwindow.kill_loop: discovery poller disabled "
                    "via debug seam")
        self._killed.set()

    def revive_loop(self) -> None:
        """Counterpart to :meth:`kill_loop`; resumes polling in place."""
        logger.info("shortwindow.revive_loop: discovery poller resumed")
        self._killed.clear()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, name="shortwindow-poller", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            if self._killed.is_set():
                # parked by the debug seam: wake periodically so stop()
                # stays responsive; no polls, no rollover, registry frozen.
                self._stop_event.wait(0.2)
                continue
            started = time.monotonic()
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001 — worker must never die
                logger.exception("shortwindow poll cycle failed: %s", exc)
            elapsed = time.monotonic() - started
            delay = max(0.0, self.next_poll_delay() - elapsed)
            self._stop_event.wait(delay)
