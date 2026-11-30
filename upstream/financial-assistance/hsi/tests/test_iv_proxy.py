"""Unit tests for the HSI IV proxy builder (feature m1-iv-proxy-and-snapshots).

Covers:
  - Parkinson and Garman-Klass annualized realized-vol estimators (closed-form checks).
  - OLS calibration (slope/intercept/Pearson r) on synthetic data.
  - Output JSONL contract: field names, ascending unique dates, plausible IV band.
  - End-to-end reproducibility: emitted proxy values recompute from the input parquet
    using ONLY the formula documented in the emitted method block.
  - sim_replay.py grows a --iv-series flag whose default preserves prior behavior.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import build_iv_proxy as bip  # noqa: E402


def _synthetic_ohlc(n: int = 140, seed: int = 7) -> pd.DataFrame:
    """Synthetic daily OHLC with realistic intraday ranges."""
    rng = np.random.RandomState(seed)
    rets = rng.normal(0.0, 0.012, n)
    close = 20000.0 * np.exp(np.cumsum(rets))
    spread = np.abs(rng.normal(0.010, 0.004, n))
    high = close * (1.0 + spread)
    low = close * (1.0 - spread)
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    dates = pd.bdate_range("2025-01-01", periods=n)
    return pd.DataFrame(
        {"date": dates, "open": open_, "high": high, "low": low, "close": close}
    )


def _documented_rv(df: pd.DataFrame, window: int) -> pd.Series:
    """Independent reimplementation of the documented blended estimator."""
    ln_hl2 = np.log(df["high"] / df["low"]) ** 2
    ln_co2 = np.log(df["close"] / df["open"]) ** 2
    pv_d = ln_hl2.rolling(window).mean() / (4.0 * math.log(2.0))
    gk_d = (0.5 * ln_hl2.rolling(window).mean()
            - (2.0 * math.log(2.0) - 1.0) * ln_co2.rolling(window).mean())
    base = (pv_d + gk_d) / 2.0
    return np.sqrt(base.clip(lower=0.0) * 252.0)


class TestEstimatorsClosedForm:
    def test_parkinson_constant_range(self):
        """Flat close with symmetric +-2% daily range: PV daily = (2a)^2/(4 ln2)."""
        a = 0.02
        n = 40
        c = 20000.0
        df = pd.DataFrame(
            {
                "date": pd.bdate_range("2025-01-01", periods=n),
                "open": [c] * n,
                "high": [c * math.exp(a)] * n,
                "low": [c * math.exp(-a)] * n,
                "close": [c] * n,
            }
        )
        got = float(bip.rv_parkinson_ann(df, window=21).iloc[-1])
        expected = math.sqrt(((2 * a) ** 2 / (4 * math.log(2))) * 252)
        assert got == pytest.approx(expected, rel=1e-12)

    def test_gk_constant_days_matches_closed_form(self):
        """Classic GK daily variance with ln(C/O)=b and symmetric range a."""
        a = 0.02
        b = 0.004
        n = 40
        o = 20000.0 * math.exp(b)
        c = o * math.exp(b)
        df = pd.DataFrame(
            {
                "date": pd.bdate_range("2025-01-01", periods=n),
                "open": [o] * n,
                "high": [c * math.exp(a)] * n,
                "low": [c * math.exp(-a)] * n,
                "close": [c] * n,
            }
        )
        got = float(bip.rv_gk_ann(df, window=21).iloc[-1])
        daily = 0.5 * (2 * a) ** 2 - (2 * math.log(2) - 1) * b**2
        expected = math.sqrt(daily * 252)
        assert got == pytest.approx(expected, rel=1e-12)

    def test_window_requires_full_history(self):
        df = _synthetic_ohlc(n=10)
        assert math.isnan(float(bip.rv_parkinson_ann(df, window=21).iloc[-1]))
        assert math.isnan(float(bip.rv_gk_ann(df, window=21).iloc[-1]))

    def test_blended_matches_manual_slice(self):
        df = _synthetic_ohlc(n=60)
        w = 21
        got = float(bip.blended_rv_ann(df, window=w).iloc[-1])
        manual = _documented_rv(df, w).iloc[-1]
        assert got == pytest.approx(float(manual), rel=1e-12)


class TestCalibration:
    def test_ols_recovers_known_line(self):
        n = 60
        rv = np.linspace(0.20, 0.30, n)
        iv = 0.10 + 1.0 * rv
        slope, intercept, r = bip.ols_fit(rv, iv)
        assert slope == pytest.approx(1.0, abs=1e-9)
        assert intercept == pytest.approx(0.10, abs=1e-9)
        assert r == pytest.approx(1.0, abs=1e-9)

    def test_ols_perfect_negative(self):
        rv = np.linspace(0.1, 0.5, 50)
        iv = 0.9 - 0.5 * rv
        _, _, r = bip.ols_fit(rv, iv)
        assert r == pytest.approx(-1.0, abs=1e-9)

    def test_min_points_guard(self):
        assert bip.ols_fit(np.array([0.2]), np.array([0.3])) == (None, None, None)


class TestOutputContractAndReproducibility:
    @pytest.fixture()
    def built(self, tmp_path):
        df = _synthetic_ohlc(n=140)
        pq = tmp_path / "hsi.parquet"
        df.to_parquet(pq)
        # Synthetic real-IV history over the LAST 80 business days generated from
        # the SAME blended estimator + noise-free affine map, so calibration must
        # recover slope/intercept with r ~ 1 and proxies must recompute exactly.
        rv = _documented_rv(df, bip.DEFAULT_WINDOW_DAYS)
        rows = []
        for i in range(len(df)):
            v = rv.iloc[i]
            if i >= len(df) - 80 and not np.isnan(v):
                d = str(pd.Timestamp(df["date"].iloc[i]).date())
                rows.append({"ts": d + "T09:00:00+00:00",
                             "iv": float(round(0.09 + 0.85 * float(v), 6))})
        iv_hist = tmp_path / "iv_history.jsonl"
        iv_hist.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        out = tmp_path / "iv_proxy_history.jsonl"
        report = tmp_path / "report.json"
        rc = bip.main([
            "--hsi", str(pq),
            "--iv-history", str(iv_hist),
            "--out", str(out),
            "--report-out", str(report),
            # synthetic dates are 2025 business days; widen the calibration window
            "--overlap-start", "2025-01-01",
            "--overlap-end", "2025-12-31",
        ])
        assert rc == 0
        return out, report, tmp_path

    def test_rows_schema_and_ordering(self, built):
        out, _, _ = built
        lines = [json.loads(l) for l in out.read_text().splitlines()]
        assert len(lines) >= 100
        dates = [r["date"] for r in lines]
        assert dates == sorted(dates)
        assert len(set(dates)) == len(dates)
        for r in lines:
            assert isinstance(r["iv"], float)
            assert not math.isnan(r["iv"])
            assert 0.05 <= r["iv"] <= 1.20

    def test_report_contains_correlation_and_method(self, built):
        _, report, _ = built
        rep = json.loads(report.read_text())
        assert 0 <= rep["calibration"]["pearson_r"] <= 1
        assert rep["calibration"]["n_days"] >= 2
        assert rep["method"]["estimator"]
        assert rep["method"]["window_days"] == 10

    def test_three_values_recompute_from_documented_formula(self, built):
        """VAL-DATA-022 rehearsal: independent recompute of stored proxy values."""
        out, report, tmp_path = built
        df = pd.read_parquet(tmp_path / "hsi.parquet")
        df["date"] = pd.to_datetime(df["date"])
        rep = json.loads(report.read_text())
        slope = rep["calibration"]["slope"]
        intercept = rep["calibration"]["intercept"]
        rv = _documented_rv(df, bip.DEFAULT_WINDOW_DAYS)
        by_date = {r["date"]: r["iv"] for r in
                   (json.loads(l) for l in out.read_text().splitlines())}
        checked = 0
        for idx in (40, 80, 120):
            d = str(df["date"].iloc[idx].date())
            if d not in by_date:
                continue
            expected = slope * float(rv.iloc[idx]) + intercept
            assert by_date[d] == pytest.approx(expected, abs=5e-7)
            checked += 1
        assert checked == 3


    def test_flag_exists_with_default_off(self):
        src = (ROOT / "scripts" / "sim_replay.py").read_text()
        assert "--iv-series" in src
        # default must preserve prior behavior: no implicit proxy load
        assert 'default=""' in src or "default=None" in src
