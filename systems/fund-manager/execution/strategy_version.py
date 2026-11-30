"""Strategy Versioning & Deployment Pipeline

Inspired by FinceptTerminal's DeploymentRunner pattern:
- Strategies are versioned artifacts, not in-line code changes
- Each version records all tunable parameters + backtest results
- Supports rollback to any prior version
- Persists to MongoDB strategies collection

This replaces the current approach of modifying risk.py and engine.py
directly with no version tracking.

Usage:
    from execution.strategy_version import StrategyVersion, deploy_version

    # Create a new version
    v = StrategyVersion(
        version="v1.5",
        description="Increased stop multiplier to 4x for monthly holds",
        params={"ATR_STOP_MULTIPLIER": 4.0, "BUY_THRESHOLD": 0.35},
        backtest_sharpe=1.23,
    )
    deploy_version(v)

    # Rollback
    rollback_to("v1.4")

    # List versions
    versions = list_versions()
"""

import os
import sys
import logging
import hashlib
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.mongo import get_collection
from db.log_setup import get_logger

log = get_logger(__name__)

# MongoDB collection for strategy versions
STRATEGY_COLLECTION = "strategy_versions"

# Current strategy version (loaded from MongoDB on init, or defaults)
CURRENT_VERSION = None


@dataclass
class StrategyVersion:
    """A single versioned strategy configuration.

    All tunable parameters are explicitly listed — nothing is implicit.
    This is the source of truth for what a strategy version contains.
    """
    version: str
    description: str = ""
    created_at: str = ""

    # Signal weights
    weight_news: float = 0.20
    weight_technical: float = 0.30
    weight_fundamental: float = 0.50

    # Decision thresholds
    buy_threshold: float = 0.35
    strong_buy_threshold: float = 0.70
    sell_threshold: float = -0.35

    # Position sizing
    risk_per_trade: float = 0.025
    atr_stop_multiplier: float = 4.0
    atr_target_multiplier: float = 6.0
    max_position_pct: float = 0.05

    # Risk limits
    max_portfolio_heat: float = 0.10
    daily_loss_limit: float = 0.05
    stop_loss_threshold: float = -0.12
    vix_high_threshold: float = 30.0

    # Execution
    max_positions: int = 8
    min_hold_days: int = 30
    min_days_between_entries: int = 21

    # Backtest validation
    backtest_sharpe: Optional[float] = None
    backtest_cagr: Optional[float] = None
    backtest_maxdd: Optional[float] = None
    backtest_win_rate: Optional[float] = None
    backtest_trades: Optional[int] = None
    backtest_date: str = ""

    # Metadata
    deployed: bool = False
    deployed_at: str = ""
    parent_version: str = ""  # Version this was derived from
    changes: list[str] = field(default_factory=list)  # Human-readable change log
    checksum: str = ""  # SHA256 of params for integrity

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now(timezone.utc).isoformat()
        if not self.checksum:
            self.checksum = self._compute_checksum()

    def _compute_checksum(self) -> str:
        """Compute a deterministic hash of all tunable parameters."""
        params_str = (
            f"{self.weight_news}:{self.weight_technical}:{self.weight_fundamental}:"
            f"{self.buy_threshold}:{self.strong_buy_threshold}:{self.sell_threshold}:"
            f"{self.risk_per_trade}:{self.atr_stop_multiplier}:{self.atr_target_multiplier}:"
            f"{self.max_position_pct}:{self.max_portfolio_heat}:{self.daily_loss_limit}:"
            f"{self.stop_loss_threshold}:{self.vix_high_threshold}:"
            f"{self.max_positions}:{self.min_hold_days}:{self.min_days_between_entries}"
        )
        return hashlib.sha256(params_str.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        """Convert to MongoDB document."""
        return asdict(self)

    def to_env_overrides(self) -> dict:
        """Generate the .env overrides for this version."""
        return {
            "WEIGHT_NEWS": str(self.weight_news),
            "WEIGHT_TECHNICAL": str(self.weight_technical),
            "WEIGHT_FUNDAMENTAL": str(self.weight_fundamental),
            "RISK_PER_TRADE": str(self.risk_per_trade),
            "MAX_PORTFOLIO_HEAT": str(self.max_portfolio_heat),
            "DAILY_LOSS_LIMIT": str(self.daily_loss_limit),
            "VIX_HIGH_THRESHOLD": str(self.vix_high_threshold),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StrategyVersion":
        """Create from MongoDB document."""
        return cls(**{k: v for k, v in data.items() if k != "_id"})


# ---------------------------------------------------------------------------
# Version management
# ---------------------------------------------------------------------------

def deploy_version(version: StrategyVersion) -> bool:
    """Deploy a strategy version (sets it as active)."""
    try:
        col = get_collection(STRATEGY_COLLECTION)
        # Invalidate cache
        global CURRENT_VERSION
        CURRENT_VERSION = None

        # Mark version as deployed
        version.deployed = True
        version.deployed_at = datetime.now(timezone.utc).isoformat()
        version_dict = version.to_dict()

        # Upsert the version
        col.replace_one(
            {"version": version.version},
            version_dict,
            upsert=True,
        )

        # Mark this version as active
        col.replace_one(
            {"version": "__active__"},
            {"version": "__active__", "active_version": version.version},
            upsert=True,
        )

        log.info(f"Deployed strategy version {version.version} (checksum={version.checksum[:12]})")
        return True
    except Exception as e:
        log.error(f"Failed to deploy version {version.version}: {e}")
        return False


def rollback_to(version_tag: str) -> bool:
    """Rollback to a previously deployed version.

    Args:
        version_tag: Version string to rollback to (e.g., "v1.4")

    Returns:
        True if rollback successful
    """
    try:
        col = get_collection(STRATEGY_COLLECTION)
        target = col.find_one({"version": version_tag})

        if not target:
            log.error(f"Cannot rollback: version {version_tag} not found")
            return False

        version = StrategyVersion.from_dict(target)
        version.deployed = True
        version.deployed_at = datetime.now(timezone.utc).isoformat()
        version.description = f"ROLLBACK to {version_tag}: {version.description}"

        return deploy_version(version)

    except Exception as e:
        log.error(f"Rollback to {version_tag} failed: {e}")
        return False


def list_versions(limit: int = 20) -> list[dict]:
    """List all strategy versions, newest first.

    Returns:
        List of version dicts (excluding internal markers)
    """
    try:
        col = get_collection(STRATEGY_COLLECTION)
        versions = list(
            col.find(
                {"version": {"$ne": "__active__"}},
                {"_id": 0},
            )
            .sort("deployed_at", -1)
            .limit(limit)
        )
        return versions
    except Exception as e:
        log.error(f"Failed to list versions: {e}")
        return []


def get_active_version(force_refresh: bool = False) -> Optional[StrategyVersion]:
    """Get the currently active/deployed strategy version.

    Set `force_refresh=True` to bypass the in-memory cache. Callers should
    not normally need this — `deploy_version()` invalidates the cache
    automatically.
    """
    global CURRENT_VERSION
    if not force_refresh and CURRENT_VERSION is not None:
        return CURRENT_VERSION
    CURRENT_VERSION = None  # clear stale cache

    try:
        col = get_collection(STRATEGY_COLLECTION)
        doc = col.find_one({"version": "__active__"})
        if doc:
            active_tag = doc.get("active_version")
            if active_tag:
                active_doc = col.find_one({"version": active_tag})
                if active_doc:
                    CURRENT_VERSION = StrategyVersion.from_dict(active_doc)
                    return CURRENT_VERSION

        # No version found — return default
        log.info("No deployed strategy version found — using code defaults")
        return None

    except Exception as e:
        log.warning(f"Could not load active strategy version: {e}")
        return None

    except Exception as e:
        log.warning(f"Could not load active strategy version: {e}")
        return None


def create_default_version() -> StrategyVersion:
    """Create the default strategy version from current code constants.

    This snapshots the current .env and code values as a baseline version.
    """
    import signals.engine as engine_mod
    import execution.orders as orders_mod
    import execution.risk as risk_mod

    v = StrategyVersion(
        version="v1.0-default",
        description="Default strategy baseline (snapshot from code constants)",
        weight_news=engine_mod.WEIGHT_NEWS,
        weight_technical=engine_mod.WEIGHT_TECH,
        weight_fundamental=engine_mod.WEIGHT_FUND,
        risk_per_trade=get_live_risk_per_trade(),
        atr_stop_multiplier=orders_mod.ATR_STOP_MULTIPLIER,
        atr_target_multiplier=orders_mod.ATR_TARGET_MULTIPLIER,
        max_portfolio_heat=get_live_max_portfolio_heat(),
        daily_loss_limit=get_live_daily_loss_limit(),
        stop_loss_threshold=risk_mod.STOP_LOSS_THRESHOLD,
        vix_high_threshold=get_live_vix_threshold(),
        changes=["Initial baseline snapshot"],
    )
    return v


# ---------------------------------------------------------------------------
# Version comparison
# ---------------------------------------------------------------------------

def diff_versions(v1: str, v2: str) -> dict:
    """Show the parameter differences between two versions.

    Args:
        v1, v2: Version tags to compare

    Returns:
        Dict of parameter -> {old, new, delta}
    """
    col = get_collection(STRATEGY_COLLECTION)
    doc1 = col.find_one({"version": v1})
    doc2 = col.find_one({"version": v2})

    if not doc1 or not doc2:
        return {"error": "One or both versions not found"}

    ver1 = StrategyVersion.from_dict(doc1)
    ver2 = StrategyVersion.from_dict(doc2)

    # Parameters to compare
    params = [
        "weight_news", "weight_technical", "weight_fundamental",
        "buy_threshold", "strong_buy_threshold", "sell_threshold",
        "risk_per_trade", "atr_stop_multiplier", "atr_target_multiplier",
        "max_position_pct", "max_portfolio_heat", "daily_loss_limit",
        "stop_loss_threshold", "vix_high_threshold",
        "max_positions", "min_hold_days", "min_days_between_entries",
    ]

    diffs = {}
    for param in params:
        old_val = getattr(ver1, param, None)
        new_val = getattr(ver2, param, None)
        if old_val != new_val:
            diffs[param] = {
                "from": old_val,
                "to": new_val,
                "delta": round(new_val - old_val, 4) if isinstance(old_val, (int, float)) else "changed",
            }

    return {
        "v1": v1,
        "v2": v2,
        "differences": diffs,
        "count": len(diffs),
    }


# ---------------------------------------------------------------------------
# Bootstrap: create default version on first import
# ---------------------------------------------------------------------------

def _bootstrap():
    """Create default strategy version if none exists."""
    try:
        col = get_collection(STRATEGY_COLLECTION)
        if col.count_documents({}) == 0:
            v = create_default_version()
            deploy_version(v)
            log.info(f"Bootstrapped strategy versioning with {v.version}")
    except Exception as e:
        log.debug(f"Strategy versioning bootstrap skipped: {e}")


# Run bootstrap on module import
try:
    _bootstrap()
except Exception:
    pass  # Silent if MongoDB not available


# ── Live param accessors ──────────────────────────────────────────────
#
# These are what `risk.py`, `orders.py`, and the signal engine should call
# instead of reading `os.getenv()` directly. The lookup order is:
#   1. env var (highest priority — operators can override without MongoDB)
#   2. active strategy version from MongoDB
#   3. code default (last-resort fallback)
#
# This makes `deploy_version()` actually change behavior, and gives the
# operator an escape hatch via env without touching the database.


def _live_param(env_var: str, version_attr: str, default: float) -> float:
    """Resolve a single parameter through the 3-tier lookup."""
    # 1) env var
    env_val = os.environ.get(env_var)
    if env_val is not None:
        try:
            return float(env_val)
        except ValueError:
            log.warning(f"Bad env value for {env_var}={env_val!r}, ignoring")
    # 2) active version
    v = get_active_version()
    if v is not None:
        try:
            return float(getattr(v, version_attr))
        except (AttributeError, TypeError):
            pass
    # 3) default
    return float(default)


def get_live_risk_per_trade() -> float:
    return _live_param("RISK_PER_TRADE", "risk_per_trade", 0.025)


def get_live_atr_stop_multiplier() -> float:
    return _live_param("ATR_STOP_MULTIPLIER", "atr_stop_multiplier", 4.0)


def get_live_atr_target_multiplier() -> float:
    return _live_param("ATR_TARGET_MULTIPLIER", "atr_target_multiplier", 6.0)


def get_live_max_position_pct() -> float:
    return _live_param("MAX_POSITION_PCT", "max_position_pct", 0.05)


def get_live_max_portfolio_heat() -> float:
    return _live_param("MAX_PORTFOLIO_HEAT", "max_portfolio_heat", 0.10)


def get_live_daily_loss_limit() -> float:
    return _live_param("DAILY_LOSS_LIMIT", "daily_loss_limit", 0.05)


def get_live_vix_threshold() -> float:
    return _live_param("VIX_HIGH_THRESHOLD", "vix_high_threshold", 30.0)


def get_live_max_positions() -> int:
    return int(_live_param("MAX_POSITIONS", "max_positions", 8))


def get_live_core_params() -> dict:
    """Core-sleeve params: public env > active strategy version > default.

    Raw (unvalidated) values — domain validation and degradation live in
    execution/core_sleeve.resolve_core_params (VAL-CORE-002).
    """
    return {
        "target_pct": _live_param("CORE_TARGET_PCT", "core_target_pct", 0.60),
        "min_pct": _live_param("CORE_MIN_PCT", "core_min_pct", 0.50),
        "max_lev": _live_param("CORE_MAX_LEV", "core_max_lev", 1.35),
        "ma_days": _live_param("CORE_REGIME_MA_DAYS", "core_regime_ma_days", 200),
        "rv_cap": _live_param("CORE_REGIME_RV_CAP", "core_regime_rv_cap", 0.20),
        "drift_band": _live_param("CORE_DRIFT_BAND", "core_drift_band", 0.05),
        "interval_days": _live_param("CORE_REBALANCE_INTERVAL_DAYS", "core_rebalance_interval_days", 21),
        "max_heat": _live_param("CORE_MAX_HEAT", "core_max_heat", 0.35),
    }


def live_params_summary() -> dict:
    """Return all live params as a dict (for /status, logging, etc.)."""
    return {
        "risk_per_trade": get_live_risk_per_trade(),
        "atr_stop_multiplier": get_live_atr_stop_multiplier(),
        "atr_target_multiplier": get_live_atr_target_multiplier(),
        "max_position_pct": get_live_max_position_pct(),
        "max_portfolio_heat": get_live_max_portfolio_heat(),
        "daily_loss_limit": get_live_daily_loss_limit(),
        "vix_threshold": get_live_vix_threshold(),
        "max_positions": get_live_max_positions(),
    }
