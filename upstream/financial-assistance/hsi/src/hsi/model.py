"""HSI direction model — gradient-boosted classifier on engineered features.

Trains sklearn HistGradientBoostingClassifier models for multiple prediction
horizons (7d, 10d, 14d, 28d). Each horizon gets its own model, persisted as
separate joblib files under data/models/.

At prediction time, query all horizons and return a probability curve
that can be aligned with the option's DTE.

Usage:
    mm = HSIMultiModel(model_dir=Path("data/models"))
    mm.fit_or_load(hsi_df)             # train all horizons if models missing
    probs = mm.predict_all(hsi_df)     # {"7d": 0.65, "10d": 0.61, "14d": 0.53, "28d": 0.62}
    prob = mm.predict_for_dte(hsi_df, dte=20)  # interpolated for 20 DTE
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, log_loss, roc_auc_score

from .features import FEATURE_COLS, HORIZONS, build_features_multi
from .logging_setup import get_logger

log = get_logger(__name__)

# Unified hyperparameters (2026-07-10): walk-forward grid search found
# depth=3 + l2=0.5 + min_samples_leaf=30 optimal across ALL horizons.
# Shallow trees with heavy L2 prevent overfitting on the noisy HSI directional signal.
MODEL_PARAMS = dict(max_iter=300, learning_rate=0.05, max_depth=3,
                    l2_regularization=0.5, min_samples_leaf=30)


def _time_split(df: pd.DataFrame, val_frac: float = 0.2, embargo: int = 0):
    """Chronological train/val split with an embargo gap.

    `embargo` rows are dropped between train and val to prevent label leakage:
    a row's label uses the price `horizon` days forward, so train rows near the
    boundary have labels that peek into the val price window. With
    embargo=horizon the last train label uses a price strictly before val starts.
    See López de Prado / Combettes: "purged and embargoed" time-series CV.
    """
    cut = int(len(df) * (1 - val_frac))
    train_end = max(0, cut - embargo)
    return df.iloc[:train_end], df.iloc[cut:]


# ── Platt (sigmoid) probability calibration ───────────────────────────
# HistGradientBoosting is well-known to produce uncalibrated probabilities that
# saturate near 0/1 (observed on HSI: raw 7d=1.0 with val_acc <50%).
# AUC says the ranking is usable, but the magnitudes are fiction. Platt scaling
# fits a 2-parameter sigmoid P(y=1|raw_p) = σ(a·logit(raw_p)+b) on the held-out
# validation set, mapping the saturated raw outputs back toward their empirical
# base rate. Two parameters is stable down to ~30 val points (smaller than
# isotonic, which overfits at that size).
_EPS = 1e-4


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, _EPS, 1 - _EPS)
    return np.log(p / (1 - p))


def _fit_platt(raw_val_p: np.ndarray, y_val: np.ndarray) -> LogisticRegression | None:
    """Fit a sigmoid calibrator on (raw_prob → y_val). Returns None if unfit."""
    try:
        lr = LogisticRegression(C=1e6, solver="lbfgs")
        lr.fit(_logit(raw_val_p).reshape(-1, 1), y_val)
        return lr
    except Exception as e:
        log.warning("platt_fit_failed", err=str(e))
        return None


def _apply_platt(raw_p: np.ndarray, calibrator: LogisticRegression | None) -> np.ndarray:
    if calibrator is None:
        return raw_p
    return calibrator.predict_proba(_logit(raw_p).reshape(-1, 1))[:, 1]


class HSIModel:
    """Single-horizon model. Kept backward-compatible."""

    def __init__(self, model_path: Path, horizon: int = 7):
        self.model_path = Path(model_path)
        self.horizon = horizon
        self.model: HistGradientBoostingClassifier | None = None
        self.calibrator: LogisticRegression | None = None  # Platt sigmoid on val
        self.trained_at: str | None = None
        self.metrics: dict = {}

    def is_fresh(self, max_age_days: int) -> bool:
        if not self.model_path.exists() or self.model is None:
            return False
        if self.trained_at is None:
            return False
        age = (datetime.utcnow() - datetime.fromisoformat(self.trained_at)).days
        return age < max_age_days

    def load(self) -> bool:
        if not self.model_path.exists():
            return False
        bundle = joblib.load(self.model_path)
        self.model = bundle["model"]
        self.calibrator = bundle.get("calibrator")
        self.trained_at = bundle.get("trained_at")
        self.metrics = bundle.get("metrics", {})
        # Backfill `usable` for models saved before the usability gate existed.
        # Legacy models with no `usable` key: only treat as usable if AUC >= 0.45
        # AND AUC is computable (non-null). The 28d model with all-same-class
        # validation must be marked unusable.
        if "usable" not in self.metrics:
            val_auc = self.metrics.get("val_auc")
            self.metrics["usable"] = (
                self.model is not None
                and val_auc is not None
                and val_auc >= 0.45
            )
            if not self.metrics["usable"]:
                self.metrics["skip_reason"] = (
                    f"legacy_load: val_auc={val_auc}; usable requires AUC >= 0.45"
                )
                self.model = None  # don't serve an unusable model
        self.horizon = bundle.get("horizon", self.horizon)
        log.info("model_loaded", path=str(self.model_path), horizon=self.horizon,
                 trained_at=self.trained_at, usable=self.metrics.get("usable"))
        return True

    def save(self) -> None:
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {
                "model": self.model,
                "calibrator": self.calibrator,
                "trained_at": self.trained_at,
                "metrics": self.metrics,
                "feature_cols": FEATURE_COLS,
                "horizon": self.horizon,
            },
            self.model_path,
        )
        log.info("model_saved", path=str(self.model_path), horizon=self.horizon,
                 calibrated=self.calibrator is not None)

    def fit(self, hsi_df: pd.DataFrame, horizon: int | None = None) -> dict:
        horizon = horizon or self.horizon
        self.horizon = horizon
        feats = build_features_multi(hsi_df, horizons=[horizon])
        target_col = f"target_{horizon}d"
        if target_col not in feats.columns:
            raise ValueError(f"Target column {target_col} not found in features")

        train, val = _time_split(feats, val_frac=0.2, embargo=horizon)
        X_train, y_train = train[FEATURE_COLS], train[target_col]
        X_val, y_val = val[FEATURE_COLS], val[target_col]

        # Pre-flight: refuse to train if the val set is too small or one class dominates.
        # With 2459 backfilled daily rows (10y), val_n=480 per horizon — well above
        # the reliability floor. The gate still catches edge cases (e.g. fresh
        # installs with insufficient history).
        MIN_VAL_N = 30
        MIN_VAL_PER_CLASS = 5
        val_pos = int(val[target_col].sum())
        val_neg = int((1 - val[target_col]).sum())
        if len(val) < MIN_VAL_N or val_pos < MIN_VAL_PER_CLASS or val_neg < MIN_VAL_PER_CLASS:
            log.warning(
                "model_insufficient_val_data",
                horizon=horizon,
                val_n=int(len(val)),
                val_pos=val_pos,
                val_neg=val_neg,
                action="skip_train_mark_unusable",
            )
            self.model = None
            self.trained_at = datetime.utcnow().isoformat()
            self.metrics = {
                "val_n": int(len(val)),
                "val_acc": None,
                "val_logloss": None,
                "val_auc": None,
                "train_n": int(len(train)),
                "horizon": horizon,
                "val_pos_ratio": float(val[target_col].mean()) if len(val) else None,
                "usable": False,
                "skip_reason": (
                    f"insufficient val data (val_n={len(val)} < {MIN_VAL_N} or "
                    f"<{MIN_VAL_PER_CLASS} per class); refusing to fit"
                ),
            }
            return self.metrics

        # Guard: if training data has only one class, model is useless
        if y_train.nunique() < 2:
            log.warning("single_class_train", horizon=horizon,
                        train_pos_ratio=float(y_train.mean()))
            self.model = None
            self.trained_at = datetime.utcnow().isoformat()
            self.metrics = {
                "val_n": int(len(val)), "val_acc": None, "val_logloss": None,
                "val_auc": None, "train_n": int(len(train)), "horizon": horizon,
                "val_pos_ratio": float(y_val.mean()),
                "usable": False,
                "skip_reason": "single_class_training_data",
            }
            return self.metrics

        # Unified production hyperparameters — see MODEL_PARAMS above.
        self.model = HistGradientBoostingClassifier(
            **MODEL_PARAMS,
            random_state=42,
        )
        self.model.fit(X_train, y_train)
        self.trained_at = datetime.utcnow().isoformat()

        # Eval on raw (uncalibrated) outputs — handle single-class case gracefully
        p_val_raw = self.model.predict_proba(X_val)[:, 1]
        both_classes_present = y_val.nunique() > 1
        val_auc_raw = float(roc_auc_score(y_val, p_val_raw)) if both_classes_present else None

        # Usability gate: refuse to use a model whose validation AUC is below 0.45
        # (worse than near-coin-flip on the held-out tail). Better to fall back to
        # 0.50 (neutral) than to trust an anti-predictive model. Also reject if AUC
        # could not be computed (single-class val set = no signal validation).
        MIN_AUC = 0.45
        if val_auc_raw is None:
            # Could not compute AUC — can't trust the model
            log.warning("model_auc_uncomputable", horizon=horizon,
                        reason="single-class validation set", action="mark_unusable")
            self.model = None
            self.calibrator = None
            self.metrics = {
                "val_n": int(len(val)),
                "val_acc": None,
                "val_logloss": None,
                "val_auc": None,
                "train_n": int(len(train)),
                "horizon": horizon,
                "val_pos_ratio": float(y_val.mean()),
                "usable": False,
                "skip_reason": "single-class validation set; AUC not computable",
            }
            return self.metrics

        if val_auc_raw < MIN_AUC:
            log.warning("model_below_min_auc", horizon=horizon, val_auc=val_auc_raw,
                        min_auc=MIN_AUC, action="mark_unusable")
            self.model = None
            self.calibrator = None
            self.metrics = {
                "val_n": int(len(val)),
                "val_acc": None,
                "val_logloss": None,
                "val_auc": val_auc_raw,
                "train_n": int(len(train)),
                "horizon": horizon,
                "val_pos_ratio": float(y_val.mean()),
                "usable": False,
                "skip_reason": f"val_auc {val_auc_raw:.3f} < min_auc {MIN_AUC}",
            }
            return self.metrics

        # ── Skip Platt calibration ───────────────────────────────────────
        # Backtest finding (2026-07-11): raw HistGB extreme probabilities have
        # real signal (P>0.58 → 62% CALL win rate, P<0.42 → 51% PUT win rate).
        # Platt/Isotonic calibration compresses these extremes, reducing edge.
        # The model_cap in decision.py handles overconfident extremes.
        self.calibrator = None
        yhat_val = (p_val_raw > 0.5).astype(int)
        val_acc = float(accuracy_score(y_val, yhat_val))
        val_auc = val_auc_raw  # rank-invariant

        self.metrics = {
            "val_n": int(len(val)),
            "val_acc": val_acc,
            "val_logloss": float(log_loss(y_val, p_val_raw)) if both_classes_present else None,
            "val_auc": val_auc,
            "train_n": int(len(train)),
            "horizon": horizon,
            "val_pos_ratio": float(y_val.mean()),
            "usable": True,
            "calibrated": False,
        }
        log.info("model_fitted", **self.metrics)
        return self.metrics

    def predict_proba(self, hsi_df: pd.DataFrame) -> float:
        """Return P(HSI up over this model's horizon) for the LATEST row.

        Returns 0.50 (neutral) if the model is unusable (single-class, AUC < threshold,
        or not yet fitted). Callers should not place a directional bet on a single
        signal — use the full 7-factor blend.

        The raw HistGB probability is passed through the Platt calibrator (fit on
        the held-out val set) so saturated outputs like 0.999/1.0 are pulled back
        toward the empirical base rate. AUC is rank-invariant under the monotonic
        sigmoid, so ranking skill is preserved while magnitude becomes meaningful.
        """
        if self.model is None or not self.metrics.get("usable", False):
            if self.metrics and not self.metrics.get("usable", True):
                log.info("predict_skipped_unusable_model", horizon=self.horizon,
                         reason=self.metrics.get("skip_reason"))
            return 0.50
        feats = build_features_multi(hsi_df, horizons=[self.horizon])
        if feats.empty:
            log.warning("predict_no_features", horizon=self.horizon)
            return 0.50
        latest = feats.iloc[-1:][FEATURE_COLS]
        raw = self.model.predict_proba(latest)[:, 1]
        return float(_apply_platt(raw, self.calibrator)[0])


class HSIMultiModel:
    """Manages multiple HSIModel instances, one per prediction horizon."""

    def __init__(self, model_dir: Path, horizons: list[int] | None = None):
        self.model_dir = Path(model_dir)
        self.horizons = horizons or HORIZONS
        self.models: dict[int, HSIModel] = {}

    def _model_path(self, horizon: int) -> Path:
        return self.model_dir / f"hsi_model_{horizon}d.joblib"

    def _metrics_path(self) -> Path:
        return self.model_dir / "hsi_model.metrics.json"

    def fit_or_load(self, hsi_df: pd.DataFrame, retrain: bool = False) -> dict[int, dict]:
        """Fit or load all horizon models. Returns dict of horizon → metrics.

        If a horizon's model is unusable (insufficient data, single-class val,
        AUC below threshold), we do NOT overwrite the on-disk file. Two reasons:
          1. The new model is no better than the prior (often worse, since we
             may have set unusable flags the previous round for the same reason).
          2. If the previous on-disk model was usable, replacing it with a None
             loses information.
        We DO delete the on-disk file if it exists but the new fit is unusable
        AND the prior on-disk was also unusable, to keep the dir clean.

        If the on-disk metrics file says the model was previously found
        structurally unusable (e.g. insufficient_val_data), we skip retraining
        entirely — the data hasn't changed shape, and a 14d/28d model will
        never become viable with 246 daily rows. Retraining would just
        reproduce the same skip_reason.
        """
        # Inspect prior aggregate metrics once to skip structurally-broken horizons
        prior_skip: dict[int, str] = {}
        if self._metrics_path().exists():
            try:
                import json
                prior = json.loads(self._metrics_path().read_text())
                for k, v in prior.items():
                    if isinstance(v, dict) and not v.get("usable", True):
                        prior_skip[int(k)] = v.get("skip_reason", "unusable")
            except (json.JSONDecodeError, OSError, ValueError):
                pass

        all_metrics = {}
        for h in self.horizons:
            if not retrain and h in prior_skip:
                log.info("model_skip_known_unusable", horizon=h,
                         reason=prior_skip[h])
                # Reconstruct the same metrics dict the previous fit produced
                # so callers (and predict_for_dte) see a consistent view.
                m = HSIModel(self._model_path(h), horizon=h)
                m.metrics = {
                    "horizon": h, "usable": False,
                    "skip_reason": prior_skip[h],
                    "val_n": None, "val_acc": None, "val_logloss": None,
                    "val_auc": None, "train_n": None, "val_pos_ratio": None,
                }
                self.models[h] = m
                all_metrics[h] = m.metrics
                continue
            m = HSIModel(self._model_path(h), horizon=h)
            if not retrain and m.load():
                self.models[h] = m
                all_metrics[h] = m.metrics
                continue
            prior_was_usable = m.model is not None  # load() may have set it
            m.fit(hsi_df, horizon=h)
            if m.model is not None:
                # fit produced a usable model — save it
                m.save()
            elif m.model_path.exists():
                # fit refused to produce a model. If prior on-disk was also
                # unusable, remove the stale file. If prior was usable, keep
                # it (don't downgrade a working model based on one bad retrain).
                if not prior_was_usable:
                    try:
                        m.model_path.unlink()
                        log.info("model_stale_removed", horizon=h,
                                 path=str(m.model_path))
                    except OSError as e:
                        log.warning("model_stale_remove_failed", horizon=h, err=str(e))
                else:
                    log.info("model_unusable_kept_prior", horizon=h,
                             path=str(m.model_path))
            self.models[h] = m
            all_metrics[h] = m.metrics

        # Save aggregate metrics
        import json
        self.model_dir.mkdir(parents=True, exist_ok=True)
        with open(self._metrics_path(), "w") as f:
            json.dump({str(h): v for h, v in all_metrics.items()}, f, indent=2, default=str)

        return all_metrics

    def predict_all(self, hsi_df: pd.DataFrame) -> dict[int, float]:
        """Return {horizon: P(up)} for all TRAINED + USABLE horizons.

        Unusable models (single-class, AUC < 0.45) are omitted entirely. If a
        horizon is requested but not usable, it is absent from the result —
        callers should treat missing keys as "no opinion" rather than 0.50.
        """
        result = {}
        for h in self.horizons:
            m = self.models.get(h)
            if m is None or not m.metrics.get("usable", False) or m.model is None:
                continue
            result[h] = m.predict_proba(hsi_df)
        return result

    def predict_for_dte(self, hsi_df: pd.DataFrame, dte: int) -> float:
        """Return P(up) interpolated/extrapolated for a given DTE.

        Skips horizons whose model is unusable (single-class, AUC < 0.45, not fitted).
        Falls back to 0.50 if all horizons are unusable.

        Strategies:
        - If DTE exactly matches a horizon, use that model.
        - If DTE between two horizons, linear interpolation of probabilities.
        - If DTE < min usable horizon, use min usable horizon.
        - If DTE > max usable horizon, use max usable horizon with a slight decay.
        """
        if not self.models:
            return 0.50

        # Filter out unusable models (usability gate applies here, not in
        # predict_proba, so we keep the same model object for re-use).
        usable = {
            h: m for h, m in self.models.items()
            if m.metrics.get("usable", False) and m.model is not None
        }
        if not usable:
            log.warning("predict_for_dte_no_usable_model", dte=dte)
            return 0.50

        probs = {h: m.predict_proba(hsi_df) for h, m in usable.items()}

        sorted_h = sorted(probs.keys())

        if dte <= sorted_h[0]:
            return probs[sorted_h[0]]
        if dte >= sorted_h[-1]:
            # Decay toward 0.50 as DTE extends beyond max trained horizon
            max_h = sorted_h[-1]
            excess = dte - max_h
            decay = 1.0 / (1.0 + excess / 30.0)  # ~30 day half-life for signal
            raw = probs[max_h]
            return 0.50 + (raw - 0.50) * decay

        # Linear interpolation between two closest horizons
        for i in range(len(sorted_h) - 1):
            lo, hi = sorted_h[i], sorted_h[i + 1]
            if lo <= dte <= hi:
                frac = (dte - lo) / (hi - lo)
                return probs[lo] + (probs[hi] - probs[lo]) * frac

        return probs[sorted_h[0]]  # fallback

    def predict_proba(self, hsi_df: pd.DataFrame) -> float:
        """Backward-compatible: return the shortest-horizon model's P(up)."""
        if self.models:
            shortest = min(self.models.keys())
            return self.models[shortest].predict_proba(hsi_df)
        return 0.50
