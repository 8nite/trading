#!/usr/bin/env python3
"""Financial Rigor Toolkit — vendored from AI Berkshire (MIT, 2026-04-07).

Source: https://github.com/xbtlin/ai-berkshire/blob/main/tools/financial_rigor.py
Upstream: xbtlin/ai-berkshire (MIT License)
Vendored: 2026-06-27 (AI Berkshire × FundManager port)

Command-line tool for verifying financial data accuracy during investment research.
Automatically called by Claude Code Skills at critical validation checkpoints.

Zero external dependencies — uses only Python stdlib (decimal, json, math, argparse).
Requires Python >= 3.7.

Usage (called automatically by Skills, no manual execution needed):
    python3 tools/financial_rigor.py verify-market-cap --price 510 --shares 9.11e9 --reported 4.65e12 --currency HKD
    python3 tools/financial_rigor.py verify-valuation --price 510 --eps 23.5 --bvps 120 --fcf-per-share 18 --dividend 2.4
    python3 tools/financial_rigor.py cross-validate --field revenue --values '{"年报": 7518, "Yahoo": 7500, "StockAnalysis": 7520}' --unit 亿
    python3 tools/financial_rigor.py benford --values '[1234, 2345, 3456, ...]'
    python3 tools/financial_rigor.py calc --expr '510 * 9.11e9'
"""

import argparse
import json
import math
import sys
from decimal import Decimal, Context, ROUND_HALF_EVEN, InvalidOperation

# ---------------------------------------------------------------------------
# Exact Decimal Engine (no floating-point drift)
# ---------------------------------------------------------------------------

_CTX = Context(prec=28, rounding=ROUND_HALF_EVEN)


def exact(value) -> Decimal:
    """Convert any numeric to exact Decimal, avoiding float traps."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    return Decimal(str(value))


def fmt_number(d: Decimal, unit: str = "") -> str:
    """Format large numbers in human-readable form (亿/万亿/B/T)."""
    v = float(d)
    abs_v = abs(v)
    if unit in ("亿", "亿元", "亿港元", "亿美元"):
        if abs_v >= 10000:
            return f"{v/10000:.2f}万亿{unit[1:] if len(unit) > 1 else ''}"
        return f"{v:.2f}{unit}"
    if abs_v >= 1e12:
        return f"{v/1e12:.2f}T"
    if abs_v >= 1e9:
        return f"{v/1e9:.2f}B"
    if abs_v >= 1e6:
        return f"{v/1e6:.2f}M"
    return f"{v:,.2f}"


# ---------------------------------------------------------------------------
# 1. Market Cap Verification (股价×总股本 vs 报告市值)
# ---------------------------------------------------------------------------

def verify_market_cap(price, shares, reported_cap, currency=""):
    """Verify market cap = price × shares, compare with reported value."""
    p = exact(price)
    s = exact(shares)
    r = exact(reported_cap)

    calculated = _CTX.multiply(p, s)
    deviation = abs(float(calculated - r) / float(r)) * 100 if r != 0 else 0

    print("=" * 60)
    print("Market Cap Verification")
    print("=" * 60)
    print(f"  Price:           {p} {currency}")
    print(f"  Shares:          {fmt_number(s)}")
    print(f"  Calculated cap:  {fmt_number(calculated)} {currency}")
    print(f"  Reported cap:    {fmt_number(r)} {currency}")
    print(f"  Deviation:       {deviation:.2f}%")
    print()

    if deviation > 5:
        print(f"  FAIL: deviation {deviation:.1f}% > 5% - check:")
        print(f"     - Are shares current (buybacks/issuances)?")
        print(f"     - Are units consistent (USD vs HKD vs CNY)?")
        print(f"     - Is price current?")
        return False
    elif deviation > 1:
        print(f"  WARN: deviation {deviation:.1f}% in acceptable range, may be price drift / share count change")
        return True
    else:
        print(f"  PASS: deviation only {deviation:.2f}%")
        return True


# ---------------------------------------------------------------------------
# 2. Valuation Metrics Verification
# ---------------------------------------------------------------------------

def verify_valuation(price, eps=None, bvps=None, fcf_per_share=None,
                     dividend=None, revenue_per_share=None):
    """Calculate and verify key valuation ratios from raw inputs."""
    p = exact(price)

    print("=" * 60)
    print("Valuation Verification")
    print("=" * 60)
    print(f"  Current price: {p}")
    print()

    results = {}

    if eps is not None:
        e = exact(eps)
        if e != 0:
            pe = _CTX.divide(p, e)
            print(f"  PE (TTM):  {p} / {e} = {pe:.2f}x")
            results["PE"] = float(pe)
            ey = _CTX.divide(e, p) * 100
            print(f"  Earnings yield: {ey:.2f}%")
        else:
            print(f"  PE: EPS is 0, cannot compute")

    if bvps is not None:
        b = exact(bvps)
        if b != 0:
            pb = _CTX.divide(p, b)
            print(f"  PB:        {p} / {b} = {pb:.2f}x")
            results["PB"] = float(pb)
            if eps is not None and float(exact(eps)) != 0:
                roe = _CTX.divide(exact(eps), b) * 100
                print(f"  ROE:       {exact(eps)} / {b} = {roe:.2f}%")
                results["ROE"] = float(roe)

    if fcf_per_share is not None:
        f = exact(fcf_per_share)
        if f != 0:
            fcf_yield = _CTX.divide(f, p) * 100
            pfcf = _CTX.divide(p, f)
            print(f"  P/FCF:     {p} / {f} = {pfcf:.2f}x")
            print(f"  FCF Yield: {fcf_yield:.2f}%")
            results["P_FCF"] = float(pfcf)
            results["FCF_Yield"] = float(fcf_yield)

    if dividend is not None:
        d = exact(dividend)
        if p != 0:
            div_yield = _CTX.divide(d, p) * 100
            print(f"  Dividend yield: {d} / {p} = {div_yield:.2f}%")
            results["Dividend_Yield"] = float(div_yield)

    if revenue_per_share is not None:
        r = exact(revenue_per_share)
        if r != 0:
            ps = _CTX.divide(p, r)
            print(f"  PS:        {p} / {r} = {ps:.2f}x")
            results["PS"] = float(ps)

    print()
    print("  All metrics use exact decimal arithmetic, no float drift")
    return results


# ---------------------------------------------------------------------------
# 3. Cross-Source Data Validation
# ---------------------------------------------------------------------------

def cross_validate(field_name, source_values: dict, unit="", tolerance_pct=2.0):
    """Compare a data point across multiple sources, flag discrepancies."""
    print("=" * 60)
    print(f"Cross-Validation: {field_name}")
    print("=" * 60)

    values = {k: exact(v) for k, v in source_values.items()}
    sources = list(values.keys())
    nums = list(values.values())

    sorted_vals = sorted(float(v) for v in nums)
    n = len(sorted_vals)
    median = sorted_vals[n // 2] if n % 2 == 1 else (sorted_vals[n//2-1] + sorted_vals[n//2]) / 2

    print(f"  Source count: {len(sources)}")
    print(f"  Reference median: {fmt_number(exact(median))} {unit}")
    print()

    all_ok = True
    for src, val in values.items():
        dev = abs(float(val) - median) / median * 100 if median != 0 else 0
        status = "PASS" if dev <= tolerance_pct else "FAIL"
        if dev > tolerance_pct:
            all_ok = False
        print(f"  {status} {src:20s}: {fmt_number(val)} {unit}  (deviation {dev:.2f}%)")

    print()
    if all_ok:
        print(f"  All sources within {tolerance_pct}% tolerance, data consistent")
    else:
        print(f"  WARN: source deviation > {tolerance_pct}%, verify discrepancy")
        print(f"     Recommended: prefer company filing / exchange disclosure")

    consensus = median
    print(f"\n  Consensus value (median): {fmt_number(exact(consensus))} {unit}")
    return {"consensus": consensus, "all_consistent": all_ok}


# ---------------------------------------------------------------------------
# 4. Benford's Law Quick Check
# ---------------------------------------------------------------------------

_BENFORD = {d: math.log10(1 + 1/d) for d in range(1, 10)}


def benford_check(values: list):
    """Quick Benford's Law check on a list of financial values."""
    print("=" * 60)
    print("Benford's Law Check (Financial Data Fabrication Screen)")
    print("=" * 60)

    digits = []
    for v in values:
        v = abs(float(v))
        if v > 0:
            sig = 10 ** (math.log10(v) - math.floor(math.log10(v)))
            d = int(sig)
            if 1 <= d <= 9:
                digits.append(d)

    n = len(digits)
    if n < 50:
        print(f"  WARN: sample size too small: {n} < 50, Benford analysis unreliable")
        return None

    counts = {}
    for d in digits:
        counts[d] = counts.get(d, 0) + 1
    observed = {d: counts.get(d, 0) / n for d in range(1, 10)}

    mad = sum(abs(observed.get(d, 0) - _BENFORD[d]) for d in range(1, 10)) / 9
    chi2 = sum((counts.get(d, 0) - _BENFORD[d] * n) ** 2 / (_BENFORD[d] * n) for d in range(1, 10))

    if mad < 0.006:
        conformity = "Close (highly conforming)"
    elif mad < 0.012:
        conformity = "Acceptable"
    elif mad < 0.015:
        conformity = "Marginally Acceptable"
    else:
        conformity = "Nonconforming (WARN)"

    print(f"  Sample size:    {n}")
    print(f"  MAD:            {mad:.6f}")
    print(f"  Chi-sq:         {chi2:.2f}")
    print(f"  Conformity:     {conformity}")
    print()

    print(f"  {'Digit':>6} {'Observed':>10} {'Benford expected':>16} {'Deviation':>10}")
    print(f"  {'-'*6} {'-'*10} {'-'*16} {'-'*10}")
    for d in range(1, 10):
        obs = observed.get(d, 0)
        exp = _BENFORD[d]
        dev = obs - exp
        flag = " WARN" if abs(dev) > 0.03 else ""
        print(f"  {d:>6d} {obs:>10.3f} {exp:>16.3f} {dev:>+10.3f}{flag}")

    print()
    is_ok = mad < 0.015
    if is_ok:
        print("  PASS: leading-digit distribution conforms to Benford's Law")
    else:
        print("  FAIL: leading-digit distribution anomalous, possible manipulation")
        print("     Note: Benford failure does not equal fraud, but warrants investigation")

    return {"mad": mad, "chi2": chi2, "conformity": conformity, "is_conforming": is_ok}


# ---------------------------------------------------------------------------
# 5. Exact Calculator
# ---------------------------------------------------------------------------

def exact_calc(expr: str):
    """Evaluate a financial expression with exact decimal arithmetic.

    Supports: +, -, *, /, (), numbers (including scientific notation).
    Whitelist-evaluated: refuses any non-arithmetic character.
    """
    print("=" * 60)
    print("Exact Calculator")
    print("=" * 60)

    allowed = set("0123456789.+-*/() eE")
    if not all(c in allowed for c in expr.replace(" ", "")):
        print(f"  REJECT: unsafe expression: {expr}")
        return None

    try:
        result = eval(expr, {"__builtins__": {}}, {})
        d_result = exact(result)
        print(f"  Expression: {expr}")
        print(f"  Result:     {fmt_number(d_result)}")
        print(f"  Exact:      {d_result}")
        return float(d_result)
    except Exception as e:
        print(f"  ERROR: {e}")
        return None


# ---------------------------------------------------------------------------
# 6. Three-Scenario Valuation
# ---------------------------------------------------------------------------

def three_scenario_valuation(current_price, current_eps, shares_billion,
                             growth_optimistic, growth_neutral, growth_pessimistic,
                             pe_optimistic, pe_neutral, pe_pessimistic,
                             years=3, currency=""):
    """Calculate three-scenario target prices with exact arithmetic."""
    print("=" * 60)
    print("Three-Scenario Valuation Model")
    print("=" * 60)

    p = exact(current_price)
    eps = exact(current_eps)
    shares = exact(shares_billion)

    scenarios = [
        ("Bull",  growth_optimistic, pe_optimistic),
        ("Base",  growth_neutral,   pe_neutral),
        ("Bear",  growth_pessimistic, pe_pessimistic),
    ]

    print(f"  Current price: {p} {currency}")
    print(f"  Current EPS:   {eps}")
    print(f"  Years:         {years}")
    print()
    print(f"  {'Scenario':12} {'Growth':>8} {'Target PE':>10} {'Future EPS':>12} {'Target px':>10} {'Change':>8}")
    print(f"  {'-'*12} {'-'*8} {'-'*10} {'-'*12} {'-'*10} {'-'*8}")

    for name, growth, pe in scenarios:
        g = exact(growth)
        target_pe = exact(pe)
        future_eps = eps
        for _ in range(years):
            future_eps = _CTX.multiply(future_eps, _CTX.add(Decimal("1"), g))
        target_price = _CTX.multiply(future_eps, target_pe)
        change = float(target_price - p) / float(p) * 100

        print(f"  {name:12} {float(g)*100:>7.0f}% {float(target_pe):>9.0f}x "
              f"{float(future_eps):>12.2f} {float(target_price):>9.1f} {change:>+7.1f}%")

    print()
    print("  All calculations use exact decimal arithmetic, fully auditable")


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Financial Rigor Toolkit - financial data verification",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s verify-market-cap --price 510 --shares 9.11e9 --reported 4.65e12 --currency USD
  %(prog)s verify-valuation --price 510 --eps 23.5 --bvps 120
  %(prog)s cross-validate --field revenue --values '{"10-K": 7518, "Yahoo": 7500}' --unit USD
  %(prog)s benford --values '[1234, 2345, 3456, ...]'
  %(prog)s calc --expr '510 * 9.11e9'
        """)

    sub = parser.add_subparsers(dest="command")

    mc = sub.add_parser("verify-market-cap", help="Verify market cap = price x shares")
    mc.add_argument("--price", type=float, required=True)
    mc.add_argument("--shares", type=float, required=True, help="Total shares outstanding")
    mc.add_argument("--reported", type=float, required=True, help="Reported market cap")
    mc.add_argument("--currency", default="", help="Currency code")

    val = sub.add_parser("verify-valuation", help="Compute and verify valuation ratios")
    val.add_argument("--price", type=float, required=True)
    val.add_argument("--eps", type=float, default=None)
    val.add_argument("--bvps", type=float, default=None, help="Book value per share")
    val.add_argument("--fcf-per-share", type=float, default=None)
    val.add_argument("--dividend", type=float, default=None, help="Dividend per share")
    val.add_argument("--revenue-per-share", type=float, default=None)

    cv = sub.add_parser("cross-validate", help="Cross-source data validation")
    cv.add_argument("--field", required=True, help="Data field name")
    cv.add_argument("--values", required=True, help="JSON: {source: value}")
    cv.add_argument("--unit", default="")
    cv.add_argument("--tolerance", type=float, default=2.0, help="Tolerance percentage")

    bf = sub.add_parser("benford", help="Benford's Law check")
    bf.add_argument("--values", required=True, help="JSON array of values")

    ca = sub.add_parser("calc", help="Exact arithmetic calculator")
    ca.add_argument("--expr", required=True, help="Arithmetic expression")

    ts = sub.add_parser("three-scenario", help="Three-scenario target price model")
    ts.add_argument("--price", type=float, required=True)
    ts.add_argument("--eps", type=float, required=True)
    ts.add_argument("--shares", type=float, required=True, help="Total shares (B)")
    ts.add_argument("--growth", nargs=3, type=float, required=True,
                    help="Three-scenario annual growth (bull base bear)")
    ts.add_argument("--pe", nargs=3, type=float, required=True,
                    help="Three-scenario target PE multiples")
    ts.add_argument("--years", type=int, default=3)
    ts.add_argument("--currency", default="")

    args = parser.parse_args()

    if args.command == "verify-market-cap":
        verify_market_cap(args.price, args.shares, args.reported, args.currency)
    elif args.command == "verify-valuation":
        verify_valuation(args.price, args.eps, args.bvps, args.fcf_per_share,
                        args.dividend, args.revenue_per_share)
    elif args.command == "cross-validate":
        values = json.loads(args.values)
        cross_validate(args.field, values, args.unit, args.tolerance)
    elif args.command == "benford":
        values = json.loads(args.values)
        benford_check(values)
    elif args.command == "calc":
        exact_calc(args.expr)
    elif args.command == "three-scenario":
        three_scenario_valuation(
            args.price, args.eps, args.shares,
            args.growth[0], args.growth[1], args.growth[2],
            args.pe[0], args.pe[1], args.pe[2],
            args.years, args.currency)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
