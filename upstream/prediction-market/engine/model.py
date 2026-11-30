"""Fair P(Up) model (architecture §2.2).

A single logistic blend over the normalized feature vector produced by
:mod:`engine.features`, with **documented constant weights** (module-level,
tunable, no learning in the hot path):

    logit = INTERCEPT + Σ  WEIGHTS[f] · z(f)
    P(Up) = sigmoid(logit)

Feature normalization ``z(f)`` maps each raw feature onto roughly [−1, 1]
through fixed scales; the weighted sum is then squashed by a soft cap so even
absurd inputs cannot saturate the sigmoid to exactly 0 or 1 (VAL-ENG-008:
P strictly inside the open unit interval for any inputs).

Monotone-plausibility guarantees (each proven by pytest in
``tests/test_features_model.py``, VAL-ENG-009):

* positive ``tick_velocity`` raises P(Up); strictly increasing in it;
* positive ``spot_distance`` (spot above strike) raises P(Up);
* time decay: as ``remaining_fraction`` shrinks, momentum evidence
  (velocity, book imbalance, tape flow) is attenuated toward the 50% prior
  — it can shrink conviction but never flip the sign of the lean. The
  ``spot_distance`` benchmark signal is NOT decayed: a persistent lead near
  expiry is stronger evidence, not weaker, and decaying it manufactured
  false value signals in unlikely outcomes;
* volatility enters only through the conviction-attenuation path and a small
  negative weight on the logit magnitude's input, widening uncertainty:
  higher stdev of returns → |P − prior| shrinks, direction unchanged.

Every call also emits ``confidence`` ∈ (0, 1] and per-feature dollar-value
``contributions`` (weight × normalized value) that sum with INTERCEPT to the
logit actually used — the Neural Shell viz reads exactly these.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, Optional

from engine.features import FEATURE_NAMES, MODEL_FEATURES

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Documented model constants — tunable, versioned here and nowhere else.
# ---------------------------------------------------------------------------
#: Normalization scales: raw feature ÷ scale ≈ unit-magnitude signal.
SCALES = {
    "tick_velocity": 400.0,        # $/min; ±$400/min ≈ full-scale signal
    "book_depth_imbalance": 1.0,   # already ∈ [−1, 1]
    "tape_flow": 1.0,              # already ∈ (−1, 1)
    "volatility_short": 0.002,     # log-return stdev; 0.2% ≈ typical 5m vol
    "spot_distance": 0.0015,       # 0.15% from strike ≈ full-scale signal
    "inventory_imbalance": 1.0,    # already ∈ [−1, 1]
}

#: Directional weights (documented, hand-tuned): velocity + depth imbalance +
#: tape churn + distance-from-benchmark push toward Up. Inventory imbalance
#: is weighted 0.0: the bot's own lean must not confirm its own signal
#: (live UP books hit 43% — momentum feedback amplified the wrong side).
WEIGHTS = {
    "tick_velocity": 0.90,
    "book_depth_imbalance": 0.35,
    "tape_flow": 0.25,
    "spot_distance": 1.20,
    "inventory_imbalance": 0.0,
}

#: Logit intercept at a neutral book (=0 ⇒ prior exactly 50%).
INTERCEPT = 0.0

#: Soft-cap ceiling for |raw logit| before squashing into the sigmoid; keeps
#: P strictly inside (0, 1) no matter how extreme features get.
LOGIT_CAP = 8.0

#: Time-decay half-life expressed as fraction of window remaining: directional
#: evidence is multiplied by ``remaining_fraction**TIME_DECAY_POW``.
TIME_DECAY_POW = 1.2

#: Volatility conviction damping: evidence × 1/(1 + vol/REF_VOL).
VOL_REF = 0.004


CONTRIBUTING_FEATURES = tuple(WEIGHTS)


def _finite(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and value not in (float("inf"),
                                                 float("-inf")))


def _sigmoid(x: float) -> float:
    """Numerically-stable logistic, clamped away from exactly 0/1."""
    if x >= 0.0:
        val = 1.0 / (1.0 + math.exp(-x))
    else:
        ex = math.exp(x)
        val = ex / (1.0 + ex)
    eps = 1e-9
    return min(1.0 - eps, max(eps, val))


def _normalize(name: str, raw: Any) -> float:
    """Raw feature → finite float roughly within [−1, 1] via fixed scale."""
    if not _finite(raw):
        return 0.0
    scale = SCALES.get(name, 1.0) or 1.0
    z = float(raw) / scale
    # hard clamp keeps pathological inputs from blowing up the logit
    return max(-4.0, min(4.0, z))


def fair_probability(features: Dict[str, Any]) -> tuple:
    """Fair P(Up) for one window.

    Parameters
    ----------
    features:
        Scalar view per :data:`engine.features.MODEL_FEATURES` plus
        ``remaining_fraction`` ∈ (0, 1] (time left / window length). Missing
        entries are treated as neutral zeros; ``spot_distance=None``
        (null-strike degradation) contributes nothing instead of NaN.

    Returns
    -------
    ``(p_up, info)`` where *info* carries ``logit``, ``confidence`` and the
    per-feature ``contributions`` dict (weight × normalized value).
    """
    feats = features or {}
    remaining_fraction = feats.get("remaining_fraction")
    if not _finite(remaining_fraction):
        remaining_fraction = 1.0
    remaining_fraction = max(0.0, min(1.0, float(remaining_fraction)))
    volatility = feats.get("volatility_short")
    volatility = float(volatility) if _finite(volatility) else 0.0

    # Conviction attenuation: momentum evidence decays toward the prior
    # as expiry approaches, while the spot-vs-benchmark signal gains
    # certainty (less time for a reversal). Volatility damps both paths.
    decay = remaining_fraction ** TIME_DECAY_POW
    vol_damp = 1.0 / (1.0 + max(0.0, volatility) / VOL_REF)
    attenuation = decay * vol_damp
    # Spot certainty grows as the window runs out: a 15 bp lead with 10 s
    # left is near-decisive, not near-coinflip. Bounded 1x → 3x so a stale
    # print can never detonate the logit on its own.
    spot_boost = min(3.0, 1.0 / max(0.05, remaining_fraction) ** 0.5)
    spot_boost = max(1.0, spot_boost) if remaining_fraction < 1.0 else 1.0

    contributions: Dict[str, float] = {}
    raw_logit = INTERCEPT
    for name, weight in WEIGHTS.items():
        z = _normalize(name, feats.get(name))
        scale = vol_damp * spot_boost if name == "spot_distance" \
            else attenuation
        contrib = float(weight) * z * scale
        contributions[name] = round(contrib, 9)
        raw_logit += contrib

    capped = max(-LOGIT_CAP, min(LOGIT_CAP, raw_logit))
    p_up = _sigmoid(capped)

    # Confidence: how far the blend sits from the prior, reported in
    # (0, 1]. Decoupling from the decay multiplier keeps late certain
    # positions confident instead of pinning them near the 0.01 floor just
    # because little time remains. Volatility still shrinks confidence via
    # vol_damp on the raw logit.
    confidence = max(0.01, min(1.0, abs(raw_logit) / LOGIT_CAP))

    info = {
        "logit": round(capped, 9),
        "confidence": confidence,
        "contributions": contributions,
        "attenuation": attenuation,
    }
    return p_up, info


def scalar_features(feature_vector: Dict[str, Any],
                    window: Dict[str, Any],
                    now: float) -> Dict[str, Any]:
    """Flatten a composite feature vector into the model's scalar view."""
    csw = feature_vector.get("contract_set_windows") or {}
    remaining_s = csw.get("remaining_s")
    duration = max(1e-6, float(window.get("window_end", now))
                   - float(window.get("window_start", 0)))
    try:
        rem_frac = max(0.0, min(1.0, float(remaining_s) / duration))
    except (TypeError, ValueError):
        rem_frac = 1.0

    scalar = {
        "remaining_fraction": rem_frac,
    }
    for name in MODEL_FEATURES:
        value = feature_vector.get(name)
        scalar[name] = None if value is None else float(value)
    return scalar


def run_model(state, spot_feed=None, now: Optional[float] = None,
              feature_engine=None, window_id: Optional[str] = None,
              windows: Optional[Dict[str, Any]] = None) -> dict:
    """One model pass: features → P(Up) for every ACTIVE/EXPIRING window.

    Writes into EngineState.fair per window::

        {window_id, ts, features, p_up, confidence, contributions,
         history: [{ts, p_up}...]}

    ``history`` is capped (oldest trimmed) and is what proves P moves between
    observations across a session (VAL-ENG-008). When *feature_engine* is not
    supplied a transient :class:`engine.features.FeatureEngine` computes fresh
    vectors; pass a persistent one to keep tape_flow's between-tick memory.
    ``windows`` accepts one per-tick shared registry snapshot so the pass
    costs one windows/fair copy instead of one per window.
    """
    ref = time.time() if now is None else float(now)

    if feature_engine is None:
        from engine.features import FeatureEngine
        feature_engine = FeatureEngine(state, spot_feed=spot_feed)
    vectors = feature_engine.compute_once(now=ref, windows=windows)

    if windows is None:
        windows = state.live_windows_snapshot()
    prior_fairs = state.fair_blocks(list(vectors.keys()))
    out: Dict[str, Dict[str, Any]] = {}
    for wid, vec in sorted(vectors.items()):
        window = windows.get(wid)
        if window is None:
            continue
        if window_id is not None and wid != window_id:
            continue

        scalar = scalar_features(vec, window, ref)
        p_up, info = fair_probability(scalar)

        block = dict(prior_fairs.get(wid) or {})
        history = list(block.get("history") or [])
        history.append({"ts": ref, "p_up": p_up})
        del history[:-200]                       # cap chart history at 200

        block.update({
            "window_id": wid,
            "asset": window.get("asset"),
            "timeframe": window.get("timeframe"),
            "window_end": window.get("window_end"),
            "ts": ref,
            "features": vec,
            "scalar_features": scalar,
            "p_up": p_up,
            "confidence": info["confidence"],
            "contributions": info["contributions"],
            "logit": info["logit"],
            "history": history,
        })
        state.set_fair(wid, block)
        out[wid] = block
    return out
