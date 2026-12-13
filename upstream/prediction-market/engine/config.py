"""Central configuration for the trading engine (architecture §2.7).

Every tunable is an environment variable read **once at boot** into a frozen
:class:`Config` snapshot. Runtime overrides happen only through the sanctioned
debug hook ``POST /api/engine/debug/set-config {key, value}`` (available when
the app is booted with ``ENGINE_DEBUG=1``), which mutates the live snapshot.

Bare-alias key map for set-config
---------------------------------
The debug hook accepts keys in two forms:

* full env names:  ``ENGINE_EDGE_THRESHOLD_CENTS``, ``ENGINE_REQUOTE_CENTS`` ...
* bare aliases (env name minus the ``ENGINE_`` prefix): ``EDGE_THRESHOLD_CENTS``,
  ``REQUOTE_CENTS`` ...

Two legacy spellings also map onto canonical keys:

======================  =====================================
bare alias              canonical ENGINE_* key
======================  =====================================
``DEPOSIT_USD``         ``ENGINE_PAPER_DEPOSIT_USD``
``TICK_MS``             ``ENGINE_TICK_MS``
``DB_PATH``             ``ENGINE_DB_PATH``
``FEE_RATE``            ``ENGINE_FEE_RATE``
``MAX_GROSS_USD``       ``ENGINE_MAX_GROSS_USD``
``MAX_RESIDUAL_PCT``    ``ENGINE_MAX_RESIDUAL_PCT``
``REQUOTE_CENTS``       ``ENGINE_REQUOTE_CENTS``
``RISK_DRAWDOWN_TRIGGER``  ``ENGINE_RISK_DRAWDOWN_TRIGGER``
``MAX_ORDER_RATE_PER_TICK``  ``ENGINE_MAX_ORDER_RATE_PER_TICK``
``MAX_SINGLE_ORDER_SHARES``  ``ENGINE_MAX_SINGLE_ORDER_SHARES``
...                     every other ``ENGINE_<NAME>`` accepts bare ``<NAME>``
======================  =====================================

Undocumented keys resolve to ``None`` and are rejected by the API layer (400).
"""

from __future__ import annotations

import math
import os

# ---------------------------------------------------------------------------
# Bare-alias resolution table.
# Maps alias -> canonical ENGINE_* key. Full names pass through unchanged;
# unknown keys return None from resolve_config_key().
# ---------------------------------------------------------------------------
BARE_ALIAS_TO_KEY = {
    # documented tunables (bare form == env name without ENGINE_ prefix);
    # full ENGINE_* names also map onto themselves for uniform lookup
    "PAPER_DEPOSIT_USD": "ENGINE_PAPER_DEPOSIT_USD",
    "DEPOSIT_USD": "ENGINE_PAPER_DEPOSIT_USD",
    "TICK_MS": "ENGINE_TICK_MS",
    "EDGE_THRESHOLD_CENTS": "ENGINE_EDGE_THRESHOLD_CENTS",
    "RISK_DRAWDOWN_TRIGGER": "ENGINE_RISK_DRAWDOWN_TRIGGER",
    "MAX_GROSS_USD": "ENGINE_MAX_GROSS_USD",
    "MAX_RESIDUAL_PCT": "ENGINE_MAX_RESIDUAL_PCT",
    "FEE_RATE": "ENGINE_FEE_RATE",
    "REQUOTE_CENTS": "ENGINE_REQUOTE_CENTS",
    "DB_PATH": "ENGINE_DB_PATH",
    # runaway-quote-loop guards (fix-self-crossing-quote-loop): per-(tick,
    # window) submission cap and single-order share cap, both enforced in
    # PaperBroker.submit with REJECT tape events.
    "MAX_ORDER_RATE_PER_TICK": "ENGINE_MAX_ORDER_RATE_PER_TICK",
    "MAX_SINGLE_ORDER_SHARES": "ENGINE_MAX_SINGLE_ORDER_SHARES",
    # maker quoting paused by default until the Phase-2 rebuild proves itself
    "ENABLE_MAKER": "ENGINE_ENABLE_MAKER",
    # taker discipline: max taker buys per window + no new takers near expiry
    "MAX_TAKER_PER_WINDOW": "ENGINE_MAX_TAKER_PER_WINDOW",
    "TAKER_CUTOFF_S": "ENGINE_TAKER_CUTOFF_S",
    # taker entry price ceiling: live bands above 60c ran negative
    "TAKER_MAX_PRICE_CENTS": "ENGINE_TAKER_MAX_PRICE_CENTS",
    # taker entry price floor: post-TWAP-parity longshot bands (<45c) bleed
    "TAKER_MIN_PRICE_CENTS": "ENGINE_TAKER_MIN_PRICE_CENTS",
    "BOOK_MAX_AGE_S": "ENGINE_BOOK_MAX_AGE_S",
    # Dec-12 attribution: model fair is overconfident vs market mid (gross
    # edge ~0 in 45-61c, claimed 10-30c edges anti-predict). Shrinkage keeps
    # only this fraction of |fair - mid| before the edge gate.
    "FAIR_SHRINK_K": "ENGINE_FAIR_SHRINK_K",
    # No taker entries in the first fraction of a window (open-print noise:
    # spot_distance ~0 at open, early entries were the gross-negative bucket).
    "TAKER_MIN_ELAPSED_FRAC": "ENGINE_TAKER_MIN_ELAPSED_FRAC",
    "PAPER_MIRROR_LIVE": "ENGINE_PAPER_MIRROR_LIVE",
    # MiroFish paper advisor (ingest token deliberately excluded)
    "MIROFISH_MODE": "ENGINE_MIROFISH_MODE",
    "MIROFISH_MAX_AGE_S": "ENGINE_MIROFISH_MAX_AGE_S",
    "MIROFISH_MAX_DELTA_CENTS": "ENGINE_MIROFISH_MAX_DELTA_CENTS",
    "MIROFISH_MIN_CONFIDENCE": "ENGINE_MIROFISH_MIN_CONFIDENCE",
}
# Full-name pass-through entries (key -> itself).
BARE_ALIAS_TO_KEY.update({k: k for k in (
    "ENGINE_PAPER_DEPOSIT_USD", "ENGINE_TICK_MS", "ENGINE_EDGE_THRESHOLD_CENTS",
    "ENGINE_RISK_DRAWDOWN_TRIGGER",     "ENGINE_MAX_GROSS_USD",
    "ENGINE_MAX_RESIDUAL_PCT", "ENGINE_FEE_RATE", "ENGINE_REQUOTE_CENTS",
    "ENGINE_DB_PATH", "ENGINE_MAX_ORDER_RATE_PER_TICK",
    "ENGINE_MAX_SINGLE_ORDER_SHARES", "ENGINE_ENABLE_MAKER",
    "ENGINE_MAX_TAKER_PER_WINDOW", "ENGINE_TAKER_CUTOFF_S",
    "ENGINE_TAKER_MAX_PRICE_CENTS", "ENGINE_TAKER_MIN_PRICE_CENTS",
    "ENGINE_BOOK_MAX_AGE_S", "ENGINE_FAIR_SHRINK_K", "ENGINE_TAKER_MIN_ELAPSED_FRAC",
    "ENGINE_PAPER_MIRROR_LIVE", "ENGINE_MIROFISH_MODE", "ENGINE_MIROFISH_MAX_AGE_S",
    "ENGINE_MIROFISH_MAX_DELTA_CENTS", "ENGINE_MIROFISH_MIN_CONFIDENCE")})

# Every tunable documented in this docstring / architecture.md §2.7.
DOCUMENTED_KEYS = tuple(sorted(set(BARE_ALIAS_TO_KEY.values())))


def _env(name, default):
    v = os.environ.get(name)
    return default if v is None or v == "" else v


def _env_flag(name, default="0"):
    return str(_env(name, default)).strip().lower() not in (
        "0", "", "false", "no", "off")


#: Minimum spacing between outbound CLOB POST /books calls (seconds).
#: Enforcement is NON-BLOCKING: a caller arriving sooner is paced out
#: (skipped, negative-cache-style) instead of sleeping inside the strategy
#: tick — the old RateLimiter(0.5) slept ~2 s inside every fetch and was the
#: single largest contributor to the ~44 s/tick steady-state measurement.
CLOB_MIN_INTERVAL_S = float(_env("ENGINE_CLOB_MIN_INTERVAL_S", 0.9))

#: Soft WAL size threshold (bytes) for idle checkpointing. The persistence
#: writer probes the sidecar file periodically; past this threshold it runs
#: ``PRAGMA wal_checkpoint(TRUNCATE)`` so a continuously-writing app keeps
#: the WAL bounded (<500 MB contract) instead of growing until disk pressure
#: stalls HTTP responses (round-1: 12.4 GB in ~2.5 h).
WAL_CHECKPOINT_BYTES = int(_env("ENGINE_WAL_CHECKPOINT_BYTES",
                                128 * 1024 * 1024))


def resolve_config_key(key):
    """Return the canonical ``ENGINE_*`` key for *key*, or None if undocumented."""
    if not isinstance(key, str) or not key:
        return None
    if key in DOCUMENTED_KEYS:
        return key
    return BARE_ALIAS_TO_KEY.get(key)


class Config:
    """Immutable boot-time snapshot of all engine tunables."""

    def __init__(self):
        self.ENGINE_PAPER_DEPOSIT_USD = float(
            _env("PAPER_DEPOSIT_USD", _env("ENGINE_PAPER_DEPOSIT_USD", 8600.0)))
        self.ENGINE_TICK_MS = int(_env("ENGINE_TICK_MS", 1000))
        self.ENGINE_EDGE_THRESHOLD_CENTS = int(_env("ENGINE_EDGE_THRESHOLD_CENTS", 10))
        self.ENGINE_RISK_DRAWDOWN_TRIGGER = float(
            _env("ENGINE_RISK_DRAWDOWN_TRIGGER", 0.8))
        self.ENGINE_MAX_GROSS_USD = float(_env("ENGINE_MAX_GROSS_USD", 50000.0))
        self.ENGINE_MAX_RESIDUAL_PCT = float(_env("ENGINE_MAX_RESIDUAL_PCT", 0.39))
        self.ENGINE_FEE_RATE = float(_env("ENGINE_FEE_RATE", 1.0))
        self.ENGINE_REQUOTE_CENTS = int(_env("ENGINE_REQUOTE_CENTS", 2))
        # Runaway-loop guards (fix-self-crossing-quote-loop): the round-4
        # incident escalated self-fills 75 → 16430 shares in ~20 s because a
        # maker requote-on-fill feedback loop kept placing crossed own pairs.
        # The broker enforces hard ceilings on top of the strategy fix:
        #   * ENGINE_MAX_SINGLE_ORDER_SHARES — no single order above this
        #     many shares (REJECT tape event);
        #   * ENGINE_MAX_ORDER_RATE_PER_TICK — no more than this many
        #     submissions per (strategy tick, window) between match()
        #     boundaries (REJECT tape event).
        self.ENGINE_MAX_ORDER_RATE_PER_TICK = int(
            _env("ENGINE_MAX_ORDER_RATE_PER_TICK", 10))
        self.ENGINE_MAX_SINGLE_ORDER_SHARES = int(
            _env("ENGINE_MAX_SINGLE_ORDER_SHARES", 500))
        # Maker quoting paused until the Phase-2 skew/cancel rebuild proves
        # itself (live maker fills hit 39% — adversely selected). Set
        # ENGINE_ENABLE_MAKER=1 to re-enable.
        self.ENGINE_ENABLE_MAKER = _env(
            "ENGINE_ENABLE_MAKER", "0") not in ("0", "", "false", "False")
        # Taker discipline: live takers fired ~76 fills/window (chasing);
        # cap buys per window and stop opening into expiry noise.
        # Cap raised 5 → 8: per-fill EV keeps rising through buy #5 as
        # entries average down (live +$0.29 → +$0.41/fill).
        self.ENGINE_MAX_TAKER_PER_WINDOW = int(
            _env("ENGINE_MAX_TAKER_PER_WINDOW", 8))
        self.ENGINE_TAKER_CUTOFF_S = float(_env("ENGINE_TAKER_CUTOFF_S", 30.0))
        # Taker entry price ceiling in cents: live 60-90c bands ran net
        # negative while every band <=60c was positive.
        self.ENGINE_TAKER_MAX_PRICE_CENTS = int(
            _env("ENGINE_TAKER_MAX_PRICE_CENTS", 60))
        # Taker entry price floor in cents. Post-v4.57 (honest TWAP + Gamma
        # settlement) realized EV/share rises monotonically with entry price:
        # 10-19c -9.9c, 20-29c -6.3c, 30-39c -1.8c, 45-49c +2.6c. Longshot
        # takers are systematically overpaid. 0 keeps legacy behavior.
        self.ENGINE_TAKER_MIN_PRICE_CENTS = int(
            _env("ENGINE_TAKER_MIN_PRICE_CENTS", 0))
        # Fair shrinkage toward the book mid for taker candidates (1.0 =
        # legacy raw fair). Dec-12 scored sample: win% ~= price in every
        # 45-61c band (gross edge ~0) while claimed edges >=10c fired —
        # the disagreement is overconfidence, so only K of it counts.
        self.ENGINE_FAIR_SHRINK_K = float(_env("ENGINE_FAIR_SHRINK_K", 1.0))
        # Minimum elapsed fraction of the window before a taker may enter
        # (0 = legacy no gate). Dec-12: first-10% entries gross -0.96c/sh.
        self.ENGINE_TAKER_MIN_ELAPSED_FRAC = float(
            _env("ENGINE_TAKER_MIN_ELAPSED_FRAC", 0.0))
        # Real fills need fresh quotes. Production CLOB books carry a local
        # received_ts; older/injected books without it keep legacy behavior.
        self.ENGINE_BOOK_MAX_AGE_S = float(
            _env("ENGINE_BOOK_MAX_AGE_S", 2.0))
        # Live Polygon execution-cost feed (engine.gas.GasOracle): public
        # RPC + Binance ticker, no keys. Per-order gas currently ~$0.02-0.18;
        # the fallback overpays slightly when the oracle is unreachable so
        # paper fills never silently cost nothing.
        self.ENGINE_GAS_POLL_S = float(_env("ENGINE_GAS_POLL_S", 60.0))
        self.ENGINE_GAS_PER_ORDER = int(_env("ENGINE_GAS_PER_ORDER", 140000))
        self.ENGINE_GAS_FALLBACK_USD = float(
            _env("ENGINE_GAS_FALLBACK_USD", 0.10))
        self.ENGINE_GAS_RPC_URLS = str(_env(
            "ENGINE_GAS_RPC_URLS",
            "https://polygon-rpc.com,"
            "https://polygon-bor-rpc.publicnode.com"))
        self.ENGINE_DB_PATH = str(_env("ENGINE_DB_PATH", "polymarket.db"))
        # internal (not part of the sanctioned set-config surface)
        self.ENGINE_TAPE_MAX_EVENTS = int(_env("ENGINE_TAPE_MAX_EVENTS", 500))
        self.ENGINE_DEBUG = _env("ENGINE_DEBUG", "0") not in ("0", "", "false", "False")
        # internal (single-owner ledger discipline, VAL-ENG-020 round 2):
        # set ENGINE_DISABLE_OWNERSHIP=1 to restore pre-guard write behavior
        # wholesale (documented ops escape hatch — use only when you know
        # exactly one engine process is running).
        self.ENGINE_DISABLE_OWNERSHIP = _env(
            "ENGINE_DISABLE_OWNERSHIP", "0") not in ("0", "", "false",
                                                     "False")
        # internal performance tunables (VAL-ENG-022 round 2): env-read once
        # here so tests/ops can override like any other boot knob, but never
        # exposed through the sanctioned set-config trading surface.
        self.ENGINE_CLOB_MIN_INTERVAL_S = float(CLOB_MIN_INTERVAL_S)
        self.ENGINE_WAL_CHECKPOINT_BYTES = int(WAL_CHECKPOINT_BYTES)
        # Internal live guard read by the paper advisor. Like the other live
        # arming knobs, this is deliberately outside the set-config surface.
        self.ENGINE_LIVE_TRADING_ENABLED = _env_flag(
            "ENGINE_LIVE_TRADING_ENABLED", "0")
        # Gate 3 live-trading knobs (phase 1: build/sign only, send refuses).
        # Deliberately NOT in BARE_ALIAS_TO_KEY: live arming must never
        # happen through the runtime set-config surface — only via explicit
        # boot env plus the two-step approval in engine/live_exec.py.
        # Boot-only/internal parity, fee-realism, and R1/R4 safety knobs
        # (never exposed through DOCUMENTED_KEYS / set-config surface).
        self.ENGINE_FEE_MODEL = str(
            _env("ENGINE_FEE_MODEL", "legacy")).strip().lower()
        self.ENGINE_GAMMA_SETTLE_WAIT_S = float(
            _env("ENGINE_GAMMA_SETTLE_WAIT_S", 300.0))
        self.ENGINE_DB_RETENTION_DAYS = float(
            _env("ENGINE_DB_RETENTION_DAYS", 14.0))
        self.ENGINE_LIVE_PARITY_MODE = _env_flag(
            "ENGINE_LIVE_PARITY_MODE", "0")
        self.ENGINE_MIROFISH_ALLOW_LIVE = _env_flag(
            "ENGINE_MIROFISH_ALLOW_LIVE", "0")
        self.ENGINE_LIVE_MAX_OPEN_WINDOWS = int(
            _env("ENGINE_LIVE_MAX_OPEN_WINDOWS", 1))
        self.ENGINE_LIVE_MAX_WINDOW_USD = float(
            _env("ENGINE_LIVE_MAX_WINDOW_USD", 200.0))
        self.ENGINE_LIVE_MAX_DAILY_BETS = int(
            _env("ENGINE_LIVE_MAX_DAILY_BETS", 0))
        self.ENGINE_LIVE_MAX_LOSS_USD = float(
            _env("ENGINE_LIVE_MAX_LOSS_USD", 0.0))
        self.ENGINE_LIVE_EQUITY_FLOOR_USD = float(
            _env("ENGINE_LIVE_EQUITY_FLOOR_USD", 0.0))
        self.ENGINE_TWAP_BENCHMARK_MODE = _env(
            "ENGINE_TWAP_BENCHMARK_MODE", "0") not in (
            "0", "", "false", "False")
        self.ENGINE_TWAP_BASIS_DEADZONE_BPS = float(
            _env("ENGINE_TWAP_BASIS_DEADZONE_BPS", 2.0))
        self.ENGINE_LIVE_CLOB_HOST = str(_env(
            "ENGINE_LIVE_CLOB_HOST", "https://clob.polymarket.com"))
        self.ENGINE_LIVE_CHAIN_ID = int(_env("ENGINE_LIVE_CHAIN_ID", 137))
        # EIP-712 signer flavor: 3 = deposit wallet (POLY_1271 + ERC-7739,
        # the ONLY mode the post-migration venue accepts — EOA direct
        # trading closed for post-May-2026 wallets, proven live 2026-10-24).
        # 0 = plain EOA (dead on current venue), 1 = Magic/email proxy,
        # 2 = Gnosis Safe. Funder (maker) is the deposit wallet address
        # from the key file; the EOA key remains the controlling signer.
        self.ENGINE_LIVE_SIGNATURE_TYPE = int(
            _env("ENGINE_LIVE_SIGNATURE_TYPE", 3))
        # Path to the mounted key JSON (never env-inline, never git). Empty
        # means no live credentials: client construction refuses.
        self.ENGINE_LIVE_KEY_PATH = str(_env("ENGINE_LIVE_KEY_PATH", ""))
        # Pilot risk envelope (separate from paper defaults by design).
        # Venue minimum order is 5 shares (orderMinSize=5 on 5m markets —
        # a 1-share pilot cannot post; Gate-4 1-share language superseded,
        # operator review noted in checklist). $200 gross on a $300
        # bankroll, takers capped per window and under 40c, $100/day live
        # notional halt. Scale-ups are explicit reviews, never drift.
        self.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES = int(
            _env("ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 5))
        self.ENGINE_LIVE_MAX_GROSS_USD = float(
            _env("ENGINE_LIVE_MAX_GROSS_USD", 200.0))
        self.ENGINE_LIVE_TAKER_MAX_PRICE_CENTS = int(
            _env("ENGINE_LIVE_TAKER_MAX_PRICE_CENTS", 40))
        self.ENGINE_LIVE_MAX_TAKER_PER_WINDOW = int(
            _env("ENGINE_LIVE_MAX_TAKER_PER_WINDOW", 2))
        self.ENGINE_LIVE_DAILY_NOTIONAL_CAP_USD = float(
            _env("ENGINE_LIVE_DAILY_NOTIONAL_CAP_USD", 100.0))
        # GTD order time-to-live and arm-then-confirm window (seconds).
        self.ENGINE_LIVE_ORDER_TTL_S = int(
            _env("ENGINE_LIVE_ORDER_TTL_S", 120))
        self.ENGINE_LIVE_ARM_TTL_S = int(_env("ENGINE_LIVE_ARM_TTL_S", 60))
        # Phase-2 send discipline: no new live position this close to
        # expiry; monitor poll cadence for resting (GTD) orders.
        self.ENGINE_LIVE_TAKER_CUTOFF_S = float(
            _env("ENGINE_LIVE_TAKER_CUTOFF_S", 60.0))
        self.ENGINE_LIVE_MONITOR_POLL_S = float(
            _env("ENGINE_LIVE_MONITOR_POLL_S", 2.0))
        # Gate 5 auto-pilot (operator directive 2026-10-24): per-order
        # human approval is dropped — the engine fires bounded live orders
        # itself on the paper-intent path. ALL of these must hold or no
        # auto order fires (fail closed); the manual arm->confirm->send
        # path is unchanged. No human ack is needed to CONTINUE; only a
        # halt (recon mismatch or operator) stops the loop.
        self.ENGINE_LIVE_AUTO_PILOT = _env(
            "ENGINE_LIVE_AUTO_PILOT", "0") not in (
            "0", "", "false", "False")
        # Live window 08:00-18:00 ET (paper runs 24/7, live does not).
        self.ENGINE_LIVE_PILOT_START_ET = int(
            _env("ENGINE_LIVE_PILOT_START_ET", 8))
        self.ENGINE_LIVE_PILOT_END_ET = int(
            _env("ENGINE_LIVE_PILOT_END_ET", 18))
        # Venue min-notional floor ($1 marketable BUY, proven live):
        # auto orders need size*price above this (21c floor at 5sh).
        self.ENGINE_LIVE_MIN_NOTIONAL_USD = float(
            _env("ENGINE_LIVE_MIN_NOTIONAL_USD", 1.0))
        # One-live-window-at-a-time slot: held from send until
        # window_end + this many minutes (durable table, survives restarts).
        self.ENGINE_LIVE_SLOT_HOLD_MIN = int(
            _env("ENGINE_LIVE_SLOT_HOLD_MIN", 30))
        # Async watching: Telegram on every auto outcome + recon alerts.
        # Empty = alerts off (logged, loop still runs).
        self.ENGINE_TELEGRAM_BOT_TOKEN = str(
            _env("ENGINE_TELEGRAM_BOT_TOKEN", ""))
        self.ENGINE_TELEGRAM_CHAT_ID = str(
            _env("ENGINE_TELEGRAM_CHAT_ID", ""))
        # Paper-mirror-live shadow lane: record what live WOULD have done
        # on every paper TAKER (no orders, no keys, counts + funnel only;
        # P&L via scripts/mirror_live.py Gamma pass). Default off.
        self.ENGINE_PAPER_MIRROR_LIVE = _env(
            "ENGINE_PAPER_MIRROR_LIVE", "0") not in (
            "0", "", "false", "False")
        # MiroFish PAPER advisor: off by default; shadow records the
        # counterfactual while apply may adjust directional micro-bets only.
        # The ingest token is internal and NEVER appears in DOCUMENTED_KEYS,
        # as_dict(), status payloads, or the runtime set-config surface.
        self.ENGINE_MIROFISH_MODE = str(
            _env("ENGINE_MIROFISH_MODE", "off")).strip().lower()
        self.ENGINE_MIROFISH_MAX_AGE_S = 16200.0
        self.ENGINE_MIROFISH_MAX_DELTA_CENTS = 3.0
        self.ENGINE_MIROFISH_MIN_CONFIDENCE = 0.2
        for _name, _default, _minimum, _maximum in (
                ("ENGINE_MIROFISH_MAX_AGE_S", 16200.0, 0.0, 86400.0),
                ("ENGINE_MIROFISH_MAX_DELTA_CENTS", 3.0, 0.0, 100.0),
                ("ENGINE_MIROFISH_MIN_CONFIDENCE", 0.2, 0.0, 1.0)):
            try:
                _value = float(_env(_name, _default))
                if not math.isfinite(_value) or not _minimum <= _value <= _maximum:
                    raise ValueError
            except (TypeError, ValueError):
                _value = _default
            setattr(self, _name, _value)
        self.ENGINE_MIROFISH_INGEST_TOKEN = str(
            _env("ENGINE_MIROFISH_INGEST_TOKEN", ""))

    def as_dict(self):
        """Public view of all documented tunables (for /api/engine/state etc.)."""
        return {k: getattr(self, k) for k in DOCUMENTED_KEYS}

    def get(self, key, default=None):
        return getattr(self, key, default)

    def set_value(self, key, value):
        """Runtime override of one canonical ENGINE_* key (debug surface).

        Raises KeyError for undocumented keys; TypeError/ValueError propagate
        when the raw string cannot be coerced to the field's type.
        """
        canon = resolve_config_key(key)
        if canon is None:
            raise KeyError(f"undocumented config key: {key!r}")
        current = getattr(self, canon)
        if isinstance(current, bool):
            if isinstance(value, str):
                # bool("false") is True — parse safety flags honestly
                parsed = value.strip().lower() not in (
                    "0", "", "false", "no", "off")
            else:
                parsed = bool(value)
        elif isinstance(current, int):
            parsed = int(float(value))
        elif isinstance(current, float):
            parsed = float(value)
            if not math.isfinite(parsed):
                raise ValueError(f"{canon} must be finite")
        else:
            parsed = str(value)

        if canon == "ENGINE_MIROFISH_MODE":
            parsed = str(parsed).strip().lower()
            if parsed not in ("off", "shadow", "apply"):
                raise ValueError("ENGINE_MIROFISH_MODE must be off|shadow|apply")
        elif canon == "ENGINE_BOOK_MAX_AGE_S":
            if parsed <= 0:
                raise ValueError("ENGINE_BOOK_MAX_AGE_S must be > 0")
        elif canon == "ENGINE_MIROFISH_MAX_AGE_S":
            if parsed <= 0:
                raise ValueError("ENGINE_MIROFISH_MAX_AGE_S must be > 0")
        elif canon == "ENGINE_MIROFISH_MAX_DELTA_CENTS":
            if not 0 <= parsed <= 100:
                raise ValueError("ENGINE_MIROFISH_MAX_DELTA_CENTS must be in [0, 100]")
        elif canon == "ENGINE_MIROFISH_MIN_CONFIDENCE":
            if not 0 <= parsed <= 1:
                raise ValueError("ENGINE_MIROFISH_MIN_CONFIDENCE must be in [0, 1]")
        setattr(self, canon, parsed)

    def __getattr__(self, name):
        """Allow reading any documented tunable under either spelling.

        ``cfg.PAPER_DEPOSIT_USD`` and ``cfg.ENGINE_PAPER_DEPOSIT_USD`` refer to
        the same value; only canonical ``ENGINE_*`` attributes are stored.
        """
        alt = name[7:] if name.startswith("ENGINE_") else "ENGINE_" + name
        if alt in self.__dict__:
            return self.__dict__[alt]
        raise AttributeError(name)


# Boot-time singleton snapshot. All engine modules read this object instead of
# calling os.environ directly, guaranteeing "read once at boot" semantics.
config = Config()
