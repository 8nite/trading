"""Intrinsic Value Engine — vendored from virattt/ai-hedge-fund (MIT).

Source:
    https://github.com/virattt/ai-hedge-fund/blob/main/src/agents/valuation.py
    https://github.com/virattt/ai-hedge-fund/blob/main/src/agents/warren_buffett.py

What was kept (pure functions only — no LangGraph/LangChain coupling):
    - calculate_owner_earnings_value()        — Buffett owner-earnings DCF + 25% MOS
    - calculate_intrinsic_value()             — classic FCF DCF (Gordon terminal)
    - calculate_intrinsic_value_3stage()       — Buffett 3-stage DCF (cap 8% / half / 2.5% terminal)
    - calculate_wacc()                         — CAPM cost of equity + interest-coverage cost of debt
    - calculate_residual_income_value()        — Edwards-Bell-Ohlson (RIM) with 20% MOS
    - calculate_ev_ebitda_value()              — implied equity via median EV/EBITDA multiple
    - calculate_fcf_volatility()               — coefficient of variation on positive FCF history
    - calculate_enhanced_dcf_value()           — multi-stage DCF with quality adjustment
    - calculate_dcf_scenarios()                — bear/base/bull @ 20/60/20

What was dropped (coupled to LangGraph / financialdatasets.ai):
    - valuation_analyst_agent() entry point
    - search_line_items() / get_financial_metrics() callers
    - state["data"]["analyst_signals"] writes
    - LLM reasoning emission

Adapter (added): get_financial_line_items() pulls numeric line items via yfinance
(reuses the ValueSleeve data source — no new vendor). Returns a dict shape that
the pure functions consume.

Blend weights (locked by user decision 2026-06-28):
    DCF 35% / owner_earnings 35% / EV-EBITDA 20% / residual_income 10%
"""

from __future__ import annotations

import logging
import math
import statistics
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger(__name__)

# Blend weights — locked by user decision (see memory/ai-hedge-fund-adoption-2026-06-28.md)
WEIGHT_DCF = 0.35
WEIGHT_OWNER_EARNINGS = 0.35
WEIGHT_EV_EBITDA = 0.20
WEIGHT_RESIDUAL_INCOME = 0.10


# ── Pure valuation functions (vendored verbatim from ai-hedge-fund) ─────


def calculate_owner_earnings_value(
    net_income: float | None,
    depreciation: float | None,
    capex: float | None,
    working_capital_change: float | None,
    growth_rate: float = 0.05,
    required_return: float = 0.15,
    margin_of_safety: float = 0.25,
    num_years: int = 5,
) -> float:
    """Buffett owner-earnings valuation with margin-of-safety.

    Vendored from: src/agents/valuation.py
    Owner Earnings = NI + D&A - capex - ΔWC; 5y PV + Gordon terminal.
    """
    if not all(isinstance(x, (int, float)) for x in [net_income, depreciation, capex, working_capital_change]):
        return 0

    owner_earnings = net_income + depreciation - capex - working_capital_change
    if owner_earnings <= 0:
        return 0

    pv = 0.0
    for yr in range(1, num_years + 1):
        future = owner_earnings * (1 + growth_rate) ** yr
        pv += future / (1 + required_return) ** yr

    terminal_growth = min(growth_rate, 0.03)
    term_val = (owner_earnings * (1 + growth_rate) ** num_years * (1 + terminal_growth)) / (
        required_return - terminal_growth
    )
    pv_term = term_val / (1 + required_return) ** num_years

    intrinsic = pv + pv_term
    return intrinsic * (1 - margin_of_safety)


def calculate_intrinsic_value(
    free_cash_flow: float | None,
    growth_rate: float = 0.05,
    discount_rate: float = 0.10,
    terminal_growth_rate: float = 0.02,
    num_years: int = 5,
) -> float:
    """Classic DCF on FCF with constant growth and terminal value.

    Vendored from: src/agents/valuation.py
    """
    if free_cash_flow is None or free_cash_flow <= 0:
        return 0

    pv = 0.0
    for yr in range(1, num_years + 1):
        fcft = free_cash_flow * (1 + growth_rate) ** yr
        pv += fcft / (1 + discount_rate) ** yr

    term_val = (
        free_cash_flow * (1 + growth_rate) ** num_years * (1 + terminal_growth_rate)
    ) / (discount_rate - terminal_growth_rate)
    pv_term = term_val / (1 + discount_rate) ** num_years

    return pv + pv_term


def calculate_intrinsic_value_3stage(
    owner_earnings: float,
    historical_growth: float = 0.05,
    stage1_years: int = 5,
    stage2_years: int = 5,
    discount_rate: float = 0.10,
    additional_haircut: float = 0.15,
) -> float:
    """Buffett 3-stage DCF (conservative).

    Vendored from: src/agents/warren_buffett.py::calculate_intrinsic_value
    Stage 1: growth capped at 8%, `stage1_years` periods.
    Stage 2: half of stage 1 growth, capped at 4%, `stage2_years` periods.
    Terminal: Gordon growth @ 2.5%.
    Additional `additional_haircut` (default 15%) applied at the end.
    """
    if owner_earnings is None or owner_earnings <= 0:
        return 0.0

    stage1_growth = min(max(historical_growth, -0.05), 0.08)
    stage2_growth = min(stage1_growth * 0.5, 0.04)
    terminal_growth = 0.025

    stage1_pv = 0.0
    for year in range(1, stage1_years + 1):
        future = owner_earnings * (1 + stage1_growth) ** year
        stage1_pv += future / (1 + discount_rate) ** year

    stage2_pv = 0.0
    stage1_final = owner_earnings * (1 + stage1_growth) ** stage1_years
    for year in range(1, stage2_years + 1):
        future = stage1_final * (1 + stage2_growth) ** year
        stage2_pv += future / (1 + discount_rate) ** (stage1_years + year)

    final_earnings = stage1_final * (1 + stage2_growth) ** stage2_years
    terminal_value = final_earnings * (1 + terminal_growth) / (discount_rate - terminal_growth)
    terminal_pv = terminal_value / (1 + discount_rate) ** (stage1_years + stage2_years)

    intrinsic = stage1_pv + stage2_pv + terminal_pv
    return intrinsic * (1 - additional_haircut)


def calculate_wacc(
    market_cap: float,
    total_debt: float | None,
    cash: float | None,
    interest_coverage: float | None,
    debt_to_equity: float | None,
    beta_proxy: float = 1.0,
    risk_free_rate: float = 0.045,
    market_risk_premium: float = 0.06,
) -> float:
    """Calculate WACC using available financial data.

    Vendored from: src/agents/valuation.py
    Cost of equity via CAPM; cost of debt from interest coverage.
    Floor 6%, cap 20%.
    """
    cost_of_equity = risk_free_rate + beta_proxy * market_risk_premium

    if interest_coverage and interest_coverage > 0:
        cost_of_debt = max(risk_free_rate + 0.01, risk_free_rate + (10 / interest_coverage))
    else:
        cost_of_debt = risk_free_rate + 0.05

    net_debt = max((total_debt or 0) - (cash or 0), 0)
    total_value = market_cap + net_debt

    if total_value > 0:
        weight_equity = market_cap / total_value
        weight_debt = net_debt / total_value
        wacc = (weight_equity * cost_of_equity) + (weight_debt * cost_of_debt * 0.75)
    else:
        wacc = cost_of_equity

    return min(max(wacc, 0.06), 0.20)


def calculate_residual_income_value(
    market_cap: float | None,
    net_income: float | None,
    price_to_book_ratio: float | None,
    book_value_growth: float = 0.03,
    cost_of_equity: float = 0.10,
    terminal_growth_rate: float = 0.03,
    num_years: int = 5,
) -> float:
    """Residual Income Model (Edwards-Bell-Ohlson).

    Vendored from: src/agents/valuation.py
    20% margin of safety baked in.
    """
    if not (market_cap and net_income and price_to_book_ratio and price_to_book_ratio > 0):
        return 0

    book_val = market_cap / price_to_book_ratio
    ri0 = net_income - cost_of_equity * book_val
    if ri0 <= 0:
        return 0

    pv_ri = 0.0
    for yr in range(1, num_years + 1):
        ri_t = ri0 * (1 + book_value_growth) ** yr
        pv_ri += ri_t / (1 + cost_of_equity) ** yr

    term_ri = ri0 * (1 + book_value_growth) ** (num_years + 1) / (
        cost_of_equity - terminal_growth_rate
    )
    pv_term = term_ri / (1 + cost_of_equity) ** num_years

    intrinsic = book_val + pv_ri + pv_term
    return intrinsic * 0.8


def calculate_ev_ebitda_value_from_metrics(
    enterprise_value: float | None,
    ev_to_ebitda: float | None,
    market_cap: float | None,
    historical_multiples: list[float] | None = None,
) -> float:
    """Implied equity value via median EV/EBITDA multiple.

    Adapted from src/agents/valuation.py::calculate_ev_ebitda_value.
    Decoupled from the Pydantic FinancialMetrics model.
    """
    if not enterprise_value or not ev_to_ebitda or ev_to_ebitda == 0:
        return 0

    ebitda_now = enterprise_value / ev_to_ebitda
    multiples = historical_multiples if historical_multiples else [ev_to_ebitda]
    multiples = [m for m in multiples if m and m > 0]
    if not multiples:
        return 0
    med_mult = statistics.median(multiples)
    ev_implied = med_mult * ebitda_now
    net_debt = (enterprise_value or 0) - (market_cap or 0)
    return max(ev_implied - net_debt, 0)


def calculate_fcf_volatility(fcf_history: list[float]) -> float:
    """Coefficient of variation on positive FCF history.

    Vendored from: src/agents/valuation.py
    """
    if len(fcf_history) < 3:
        return 0.5
    positive_fcf = [fcf for fcf in fcf_history if fcf > 0]
    if len(positive_fcf) < 2:
        return 0.8
    try:
        mean_fcf = statistics.mean(positive_fcf)
        std_fcf = statistics.stdev(positive_fcf)
        return min(std_fcf / mean_fcf, 1.0) if mean_fcf > 0 else 0.8
    except Exception:
        return 0.5


def calculate_enhanced_dcf_value(
    fcf_history: list[float],
    wacc: float,
    market_cap: float,
    revenue_growth: float | None = None,
) -> float:
    """Enhanced DCF with multi-stage growth.

    Vendored from: src/agents/valuation.py
    Stage 1 (y1-3): high growth (capped 25%, 10% for large caps).
    Stage 2 (y4-7): transition.
    Terminal: min(3%, 0.6 × high_growth).
    Quality factor: max(0.7, 1 - 0.5 × fcf_volatility).
    """
    if not fcf_history or fcf_history[0] <= 0:
        return 0

    fcf_current = fcf_history[0]
    fcf_avg_3yr = sum(fcf_history[:3]) / min(3, len(fcf_history))
    fcf_volatility = calculate_fcf_volatility(fcf_history)

    high_growth = min(revenue_growth or 0.05, 0.25) if revenue_growth else 0.05
    if market_cap > 50_000_000_000:
        high_growth = min(high_growth, 0.10)

    transition_growth = (high_growth + 0.03) / 2
    terminal_growth = min(0.03, high_growth * 0.6)

    pv = 0.0
    base_fcf = max(fcf_current, fcf_avg_3yr * 0.85)

    for year in range(1, 4):
        fcf_projected = base_fcf * (1 + high_growth) ** year
        pv += fcf_projected / (1 + wacc) ** year

    for year in range(4, 8):
        transition_rate = transition_growth * (8 - year) / 4
        fcf_projected = base_fcf * (1 + high_growth) ** 3 * (1 + transition_rate) ** (year - 3)
        pv += fcf_projected / (1 + wacc) ** year

    final_fcf = base_fcf * (1 + high_growth) ** 3 * (1 + transition_growth) ** 4
    if wacc <= terminal_growth:
        terminal_growth = wacc * 0.8
    terminal_value = (final_fcf * (1 + terminal_growth)) / (wacc - terminal_growth)
    pv_terminal = terminal_value / (1 + wacc) ** 7

    quality_factor = max(0.7, 1 - (fcf_volatility * 0.5))
    return (pv + pv_terminal) * quality_factor


def calculate_dcf_scenarios(
    fcf_history: list[float],
    wacc: float,
    market_cap: float,
    revenue_growth: float | None = None,
) -> dict:
    """Bear/base/bull DCF scenarios weighted 20/60/20.

    Vendored from: src/agents/valuation.py
    """
    scenarios = {
        "bear": {"growth_adj": 0.5, "wacc_adj": 1.2},
        "base": {"growth_adj": 1.0, "wacc_adj": 1.0},
        "bull": {"growth_adj": 1.5, "wacc_adj": 0.9},
    }
    base_revenue_growth = revenue_growth or 0.05
    results = {}
    for scenario, adj in scenarios.items():
        adjusted_growth = base_revenue_growth * adj["growth_adj"]
        adjusted_wacc = wacc * adj["wacc_adj"]
        results[scenario] = calculate_enhanced_dcf_value(
            fcf_history=fcf_history,
            wacc=adjusted_wacc,
            market_cap=market_cap,
            revenue_growth=adjusted_growth,
        )

    expected = results["bear"] * 0.2 + results["base"] * 0.6 + results["bull"] * 0.2
    return {
        "scenarios": results,
        "expected_value": expected,
        "range": results["bull"] - results["bear"],
        "upside": results["bull"],
        "downside": results["bear"],
    }


# ── Blended intrinsic value (the entry point for ValueSleeve) ──────────


@dataclass
class ValuationResult:
    """Output of compute_blended_intrinsic_value()."""

    blended_value: float                 # weighted intrinsic value ($)
    market_cap: float                    # current market cap ($)
    margin_of_safety_pct: float          # (blended - market_cap) / market_cap
    methods_used: list[str]              # which methods returned positive values
    method_values: dict[str, float]      # per-method intrinsic value
    method_gaps: dict[str, float]        # per-method (value - mc) / mc
    wacc: Optional[float] = None         # computed WACC if DCF methods ran
    dcf_scenarios: Optional[dict] = None # full scenario breakdown if DCF ran
    details: dict = None                 # auxiliary diagnostics


def compute_blended_intrinsic_value(line_items: dict) -> ValuationResult | None:
    """Compute the 4-method blended intrinsic value.

    Consumes the output of `get_financial_line_items()`. Weights:
        DCF 35% / owner_earnings 35% / EV-EBITDA 20% / residual_income 10%

    Returns None if no methods produced positive values (insufficient data).
    """
    market_cap = line_items.get("market_cap")
    if not market_cap or market_cap <= 0:
        return None

    # Method 1: Enhanced DCF (scenario-weighted)
    fcf_history = line_items.get("fcf_history") or []
    revenue_growth = line_items.get("revenue_growth")
    wacc = calculate_wacc(
        market_cap=market_cap,
        total_debt=line_items.get("total_debt"),
        cash=line_items.get("cash"),
        interest_coverage=line_items.get("interest_coverage"),
        debt_to_equity=line_items.get("debt_to_equity"),
    )
    dcf_val = 0.0
    dcf_scenarios = None
    if fcf_history and fcf_history[0] > 0:
        dcf_scenarios = calculate_dcf_scenarios(
            fcf_history=fcf_history,
            wacc=wacc,
            market_cap=market_cap,
            revenue_growth=revenue_growth,
        )
        dcf_val = dcf_scenarios["expected_value"]

    # Method 2: Owner earnings (3-stage Buffett DCF)
    owner_earnings_val = 0.0
    net_income = line_items.get("net_income")
    depreciation = line_items.get("depreciation")
    capex = line_items.get("capex")
    working_capital_change = line_items.get("working_capital_change") or 0
    if all(v is not None for v in [net_income, depreciation, capex]):
        oe = net_income + depreciation - abs(capex) - working_capital_change
        if oe > 0:
            historical_growth = (
                ((fcf_history[0] / fcf_history[-1]) ** (1 / max(len(fcf_history) - 1, 1))) - 1
                if len(fcf_history) >= 2 and fcf_history[-1] > 0
                else (revenue_growth or 0.05)
            )
            owner_earnings_val = calculate_intrinsic_value_3stage(
                owner_earnings=oe,
                historical_growth=historical_growth,
            )

    # Method 3: EV/EBITDA implied
    ev_val = 0.0
    ev = line_items.get("enterprise_value")
    ev_ebitda = line_items.get("ev_to_ebitda")
    if ev and ev_ebitda and ev_ebitda > 0:
        ev_val = calculate_ev_ebitda_value_from_metrics(
            enterprise_value=ev,
            ev_to_ebitda=ev_ebitda,
            market_cap=market_cap,
            historical_multiples=line_items.get("ev_ebitda_history"),
        )

    # Method 4: Residual income
    rim_val = 0.0
    price_to_book = line_items.get("price_to_book")
    if net_income and price_to_book and price_to_book > 0:
        rim_val = calculate_residual_income_value(
            market_cap=market_cap,
            net_income=net_income,
            price_to_book_ratio=price_to_book,
        )

    method_values = {
        "dcf": dcf_val,
        "owner_earnings": owner_earnings_val,
        "ev_ebitda": ev_val,
        "residual_income": rim_val,
    }
    weights = {
        "dcf": WEIGHT_DCF,
        "owner_earnings": WEIGHT_OWNER_EARNINGS,
        "ev_ebitda": WEIGHT_EV_EBITDA,
        "residual_income": WEIGHT_RESIDUAL_INCOME,
    }

    total_weight = sum(weights[m] for m, v in method_values.items() if v > 0)
    if total_weight <= 0:
        return None

    blended = sum(weights[m] * v for m, v in method_values.items() if v > 0) / total_weight
    methods_used = [m for m, v in method_values.items() if v > 0]
    method_gaps = {
        m: (v - market_cap) / market_cap for m, v in method_values.items() if v > 0
    }

    return ValuationResult(
        blended_value=blended,
        market_cap=market_cap,
        margin_of_safety_pct=(blended - market_cap) / market_cap,
        methods_used=methods_used,
        method_values=method_values,
        method_gaps=method_gaps,
        wacc=wacc,
        dcf_scenarios=dcf_scenarios,
        details={
            "fcf_history_len": len(fcf_history),
            "revenue_growth": revenue_growth,
        },
    )


# ── SEC / yfinance line-item adapter ───────────────────────────────────


def get_financial_line_items(ticker: str, lookback_years: int = 5) -> dict | None:
    """Pull numeric line items for the intrinsic-value math.

    Uses yfinance (free, already a ValueSleeve dependency) for the bulk of
    the data, and augments with `.info` for ratios that aren't on the
    financial statements (P/B, EV/EBITDA, interest coverage).

    Returns a dict shape consumed by `compute_blended_intrinsic_value()`:

        {
            "market_cap": float,
            "net_income": float,            # TTM
            "depreciation": float,          # TTM
            "capex": float,                 # TTM (abs value)
            "working_capital_change": float,# YoY change
            "fcf_history": list[float],     # most-recent first, up to N years
            "total_debt": float,
            "cash": float,
            "revenue_growth": float,        # YoY
            "interest_coverage": float | None,
            "debt_to_equity": float | None,
            "enterprise_value": float | None,
            "ev_to_ebitda": float | None,
            "ev_ebitda_history": list[float] | None,
            "price_to_book": float | None,
        }

    Returns None if critical fields are missing (no market cap, no FCF).
    """
    try:
        import yfinance as yf

        t = yf.Ticker(ticker)
        info = t.info or {}
        market_cap = info.get("marketCap") or info.get("market_cap")
        if not market_cap or market_cap <= 0:
            return None

        # Income statement & cash flow (annual — most-recent first in yfinance)
        financials = t.financials
        cashflow = t.cashflow
        balance = t.balance_sheet

        # Net income (TTM = most recent column)
        net_income = _first_value(financials, "Net Income")
        depreciation = _first_value(cashflow, "Depreciation And Amortization")
        capex = _first_value(cashflow, "Capital Expenditure")
        if capex is not None:
            capex = abs(capex)

        # FCF history (most-recent first)
        fcf_row = _row_values(cashflow, "Free Cash Flow")
        fcf_history = [float(v) for v in fcf_row if v is not None and not _is_nan(v)]
        if not fcf_history and net_income is not None:
            # Fallback: net income only
            fcf_history = [float(net_income)]

        # Working capital change (YoY) — best-effort from balance sheet
        working_capital_change = 0.0
        if balance is not None and getattr(balance, "shape", (0,))[0] > 0:
            cur_assets = _row_values(balance, "Current Assets")
            cur_liab = _row_values(balance, "Current Liabilities")
            if len(cur_assets) >= 2 and len(cur_liab) >= 2:
                try:
                    wc_now = (cur_assets[0] or 0) - (cur_liab[0] or 0)
                    wc_prev = (cur_assets[1] or 0) - (cur_liab[1] or 0)
                    working_capital_change = float(wc_now - wc_prev)
                except Exception:
                    pass

        total_debt = (
            _first_value(balance, "Total Debt")
            or _first_value(balance, "Long Term Debt")
            or info.get("totalDebt")
        )
        cash = (
            _first_value(balance, "Cash And Cash Equivalents")
            or _first_value(balance, "Cash Cash Equivalents And Short Term Investments")
            or info.get("totalCash")
        )

        revenue_growth = info.get("revenueGrowth") or info.get("earningsGrowth")

        return {
            "market_cap": float(market_cap),
            "net_income": float(net_income) if net_income is not None else None,
            "depreciation": float(depreciation) if depreciation is not None else None,
            "capex": float(capex) if capex is not None else None,
            "working_capital_change": float(working_capital_change),
            "fcf_history": fcf_history,
            "total_debt": float(total_debt) if total_debt is not None else None,
            "cash": float(cash) if cash is not None else None,
            "revenue_growth": float(revenue_growth) if revenue_growth is not None else None,
            "interest_coverage": info.get("interestCoverage") or info.get("interest_coverage"),
            "debt_to_equity": info.get("debtToEquity"),
            "enterprise_value": info.get("enterpriseValue") or info.get("enterprise_value"),
            "ev_to_ebitda": info.get("enterpriseToEbitda") or info.get("enterprise_to_ebitda"),
            "ev_ebitda_history": None,
            "price_to_book": info.get("priceToBook"),
        }
    except Exception as exc:
        log.warning(f"get_financial_line_items({ticker}) failed: {exc}")
        return None


def _first_value(df, label: str) -> float | None:
    """Return the most-recent value for a row label, or None."""
    if df is None or getattr(df, "shape", (0,))[0] == 0:
        return None
    try:
        if label in df.index:
            series = df.loc[label]
            val = series.iloc[0] if hasattr(series, "iloc") else series
            if val is None or _is_nan(val):
                return None
            return float(val)
    except Exception:
        return None
    return None


def _row_values(df, label: str) -> list:
    """Return all values for a row label, most-recent first."""
    if df is None or getattr(df, "shape", (0,))[0] == 0:
        return []
    try:
        if label in df.index:
            series = df.loc[label]
            return list(series.values)
    except Exception:
        return []
    return []


def _is_nan(v) -> bool:
    try:
        import math as _m

        if v is None:
            return True
        return _m.isnan(float(v))
    except Exception:
        return False
