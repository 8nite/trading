"""Fail-closed MiroFish advisor for Polymarket PAPER directional micro-bets.

The advisor consumes immutable ``polymarket-mirofish/v1`` forecast artifacts.
SQLite is touched only at boot or authenticated ingest; strategy ticks read the
latest validated artifact from memory. Any malformed, stale, expired,
low-confidence, future-dated, or live-mode artifact leaves the baseline alone.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from engine.config import config
from engine.storage import AdvisorArtifactConflict

SCHEMA_VERSION = "polymarket-mirofish/v1"
HORIZON = "4h"
HORIZON_SECONDS = 4 * 60 * 60

_TOP_KEYS = frozenset({
    "schema_version", "run_id", "horizon", "as_of", "generated_at",
    "expires_at", "seed_sha256", "simulation_id", "rounds", "actions",
    "forecasts",
})
_FORECAST_KEYS = frozenset({"BTC", "ETH"})
_PROBABILITY_KEYS = frozenset({"p_up", "confidence"})
_SEED_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_FALSE_FLAGS = frozenset({"0", "", "false", "no", "off"})


class ArtifactValidationError(ValueError):
    """The payload is not a strict polymarket-mirofish/v1 artifact."""


def _exact_object(value: Any, keys: frozenset[str], name: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise ArtifactValidationError(f"{name} must be an object")
    actual = set(value)
    if actual != keys:
        missing = sorted(keys - actual, key=str)
        unknown = sorted(actual - keys, key=str)
        raise ArtifactValidationError(
            f"{name} fields mismatch (missing={missing}, unknown={unknown})")
    return value


def _bounded_string(value: Any, name: str, maximum: int = 128) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ArtifactValidationError(f"{name} must be a non-empty string")
    if value != value.strip():
        raise ArtifactValidationError(f"{name} must not have surrounding whitespace")
    return value


def _integer(value: Any, name: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ArtifactValidationError(
            f"{name} must be an integer in [{minimum}, {maximum}]")
    return value


def _probability(value: Any, name: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(float(value)):
        raise ArtifactValidationError(f"{name} must be a finite number")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ArtifactValidationError(f"{name} must be in [0, 1]")
    return number


def _timestamp(value: Any, name: str) -> float:
    if not isinstance(value, str) or not value:
        raise ArtifactValidationError(f"{name} must be a timezone-aware ISO-8601 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ArtifactValidationError(
            f"{name} must be a timezone-aware ISO-8601 string") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ArtifactValidationError(
            f"{name} must be a timezone-aware ISO-8601 string")
    return parsed.timestamp()


def validate_artifact(payload: Any, now: Optional[float] = None) -> Dict[str, Any]:
    """Return a normalized strict v1 artifact or raise ArtifactValidationError.

    Exact allowlists reject execution-shaped and unknown fields. ``now`` is
    supplied by ingest to reject future/expired new artifacts; boot validation
    deliberately omits it so expired history still has sanitized status.
    """
    source = _exact_object(payload, _TOP_KEYS, "artifact")
    if source["schema_version"] != SCHEMA_VERSION:
        raise ArtifactValidationError("unsupported schema_version")
    if source["horizon"] != HORIZON:
        raise ArtifactValidationError("horizon must be '4h'")

    run_id = _bounded_string(source["run_id"], "run_id")
    simulation_id = _bounded_string(source["simulation_id"], "simulation_id")
    seed_sha256 = _bounded_string(source["seed_sha256"], "seed_sha256", 64)
    if not _SEED_SHA256_RE.fullmatch(seed_sha256):
        raise ArtifactValidationError("seed_sha256 must be 64 lowercase hex characters")
    rounds = _integer(source["rounds"], "rounds", 1, 100_000)
    actions = _integer(source["actions"], "actions", 0, 10_000_000)

    forecasts = _exact_object(source["forecasts"], _FORECAST_KEYS, "forecasts")
    normalized_forecasts: Dict[str, Dict[str, float]] = {}
    for asset in ("BTC", "ETH"):
        forecast = _exact_object(
            forecasts[asset], _PROBABILITY_KEYS, f"forecasts.{asset}")
        normalized_forecasts[asset] = {
            "p_up": _probability(forecast["p_up"], f"forecasts.{asset}.p_up"),
            "confidence": _probability(
                forecast["confidence"], f"forecasts.{asset}.confidence"),
        }

    as_of_s = _timestamp(source["as_of"], "as_of")
    generated_s = _timestamp(source["generated_at"], "generated_at")
    expires_s = _timestamp(source["expires_at"], "expires_at")
    if generated_s < as_of_s:
        raise ArtifactValidationError("generated_at must be at or after as_of")
    if generated_s >= expires_s:
        raise ArtifactValidationError("generated_at must be before expires_at")
    if not math.isclose(expires_s - as_of_s, HORIZON_SECONDS,
                        rel_tol=0.0, abs_tol=0.000001):
        raise ArtifactValidationError("expires_at must be exactly 4h after as_of")
    if now is not None:
        current = float(now)
        if generated_s > current + 5.0:
            raise ArtifactValidationError("generated_at is in the future")
        if expires_s <= current:
            raise ArtifactValidationError("artifact has expired")

    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "horizon": HORIZON,
        "as_of": source["as_of"],
        "generated_at": source["generated_at"],
        "expires_at": source["expires_at"],
        "seed_sha256": seed_sha256,
        "simulation_id": simulation_id,
        "rounds": rounds,
        "actions": actions,
        "forecasts": normalized_forecasts,
    }


def artifact_sha256(artifact: Dict[str, Any]) -> str:
    canonical = json.dumps(artifact, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in _FALSE_FLAGS


def _live_guard() -> bool:
    if any(_truthy(value) for value in (
        getattr(config, "ENGINE_MIROFISH_ALLOW_LIVE", False),
        os.environ.get("ENGINE_MIROFISH_ALLOW_LIVE", "0"),
    )):
        return False
    # live_exec.py reads these flags from env; check both its live view and
    # the boot snapshot so no timing/config drift can leave the advisor armed.
    return any(_truthy(value) for value in (
        getattr(config, "ENGINE_LIVE_TRADING_ENABLED", False),
        getattr(config, "ENGINE_LIVE_AUTO_PILOT", False),
        os.environ.get("ENGINE_LIVE_TRADING_ENABLED", "0"),
        os.environ.get("ENGINE_LIVE_AUTO_PILOT", "0"),
    ))


def _finite_config(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid {name}") from exc
    if not math.isfinite(number):
        raise ValueError(f"invalid {name}")
    return number


class AdvisorSource:
    """In-memory latest artifact with durable authenticated ingest."""

    _COUNTERS = (
        "loaded", "stored", "replays", "conflicts", "invalid", "errors",
        "evaluations", "active", "expired", "stale", "future",
        "low_confidence", "decisions", "add", "suppress", "flip",
        "downsize", "no_upsize", "unchanged", "stand_down",
    )

    def __init__(self, repo, clock=None) -> None:
        self.repo = repo
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._latest: Optional[Dict[str, Any]] = None
        self._load_error: Optional[str] = None
        self._counters = {name: 0 for name in self._COUNTERS}
        self.load_latest()

    def _count(self, name: str) -> None:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + 1

    def load_latest(self) -> Optional[Dict[str, Any]]:
        """Boot-only SQLite read; malformed history fails neutral."""
        try:
            row = self.repo.latest_advisor_artifact()
            artifact = (validate_artifact(json.loads(row["payload_json"]))
                        if row is not None else None)
        except Exception as exc:  # noqa: BLE001 — advisor must never break boot
            with self._lock:
                self._load_error = type(exc).__name__
                self._latest = None
            return None
        with self._lock:
            self._latest = artifact
            self._load_error = None
            if artifact is not None:
                self._counters["loaded"] += 1
        return copy.deepcopy(artifact)

    def ingest(self, payload: Any, now: Optional[float] = None) -> Dict[str, Any]:
        """Persist first, then swap memory only if the stored row is latest."""
        current = self._clock() if now is None else float(now)
        try:
            artifact = validate_artifact(payload)
        except ArtifactValidationError:
            self._count("invalid")
            raise

        # Replay/conflict is an identity property, not a freshness property:
        # an identical delayed retry remains a replay even after expiry.
        try:
            existing = self.repo.advisor_artifact(artifact["run_id"])
            if existing is not None:
                if existing["payload_sha256"] != artifact_sha256(artifact):
                    self._count("conflicts")
                    raise AdvisorArtifactConflict(
                        "advisor artifact run_id conflicts with stored content")
                row = self.repo.latest_advisor_artifact()
                latest = (validate_artifact(json.loads(row["payload_json"]))
                          if row is not None else None)
                is_latest = (latest is not None
                             and latest["run_id"] == artifact["run_id"])
                with self._lock:
                    if is_latest:
                        self._latest = latest
                    self._counters["replays"] += 1
                return {"result": "replay", "run_id": artifact["run_id"],
                        "latest": is_latest}
            artifact = validate_artifact(artifact, now=current)
        except AdvisorArtifactConflict:
            raise
        except ArtifactValidationError:
            self._count("invalid")
            raise
        except Exception as exc:  # noqa: BLE001 — no memory swap without durability
            self._count("errors")
            raise RuntimeError("advisor artifact persistence failed") from exc

        try:
            result = self.repo.save_advisor_artifact(artifact)
            row = self.repo.latest_advisor_artifact()
            latest = (validate_artifact(json.loads(row["payload_json"]))
                      if row is not None else None)
        except AdvisorArtifactConflict:
            self._count("conflicts")
            raise
        except Exception as exc:  # noqa: BLE001 — no memory swap without durability
            self._count("errors")
            raise RuntimeError("advisor artifact persistence failed") from exc

        is_latest = latest is not None and latest["run_id"] == artifact["run_id"]
        with self._lock:
            if is_latest:
                self._latest = latest
            self._counters["stored" if result == "stored" else "replays"] += 1
        return {"result": result, "run_id": artifact["run_id"],
                "latest": is_latest}

    def mode(self) -> str:
        configured = str(getattr(config, "ENGINE_MIROFISH_MODE", "off")).lower()
        if configured not in ("off", "shadow", "apply"):
            return "off"
        if _live_guard():
            return "off"
        return configured

    def _freshness(self, artifact: Optional[Dict[str, Any]],
                   now: float) -> str:
        if artifact is None:
            return "MISSING"
        try:
            generated = _timestamp(artifact["generated_at"], "generated_at")
            expires = _timestamp(artifact["expires_at"], "expires_at")
            max_age = _finite_config(config.ENGINE_MIROFISH_MAX_AGE_S,
                                     "ENGINE_MIROFISH_MAX_AGE_S")
            if max_age <= 0:
                return "INVALID_CONFIG"
        except (KeyError, TypeError, ValueError, ArtifactValidationError):
            return "INVALID_CONFIG"
        if generated > now:
            return "FUTURE"
        if expires <= now:
            return "EXPIRED"
        if now - generated > max_age:
            return "STALE"
        return "ACTIVE"

    def advise(self, asset: str, baseline_p_up: float,
               now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Return a bounded confidence blend, or None for neutral baseline."""
        self._count("evaluations")
        mode = self.mode()
        if mode == "off":
            return None
        try:
            baseline = float(baseline_p_up)
            if not math.isfinite(baseline) or not 0.0 <= baseline <= 1.0:
                raise ValueError("invalid baseline")
            symbol = str(asset).upper()
            if symbol not in _FORECAST_KEYS:
                raise ValueError("unsupported asset")
            current = self._clock() if now is None else float(now)
            if not math.isfinite(current):
                raise ValueError("invalid clock")
            with self._lock:
                artifact = copy.deepcopy(self._latest)
            freshness = self._freshness(artifact, current)
            if freshness != "ACTIVE":
                self._count(freshness.lower())
                return None
            forecast = artifact["forecasts"][symbol]
            min_confidence = _finite_config(
                config.ENGINE_MIROFISH_MIN_CONFIDENCE,
                "ENGINE_MIROFISH_MIN_CONFIDENCE")
            max_delta_cents = _finite_config(
                config.ENGINE_MIROFISH_MAX_DELTA_CENTS,
                "ENGINE_MIROFISH_MAX_DELTA_CENTS")
            if not 0.0 <= min_confidence <= 1.0 or max_delta_cents < 0.0:
                raise ValueError("invalid advisor config")
            if forecast["confidence"] < min_confidence:
                self._count("low_confidence")
                return None
            max_delta = max_delta_cents / 100.0
            delta = max(-max_delta, min(
                max_delta, forecast["confidence"]
                * (forecast["p_up"] - baseline)))
            adjusted = max(0.0, min(1.0, baseline + delta))
            self._count("active")
            if adjusted != baseline:
                self._count("decisions")
            return {
                "mode": mode,
                "run_id": artifact["run_id"],
                "seed_sha256": artifact["seed_sha256"],
                "simulation_id": artifact["simulation_id"],
                "forecast_p_up": forecast["p_up"],
                "confidence": forecast["confidence"],
                "baseline_p_up": baseline,
                "adjusted_p_up": adjusted,
                "delta_cents": (adjusted - baseline) * 100.0,
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            self._count("errors")
            return None

    def record_decision(self, decision: str) -> None:
        key = decision if decision in self._counters else "stand_down"
        self._count(key)

    def status(self, now: Optional[float] = None) -> Dict[str, Any]:
        """Sanitized mode/counters/latest metadata; never includes the token."""
        current = self._clock() if now is None else float(now)
        with self._lock:
            artifact = copy.deepcopy(self._latest)
            counters = dict(self._counters)
            load_error = self._load_error
        latest = None
        if artifact is not None:
            generated = _timestamp(artifact["generated_at"], "generated_at")
            expires = _timestamp(artifact["expires_at"], "expires_at")
            latest = {
                "schema_version": artifact["schema_version"],
                "run_id": artifact["run_id"],
                "horizon": artifact["horizon"],
                "as_of": artifact["as_of"],
                "generated_at": artifact["generated_at"],
                "expires_at": artifact["expires_at"],
                "seed_sha256": artifact["seed_sha256"],
                "simulation_id": artifact["simulation_id"],
                "rounds": artifact["rounds"],
                "actions": artifact["actions"],
                "forecasts": copy.deepcopy(artifact["forecasts"]),
                "state": self._freshness(artifact, current),
                "age_s": round(max(0.0, current - generated), 3),
                "expires_in_s": round(expires - current, 3),
            }
        live_guard = _live_guard()
        return {
            "configured_mode": str(
                getattr(config, "ENGINE_MIROFISH_MODE", "off")).lower(),
            "effective_mode": self.mode(),
            "live_guard": live_guard,
            "max_age_s": getattr(config, "ENGINE_MIROFISH_MAX_AGE_S", None),
            "max_delta_cents": getattr(
                config, "ENGINE_MIROFISH_MAX_DELTA_CENTS", None),
            "min_confidence": getattr(
                config, "ENGINE_MIROFISH_MIN_CONFIDENCE", None),
            "counters": counters,
            "latest": latest,
            "load_error": load_error,
        }


__all__ = [
    "AdvisorArtifactConflict",
    "AdvisorSource",
    "ArtifactValidationError",
    "HORIZON",
    "HORIZON_SECONDS",
    "SCHEMA_VERSION",
    "artifact_sha256",
    "validate_artifact",
]
