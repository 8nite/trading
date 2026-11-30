"""Signal calibration — rank-transform, Platt scaling, rank-IC weights.

Architecture C1. Behind CALIBRATION_MODE env flag (default off). When off,
the legacy weighted blend in engine.py is preserved bit-for-bit (see
tests/test_calibration.py golden fixture).

Pipeline (CALIBRATION_MODE=on):
  1. Cross-sectional rank-transform of three factors (fund/news/tech) → [0,1]
  2. Calibrated weights from quarterly rank-IC recalibration (inverse-variance,
     constraints [0.1, 0.7])
  3. Weighted blend of rank-transformed scores → composite in [0,1]
  4. Platt scaling (logistic) composite → calibrated P(win)
  5. Decision thresholds re-expressed as P(win) values

Cold start: when labeled history < CALIBRATION_MIN_LABELS, the fit falls back
to uncalibrated (legacy) thresholds with skip-code INSUFFICIENT_LABELS — the
pipeline continues without crashing or fabricating probabilities.

Isotonic branch: selected only when label count > CALIBRATION_ISOTONIC_THRESHOLD
(default 1000); otherwise Platt (logistic) is used.

Pure functions (no Mongo/network in the core). Data is passed in. The fit
entry point reads labeled data from the backtest repo (read-only).
"""
from __future__ import annotations

import json
import os
import math
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from signals.calibration_score import score_predictions

log = logging.getLogger(__name__)

# ─── Config ─────────────────────────────────────────────────────────────
CALIBRATION_MODE = os.getenv("CALIBRATION_MODE", "off").lower() in ("1", "true", "yes", "on")

# Minimum labeled observations for a real fit; below this → cold-start fallback
CALIBRATION_MIN_LABELS = int(os.getenv("CALIBRATION_MIN_LABELS", "200"))
# Isotonic only if label count exceeds this threshold
CALIBRATION_ISOTONIC_THRESHOLD = int(os.getenv("CALIBRATION_ISOTONIC_THRESHOLD", "1000"))
# Rolling window for rank-IC (trading days)
CALIBRATION_RANKIC_WINDOW = int(os.getenv("CALIBRATION_RANKIC_WINDOW", "252"))
# Forward return horizon for rank-IC (trading days, 5-10 range)
CALIBRATION_FORWARD_RETURN_DAYS = int(os.getenv("CALIBRATION_FORWARD_RETURN_DAYS", "5"))
# Weight constraints after clip-and-renormalize
CALIBRATION_WEIGHT_MIN = float(os.getenv("CALIBRATION_WEIGHT_MIN", "0.1"))
CALIBRATION_WEIGHT_MAX = float(os.getenv("CALIBRATION_WEIGHT_MAX", "0.7"))

# Default P(win) decision thresholds (re-expressed from legacy composite bars)
# These are the calibrated equivalents of the legacy 0.70/0.35/-0.35/-0.70 bars.
# P(win) > 0.5 means more likely to win than lose → buy side.
DEFAULT_PWIN_THRESHOLDS = {
    "strong_buy": 0.65,
    "buy": 0.55,
    "sell": 0.45,
    "strong_sell": 0.35,
}

# Legacy weights (must match engine.py WEIGHT_NEWS/TECH/FUND)
LEGACY_WEIGHTS = {"news": 0.20, "tech": 0.30, "fund": 0.50}

# Factor names in canonical order
FACTORS = ("fund", "news", "tech")

# Artifact paths
_REPO_ROOT = Path(__file__).resolve().parent.parent
CALIBRATION_ARTIFACT_PATH = Path(
    os.getenv("CALIBRATION_ARTIFACT_PATH", str(_REPO_ROOT / "data" / "calibration.json"))
)
CALIBRATION_REPORT_DIR = Path(
    os.getenv("CALIBRATION_REPORT_DIR", str(_REPO_ROOT / "output" / "calibration"))
)

SKIP_CODE_INSUFFICIENT = "INSUFFICIENT_LABELS"


# ─── Rank transform ─────────────────────────────────────────────────────

def _rank_1d(values: np.ndarray) -> np.ndarray:
    """Rank values 1..n with average ranks for ties (Spearman convention)."""
    n = len(values)
    if n == 0:
        return np.array([])
    if n == 1:
        return np.array([1.0])
    order = np.argsort(values, kind="stable")
    ranks = np.empty(n, dtype=float)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0  # 1-based average rank
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1
    return ranks


def rank_transform(factor_scores: dict[str, list[float]]) -> dict[str, list[float]]:
    """Cross-sectional rank-transform each factor across candidates.

    Maps raw scores to [0, 1] via (rank - 1) / (n - 1), with average ranks
    for ties. An outlier value (e.g. 99.0) gets the same rank as 2.0 (both
    are the maximum), neutralizing outlier dominance.

    Args:
        factor_scores: {"fund": [...], "news": [...], "tech": [...]}
                       one entry per candidate, same length per factor.

    Returns:
        Same shape with rank-transformed values in [0, 1].
    """
    result: dict[str, list[float]] = {}
    for factor, scores in factor_scores.items():
        arr = np.array(scores, dtype=float)
        n = len(arr)
        if n == 0:
            result[factor] = []
            continue
        ranks = _rank_1d(arr)
        if n == 1:
            # Single candidate: neutral 0.5 (no cross-sectional info)
            result[factor] = [0.5]
        else:
            scaled = (ranks - 1.0) / (n - 1.0)
            result[factor] = scaled.tolist()
    return result


# ─── Spearman rank-IC ───────────────────────────────────────────────────

def spearman_rank_ic(factor_values: list[float], forward_returns: list[float]) -> float:
    """Spearman rank correlation between factor values and forward returns.

    Returns NaN if either series has zero variance or length < 2.
    """
    a = np.array(factor_values, dtype=float)
    b = np.array(forward_returns, dtype=float)
    n = min(len(a), len(b))
    if n < 2:
        return float("nan")
    a, b = a[:n], b[:n]
    if np.std(a) == 0 or np.std(b) == 0:
        return float("nan")
    ra = _rank_1d(a)
    rb = _rank_1d(b)
    # Pearson correlation on ranks
    ra_mean = ra.mean()
    rb_mean = rb.mean()
    num = np.sum((ra - ra_mean) * (rb - rb_mean))
    den = math.sqrt(np.sum((ra - ra_mean) ** 2) * np.sum((rb - rb_mean) ** 2))
    if den == 0:
        return float("nan")
    return float(num / den)


def rolling_rankic(
    factor_panel: dict[str, list[float]],
    forward_returns: list[float],
    window: int = 252,
) -> dict[str, list[float]]:
    """Rolling Spearman rank-IC per factor vs forward returns.

    Args:
        factor_panel: {"fund": [...], "news": [...], "tech": [...]} time series
        forward_returns: matching-length forward return series
        window: rolling window in observations (default 252 trading days)

    Returns:
        {"fund": [ic_t1, ic_t2, ...], ...} NaN for insufficient window
    """
    n = len(forward_returns)
    result: dict[str, list[float]] = {}
    for factor in FACTORS:
        fv = factor_panel.get(factor, [])
        ics: list[float] = []
        for i in range(n):
            start = max(0, i - window + 1)
            if i - start + 1 < max(20, window // 4):
                # Not enough data in window for a meaningful IC
                ics.append(float("nan"))
                continue
            ic = spearman_rank_ic(fv[start : i + 1], forward_returns[start : i + 1])
            ics.append(ic)
        result[factor] = ics
    return result


def inverse_variance_weights(ic_series: dict[str, list[float]]) -> dict[str, float]:
    """Inverse-variance weighting from IC series.

    weight_i = (1/var(IC_i)) / sum_j (1/var(IC_j))
    Lower-variance (more stable / stronger) factors get higher weight.
    """
    inv_vars: dict[str, float] = {}
    for factor in FACTORS:
        ics = np.array(ic_series.get(factor, []), dtype=float)
        ics = ics[~np.isnan(ics)]
        if len(ics) < 2:
            inv_vars[factor] = 0.0
            continue
        var = float(np.var(ics, ddof=1))
        if var == 0:
            inv_vars[factor] = 0.0
        else:
            inv_vars[factor] = 1.0 / var
    total = sum(inv_vars.values())
    if total == 0:
        # All zero variance → equal weights
        return {f: 1.0 / len(FACTORS) for f in FACTORS}
    return {f: inv_vars.get(f, 0.0) / total for f in FACTORS}


def constrain_weights(
    weights: dict[str, float],
    lo: float = CALIBRATION_WEIGHT_MIN,
    hi: float = CALIBRATION_WEIGHT_MAX,
    max_iter: int = 500,
) -> dict[str, float]:
    """Clip each weight to [lo, hi], then renormalize to sum to 1.0.

    Documented clip-and-renormalize mapping. Iterates clip → renormalize
    until all weights satisfy [lo, hi] and sum to 1.0 (projection onto the
    simplex with box constraints — converges for feasible constraint sets).
    """
    w = {f: float(weights.get(f, 1.0 / len(FACTORS))) for f in FACTORS}
    for _ in range(max_iter):
        clipped = {f: max(lo, min(hi, w[f])) for f in FACTORS}
        total = sum(clipped.values())
        if total == 0:
            return {f: 1.0 / len(FACTORS) for f in FACTORS}
        w = {f: clipped[f] / total for f in FACTORS}
        if all(lo - 1e-9 <= w[f] <= hi + 1e-9 for f in FACTORS):
            break
    # Final clip to guarantee strict bounds (renormalize may leave float dust)
    w = {f: max(lo, min(hi, w[f])) for f in FACTORS}
    return w


def compute_rankic_weights(
    factor_panel: dict[str, list[float]],
    forward_returns: list[float],
    window: int = CALIBRATION_RANKIC_WINDOW,
    lo: float = CALIBRATION_WEIGHT_MIN,
    hi: float = CALIBRATION_WEIGHT_MAX,
) -> dict[str, float]:
    """Full rank-IC weight recalibration pipeline.

    Rolling 252d Spearman rank-IC → inverse-variance weighting → clip [0.1, 0.7]
    → renormalize to sum 1.0.
    """
    ic_series = rolling_rankic(factor_panel, forward_returns, window=window)
    raw_weights = inverse_variance_weights(ic_series)
    return constrain_weights(raw_weights, lo=lo, hi=hi)


# ─── Platt scaling (logistic regression) ────────────────────────────────

def fit_platt(composite_scores: np.ndarray, labels: np.ndarray) -> dict[str, Any]:
    """Fit Platt scaling: logistic regression P(win|composite) = sigmoid(a*x + b).

    Uses Newton-Raphson (IRLS) — no sklearn dependency. Returns fit params +
    calibration curve (predicted P(win) vs observed win rate, binned).
    """
    x = np.array(composite_scores, dtype=float)
    y = np.array(labels, dtype=float)
    n = len(x)
    if n < 2:
        return {"method": "platt", "a": 0.0, "b": 0.0, "n_labels": n, "curve": []}

    # Initialize: a=0, b=log(p/(1-p)) where p is the base win rate
    p = max(min(y.mean(), 0.999), 0.001)
    a, b = 0.0, math.log(p / (1 - p))

    # IRLS (Newton-Raphson) for logistic regression — max 100 iterations
    for _ in range(100):
        z = a * x + b
        # Clamp z to avoid overflow
        z = np.clip(z, -30, 30)
        mu = 1.0 / (1.0 + np.exp(-z))
        # Gradient
        grad = np.array([np.sum((y - mu) * x), np.sum(y - mu)])
        # Hessian
        s = mu * (1 - mu) + 1e-12
        H = np.array([
            [np.sum(s * x * x), np.sum(s * x)],
            [np.sum(s * x), np.sum(s)],
        ])
        try:
            delta = np.linalg.solve(H + 1e-8 * np.eye(2), grad)
        except np.linalg.LinAlgError:
            break
        a += delta[0]
        b += delta[1]
        if np.max(np.abs(delta)) < 1e-8:
            break

    curve = _calibration_curve(a * x + b, y)
    return {
        "method": "platt",
        "a": float(a),
        "b": float(b),
        "n_labels": n,
        "curve": curve,
    }


def platt_predict(composite: float, params: dict) -> float:
    """P(win) = sigmoid(a * composite + b)."""
    a = params.get("a", 0.0)
    b = params.get("b", 0.0)
    z = a * composite + b
    z = max(-30, min(30, z))
    return float(1.0 / (1.0 + math.exp(-z)))


# ─── Isotonic regression (PAVA) ─────────────────────────────────────────

def fit_isotonic(composite_scores: np.ndarray, labels: np.ndarray) -> dict[str, Any]:
    """Fit isotonic regression via Pool Adjacent Violators (PAVA).

    No sklearn dependency. Returns step function (x, y) for interpolation.
    """
    x = np.array(composite_scores, dtype=float)
    y = np.array(labels, dtype=float)
    n = len(x)
    if n < 2:
        return {"method": "isotonic", "x": x.tolist(), "y": y.tolist(), "n_labels": n, "curve": []}

    # Sort by x
    order = np.argsort(x, kind="stable")
    xs = x[order]
    ys = y[order]

    # PAVA: enforce non-decreasing y
    blocks = [(xs[i], ys[i], 1) for i in range(n)]  # (cum_x, cum_y, count)
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][1] / blocks[i][2] > blocks[i + 1][1] / blocks[i + 1][2]:
            # Violation: merge blocks i and i+1
            cx = blocks[i][0] + blocks[i + 1][0]
            cy = blocks[i][1] + blocks[i + 1][1]
            cc = blocks[i][2] + blocks[i + 1][2]
            blocks[i] = (cx, cy, cc)
            del blocks[i + 1]
            if i > 0:
                i -= 1
        else:
            i += 1

    iso_x = [b[0] / b[2] for b in blocks]
    iso_y = [b[1] / b[2] for b in blocks]

    curve = _calibration_curve(np.interp(x, iso_x, iso_y), y, is_logit=False)
    return {
        "method": "isotonic",
        "x": iso_x,
        "y": iso_y,
        "n_labels": n,
        "curve": curve,
    }


def isotonic_predict(composite: float, params: dict) -> float:
    """Interpolate isotonic regression."""
    xs = params.get("x", [])
    ys = params.get("y", [])
    if not xs or not ys:
        return 0.5
    return float(np.interp(composite, xs, ys))


# ─── Calibration curve ───────────────────────────────────────────────────

def _calibration_curve(predicted_logit: np.ndarray, labels: np.ndarray, n_bins: int = 10, is_logit: bool = True) -> list[dict]:
    """Bin predicted probabilities and compute observed win rate per bin.

    predicted_logit: logit values (a*x+b) for Platt, or interpolated P(win)
    for isotonic (in which case ``is_logit`` MUST be False to avoid applying
    a sigmoid to values that are already probabilities — a double-sigmoid
    that distorts the isotonic calibration curve).
    """
    if len(predicted_logit) == 0:
        return []
    # For Platt, predicted_logit is the logit; convert to P(win) via sigmoid.
    # For isotonic, the values are already P(win) — skip the sigmoid.
    if is_logit:
        probs = 1.0 / (1.0 + np.exp(-np.clip(predicted_logit, -30, 30)))
    else:
        probs = np.clip(np.asarray(predicted_logit, dtype=float), 0.0, 1.0)
    labels = np.array(labels, dtype=float)
    n = len(probs)
    if n < 2:
        return [{"bin": 0, "pred_mean": float(probs[0]) if n else 0.5,
                 "observed": float(labels[0]) if n else 0.0, "count": n}]

    # Use quantile-based bins for robustness with skewed composites
    n_bins = min(n_bins, max(2, n))
    edges = np.linspace(0, 1, n_bins + 1)
    curve = []
    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        if i == n_bins - 1:
            mask = (probs >= lo) & (probs <= hi)
        else:
            mask = (probs >= lo) & (probs < hi)
        count = int(np.sum(mask))
        if count > 0:
            curve.append({
                "bin": i,
                "pred_mean": round(float(probs[mask].mean()), 4),
                "observed": round(float(labels[mask].mean()), 4),
                "count": count,
            })
    return curve


# ─── Main fit entry point ───────────────────────────────────────────────

def fit_calibration(
    composite_scores: list[float],
    labels: list[int],
    min_labels: int = CALIBRATION_MIN_LABELS,
    isotonic_threshold: int = CALIBRATION_ISOTONIC_THRESHOLD,
) -> dict[str, Any]:
    """Fit calibration on labeled data.

    Returns a fit result dict:
      - Cold start (len(labels) < min_labels):
        {'skip_code': 'INSUFFICIENT_LABELS', 'n_labels': n, 'thresholds': legacy,
         'method': 'uncalibrated', 'weights': legacy_weights}
      - Platt (min_labels <= len(labels) <= isotonic_threshold):
        {'method': 'platt', 'a': ..., 'b': ..., 'n_labels': n,
         'thresholds': pwin_thresholds, 'weights': ..., 'curve': [...]}
      - Isotonic (len(labels) > isotonic_threshold):
        {'method': 'isotonic', 'x': ..., 'y': ..., 'n_labels': n,
         'thresholds': pwin_thresholds, 'weights': ..., 'curve': [...]}

    Thresholds are re-expressed as P(win) values. Weights default to legacy
    when no rank-IC data is provided (rank-IC is a separate recalibration step).
    """
    n = len(labels)
    result: dict[str, Any] = {
        "n_labels": n,
        "min_labels": min_labels,
        "isotonic_threshold": isotonic_threshold,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    if n < min_labels:
        # Cold start: uncalibrated fallback with skip-code
        result.update({
            "skip_code": SKIP_CODE_INSUFFICIENT,
            "method": "uncalibrated",
            "thresholds": DEFAULT_PWIN_THRESHOLDS,
            "weights": dict(LEGACY_WEIGHTS),
            "curve": [],
            "calibrated": False,
        })
        return result

    x = np.array(composite_scores, dtype=float)
    y = np.array(labels, dtype=int)

    if n > isotonic_threshold:
        fit = fit_isotonic(x, y)
    else:
        fit = fit_platt(x, y)

    result.update({
        "method": fit["method"],
        "a": fit.get("a"),
        "b": fit.get("b"),
        "isotonic_x": fit.get("x"),
        "isotonic_y": fit.get("y"),
        "curve": fit.get("curve", []),
        "thresholds": dict(DEFAULT_PWIN_THRESHOLDS),
        "weights": dict(LEGACY_WEIGHTS),  # overridden by rank-IC recalibration
        "calibrated": True,
    })
    return result


# ─── Report artifact ────────────────────────────────────────────────────

def generate_report(fit_result: dict, output_dir: Path | str | None = None) -> str:
    """Write calibration report artifact (JSON + Markdown).

    Returns the JSON artifact path.
    """
    if output_dir is None:
        output_dir = CALIBRATION_REPORT_DIR
    else:
        output_dir = Path(output_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    json_path = output_dir / f"calibration_report_{ts}.json"
    md_path = output_dir / f"calibration_report_{ts}.md"
    latest_json = output_dir / "calibration_report_latest.json"
    latest_md = output_dir / "calibration_report_latest.md"

    # JSON artifact
    with open(json_path, "w") as f:
        json.dump(fit_result, f, indent=2, default=str)
    with open(latest_json, "w") as f:
        json.dump(fit_result, f, indent=2, default=str)

    # Markdown report
    md = _render_report_md(fit_result)
    md_path.write_text(md)
    latest_md.write_text(md)

    log.info(f"calibration report written: {json_path}")
    return str(latest_json)


def _render_report_md(fit: dict) -> str:
    """Render a human-readable Markdown calibration report."""
    lines = [
        "# FM Signal Calibration Report",
        "",
        f"**Generated:** {fit.get('timestamp', 'N/A')}",
        f"**Method:** {fit.get('method', 'unknown')}",
        f"**Labels:** {fit.get('n_labels', 0)} (min: {fit.get('min_labels', '?')}, isotonic threshold: {fit.get('isotonic_threshold', '?')})",
        f"**Calibrated:** {fit.get('calibrated', False)}",
        "",
    ]

    if fit.get("skip_code"):
        lines += [
            f"## Cold Start — Skip Code: `{fit['skip_code']}`",
            "",
            "Labeled history is insufficient for a real calibration fit. "
            "Uncalibrated (legacy) thresholds are used. The pipeline continues "
            "without fabricating probabilities.",
            "",
        ]

    # Thresholds
    thresholds = fit.get("thresholds", {})
    lines += [
        "## Decision Thresholds (re-expressed as P(win))",
        "",
        "| Decision | P(win) threshold |",
        "|---|---|",
        f"| STRONG_BUY | >= {thresholds.get('strong_buy', '?')} |",
        f"| BUY | >= {thresholds.get('buy', '?')} |",
        f"| SELL | <= {thresholds.get('sell', '?')} |",
        f"| STRONG_SELL | <= {thresholds.get('strong_sell', '?')} |",
        "",
    ]

    # Weights
    weights = fit.get("weights", {})
    lines += [
        "## Factor Weights",
        "",
        "| Factor | Weight |",
        "|---|---|",
    ]
    for f in FACTORS:
        lines.append(f"| {f} | {weights.get(f, '?'):.4f} |")
    lines.append(f"| **sum** | **{sum(weights.get(f, 0) for f in FACTORS):.4f}** |")
    lines.append("")

    # Platt / isotonic params
    if fit.get("method") == "platt":
        lines += [
            "## Platt Scaling Parameters",
            "",
            f"P(win) = sigmoid(a * composite + b)",
            f"- a = {fit.get('a', 0):.6f}",
            f"- b = {fit.get('b', 0):.6f}",
            "",
        ]
    elif fit.get("method") == "isotonic":
        lines += [
            "## Isotonic Regression",
            "",
            f"Step function with {len(fit.get('isotonic_x', []))} segments.",
            "",
        ]

    # Calibration curve
    curve = fit.get("curve", [])
    if curve:
        lines += [
            "## Calibration Curve (predicted P(win) vs observed win rate)",
            "",
            "| Bin | Predicted P(win) | Observed win rate | Count |",
            "|---|---|---|---|",
        ]
        for c in curve:
            lines.append(f"| {c['bin']} | {c['pred_mean']:.4f} | {c['observed']:.4f} | {c['count']} |")
        lines.append("")

    return "\n".join(lines)


# ─── Artifact load/save ────────────────────────────────────────────────

def save_artifact(fit_result: dict, path: Path | str | None = None) -> str:
    """Save calibration artifact (weights, Platt params, thresholds) as JSON."""
    if path is None:
        path = CALIBRATION_ARTIFACT_PATH
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(fit_result, f, indent=2, default=str)
    return str(path)


def load_artifact(path: Path | str | None = None) -> dict | None:
    """Load calibration artifact. Returns None if missing or corrupt."""
    if path is None:
        path = CALIBRATION_ARTIFACT_PATH
    path = Path(path)
    if not path.exists():
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        log.warning(f"calibration artifact load failed: {e}")
        return None


# ─── Calibrated composite (used by engine) ─────────────────────────────

def calibrated_composite(
    rank_transformed: dict[str, float],
    weights: dict[str, float],
    fit: dict,
) -> tuple[float, float]:
    """Compute calibrated composite and P(win) from rank-transformed scores.

    Args:
        rank_transformed: {"fund": 0.7, "news": 0.3, "tech": 0.9} (per-candidate)
        weights: calibrated factor weights
        fit: calibration fit result (Platt or isotonic params)

    Returns:
        (composite, p_win) where composite is in [0, 1] and p_win in [0, 1].
    """
    composite = sum(
        rank_transformed.get(f, 0.5) * weights.get(f, 1.0 / len(FACTORS))
        for f in FACTORS
    )
    method = fit.get("method", "platt")
    if method == "isotonic":
        params = {"x": fit.get("isotonic_x", []), "y": fit.get("isotonic_y", [])}
        p_win = isotonic_predict(composite, params)
    elif method == "platt":
        params = {"a": fit.get("a", 0.0), "b": fit.get("b", 0.0)}
        p_win = platt_predict(composite, params)
    else:
        # Uncalibrated: composite IS the P(win) proxy (no Platt)
        p_win = composite
    return float(composite), float(p_win)


def calibrated_decision(p_win: float, thresholds: dict) -> str:
    """Decision based on calibrated P(win) thresholds."""
    if p_win >= thresholds.get("strong_buy", 0.65):
        return "STRONG_BUY"
    if p_win >= thresholds.get("buy", 0.55):
        return "BUY"
    if p_win <= thresholds.get("strong_sell", 0.35):
        return "STRONG_SELL"
    if p_win <= thresholds.get("sell", 0.45):
        return "SELL"
    return "HOLD"


def pwin_to_final_score(p_win: float) -> float:
    """Remap P(win) [0,1] to final_score [-1,1] for downstream compatibility.

    P(win) = 0.5 → 0.0 (neutral), P(win) = 1.0 → 1.0, P(win) = 0.0 → -1.0.
    """
    return round(2.0 * p_win - 1.0, 4)


# ─── Labeled data extraction (from backtest repo) ───────────────────────

def extract_labeled_data(
    mongo_uri: str = "mongodb://localhost:27118/",
    mongo_db: str = "algo_trading_backtest",
) -> list[dict]:
    """Extract labeled (composite, factor_scores, win/loss) from the backtest repo.

    Joins signals (with scores) to filled buy/sell order pairs by ticker +
    chronological order. Returns a list of labeled records.

    This is a read-only operation on the backtest repo — never touches live data.
    """
    from pymongo import MongoClient

    client = MongoClient(mongo_uri)
    db = client[mongo_db]
    sig_col = db["signals"]
    ord_col = db["orders"]

    # Get all filled orders sorted by ticker + creation time
    orders = list(ord_col.find({"status": "filled"}).sort("createdAt", 1))
    by_ticker: dict[str, list] = {}
    for o in orders:
        t = o.get("ticker")
        if t:
            by_ticker.setdefault(t, []).append(o)

    labels: list[dict] = []
    for ticker, ords in by_ticker.items():
        i = 0
        while i < len(ords) - 1:
            if ords[i].get("side") == "buy" and ords[i + 1].get("side") == "sell":
                entry = ords[i].get("filled_avg_price") or ords[i].get("entry_price")
                exit_p = ords[i + 1].get("filled_avg_price")
                if entry and exit_p:
                    ret = (exit_p - entry) / entry
                    # Find the signal for this buy (most recent signal for ticker at/before buy)
                    sig = sig_col.find_one(
                        {"ticker": ticker, "createdAt": {"$lte": ords[i].get("createdAt")}},
                        sort=[("createdAt", -1)],
                    )
                    if sig and sig.get("scores"):
                        scores = sig["scores"]
                        labels.append({
                            "ticker": ticker,
                            "composite": float(sig.get("final_score", 0.0)),
                            "fund": float(scores.get("fundamental", 0.0)),
                            "news": float(scores.get("news", 0.0)),
                            "tech": float(scores.get("technical", 0.0)),
                            "return": float(ret),
                            "win": 1 if ret > 0 else 0,
                            "date": ords[i].get("createdAt"),
                        })
                i += 2
            else:
                i += 1

    client.close()
    return labels


# ─── CLI entry point ────────────────────────────────────────────────────

def _cli():
    """Command-line entry: fit calibration from backtest labeled data, write artifact + report."""
    import argparse
    parser = argparse.ArgumentParser(description="FM Signal Calibration")
    parser.add_argument("--fit", action="store_true", help="Fit from backtest labeled data")
    parser.add_argument("--check", action="store_true", help="Check/refresh artifact + log status")
    parser.add_argument("--mongo-uri", default="mongodb://localhost:27118/")
    parser.add_argument("--mongo-db", default="algo_trading_backtest")
    parser.add_argument("--report-dir", default=None)
    parser.add_argument("--artifact-path", default=None)
    args = parser.parse_args()

    if args.fit:
        labels = extract_labeled_data(args.mongo_uri, args.mongo_db)
        composites = [l["composite"] for l in labels]
        wins = [l["win"] for l in labels]
        log.info(f"extracted {len(labels)} labeled records from backtest repo")
        fit = fit_calibration(composites, wins)
        try:
            _preds = []
            for _c in composites:
                if fit.get("method") == "isotonic":
                    _preds.append(isotonic_predict(
                        _c, {"x": fit.get("isotonic_x", []),
                             "y": fit.get("isotonic_y", [])}))
                elif fit.get("method") == "platt":
                    _preds.append(platt_predict(_c, fit))
                else:
                    _preds.append(float(_c))
            _full = score_predictions(
                [{"p_win": p, "win": w} for p, w in zip(_preds, wins)])
            fit["score"] = {k: _full[k] for k in (
                "brier_agent", "brier_baseline_05", "brier_delta",
                "buckets", "threshold_sweep", "n")}
        except Exception as e:
            log.warning(f"calibration scoring skipped: {e}")
        artifact_path = save_artifact(fit, args.artifact_path)
        report_path = generate_report(fit, args.report_dir)
        print(f"calibration fit complete: method={fit['method']}, n_labels={fit['n_labels']}")
        if fit.get("skip_code"):
            print(f"  skip_code: {fit['skip_code']}")
        print(f"  artifact: {artifact_path}")
        print(f"  report: {report_path}")
        for f in FACTORS:
            w = fit["weights"].get(f, 0)
            print(f"  weight[{f}] = {w:.4f}")
        for d, t in fit.get("thresholds", {}).items():
            print(f"  threshold[{d}] = P(win) {t}")
    elif args.check:
        artifact = load_artifact(args.artifact_path)
        if CALIBRATION_MODE:
            if artifact:
                print(f"CALIBRATION_MODE=on — calibration engaged")
                print(f"  method: {artifact.get('method')}")
                print(f"  n_labels: {artifact.get('n_labels')}")
                if artifact.get("skip_code"):
                    print(f"  skip_code: {artifact['skip_code']} (cold start — uncalibrated)")
                for d, t in artifact.get("thresholds", {}).items():
                    print(f"  threshold[{d}] = P(win) {t}")
                for f in FACTORS:
                    w = artifact["weights"].get(f, 0)
                    print(f"  weight[{f}] = {w:.4f}")
            else:
                print("CALIBRATION_MODE=on — no artifact found (run --fit first)")
        else:
            print("CALIBRATION_MODE=off — calibration skipped (legacy blend)")
    else:
        parser.print_help()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    _cli()
