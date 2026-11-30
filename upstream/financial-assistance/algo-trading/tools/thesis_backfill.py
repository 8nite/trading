#!/usr/bin/env python3
"""Backfill thesis files for existing Value sleeve holdings.

For each Value-sleeve position:
  1. Pull live data from Alpaca (qty, entry, current, P&L)
  2. Pull sleeve tag from MongoDB position_sleeve_tags
  3. Generate a thesis file at memory/trading-journal/thesis/{TICKER}.md
  4. Run financial_rigor.py calc/verify-market-cap on key numbers
  5. Mark narrative fields as TBD for human/LLM enrichment

Does NOT fabricate thesis content. Honest C-rated templates.
Idempotent: skips tickers that already have a thesis file.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Project paths
ROOT = Path("/home/herbert/financial-assistance")
ALGO = ROOT / "algo-trading"
THESIS_DIR = ROOT / "memory" / "trading-journal" / "thesis"
SYSTEM_REVIEWS = ROOT / "memory" / "trading-journal" / "system-reviews"
THESIS_DIR.mkdir(parents=True, exist_ok=True)
SYSTEM_REVIEWS.mkdir(parents=True, exist_ok=True)

# Make algo-trading importable
sys.path.insert(0, str(ALGO))
from dotenv import load_dotenv
load_dotenv(ALGO / ".env")

import requests
from db.mongo import get_collection


def get_alpaca_positions() -> dict:
    """Fetch all open positions from Alpaca, keyed by ticker."""
    base = os.getenv("APCA_API_BASE_URL", "https://paper-api.alpaca.markets/v2").rstrip("/")
    key = os.getenv("APCA_API_KEY_ID") or os.getenv("ALPACA_API_KEY")
    secret = os.getenv("APCA_API_SECRET_KEY") or os.getenv("ALPACA_SECRET_KEY")
    r = requests.get(
        f"{base}/positions",
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
        timeout=15,
    )
    r.raise_for_status()
    return {p["symbol"]: p for p in r.json()}


def get_value_sleeve_tickers() -> dict:
    """Read position_sleeve_tags, return {ticker: {sleeve, score}} for Value sleeve."""
    out = {}
    coll = get_collection("position_sleeve_tags")
    # Get latest tag per ticker
    for d in coll.find().sort("ts", -1):
        t = d.get("ticker")
        if t and t not in out:
            out[t] = {"sleeve": d.get("sleeve"), "score": d.get("score", 0), "ts": d.get("ts")}
    return {t: v for t, v in out.items() if v.get("sleeve") == "Value"}


def run_rigor_calc(expr: str) -> str:
    """Run financial_rigor.py calc, return the result line or 'N/A' on failure."""
    try:
        result = subprocess.run(
            [
                sys.executable,
                str(ALGO / "tools" / "financial_rigor.py"),
                "calc",
                "--expr", expr,
            ],
            capture_output=True, text=True, timeout=10,
        )
        for line in result.stdout.splitlines():
            if line.strip().startswith("Exact:"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return "N/A"


def render_thesis(ticker: str, pos: dict, sleeve_meta: dict) -> str:
    """Render a thesis file template. Honest about unknowns."""
    qty = float(pos.get("qty", 0))
    entry = float(pos.get("avg_entry_price", 0))
    current = float(pos.get("current_price", 0))
    mkt_val = float(pos.get("market_value", 0))
    pnl = float(pos.get("unrealized_pl", 0))
    pnl_pct = float(pos.get("unrealized_plpc", 0)) * 100
    score = sleeve_meta.get("score", 0)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Exact arithmetic via financial_rigor
    mv_exact = run_rigor_calc(f"{current} * {qty}")
    cost_basis_exact = run_rigor_calc(f"{entry} * {qty}")
    pnl_exact = run_rigor_calc(f"{mv_exact} - {cost_basis_exact}") if mv_exact != "N/A" and cost_basis_exact != "N/A" else "N/A"

    return f"""---
title: "{ticker} — Value Sleeve Thesis (Backfilled)"
date: {today}
tags:
  - thesis
  - value-sleeve
  - backfilled
ticker: {ticker}
sleeve: Value
status: backfilled
info_richness: C
---

# {ticker} — Value Sleeve Thesis

> **Backfill notice (2026-06-27):** This thesis was generated retroactively from
> live position data after the AI Berkshire × FundManager port. Narrative
> fields (original thesis, hypotheses, red lines) are marked TBD and should
> be filled in on the next quarterly review (cron: thesis-review).
>
> Information richness rating: **C** — no historical research note, no
> management commentary captured. All judgments below are placeholders.

## Position Snapshot (as of {today})

| Field | Value | Source |
|---|---|---|
| Quantity | {qty:.4f} | Alpaca |
| Avg entry | ${entry:.2f} | Alpaca |
| Current | ${current:.2f} | Alpaca |
| Market value | ${mkt_val:.2f} | Alpaca |
| Cost basis | {cost_basis_exact} | financial_rigor.calc (exact) |
| Unrealized P&L | ${pnl:.2f} ({pnl_pct:+.2f}%) | Alpaca |
| P&L exact | {pnl_exact} | financial_rigor.calc (exact) |
| Sleeve score at tag | {score:+.3f} | position_sleeve_tags |

## Sleeve Tag

- **Sleeve:** Value (90-180d hold horizon, mean-reversion / long-term)
- **Score at last tag:** {score:+.3f}
- **Tag timestamp:** {sleeve_meta.get("ts", "unknown")}

## Original Thesis (TBD)

> [TBD — to be filled by LLM (DeepSeek V4 Pro, max variant) or human
> on next review. Required: 200-word explanation of why this was bought,
> in plain English, including the specific margin-of-safety thesis.]

## 3-7 Falsifiable Hypotheses (TBD)

> [TBD — to be filled. Each hypothesis should be a yes/no claim
> phrased with a specific date and a specific number, not a wish.
> Example: "Q4 2026: gross margin returns to ≥42% (vs current X%)".]

- [ ] Hypothesis 1: _TBD_
- [ ] Hypothesis 2: _TBD_
- [ ] Hypothesis 3: _TBD_

## Red Lines (TBD)

> [TBD — events that, if they occur, force a sell regardless of price.
> Examples: CEO departure, FCF turns negative 2 quarters in a row,
> moat indicator X drops below Y, debt/equity above Z.]

- [ ] Red line 1: _TBD_

## Valuation Anchors (TBD)

> [TBD — fill in from financial_rigor.py three-scenario output]

| Scenario | Growth | Target PE | Future EPS | Target px | Change |
|---|---|---|---|---|---|
| Bull  | TBD | TBD | TBD | TBD | TBD |
| Base  | TBD | TBD | TBD | TBD | TBD |
| Bear  | TBD | TBD | TBD | TBD | TBD |

## Health Score (Phase 5.5)

```
health = 10 − (⚫×3) − (🔴×2) − (🟡×1) − (red_line×5)
```

| Status | Count |
|---|---|
| ⚫ (broken) | _TBD_ |
| 🔴 (falsified) | _TBD_ |
| 🟡 (weakening) | _TBD_ |
| 🟢 (holding) | _TBD_ |
| Red line breaches | _TBD_ |
| **Health** | _TBD_ |

**Health → Action:**
- 9-10: Add
- 7-8: Hold
- 5-6: Hold with vigilance
- 3-4: Trim 50%
- 1-2: Sell

## Source Hierarchy (Phase 3.6 cross-validation)

- US primary: SEC EDGAR (10-K, 10-Q, 8-K)
- US secondary: macrotrends, stockanalysis
- News: yfinance, VADER-scored via `signals/news.py`

## Wikilinks

- [[ai-berkshire-adoption-2026-06-27]]
- [[fundmanager-architecture-v2-2026-06-14]]
- [[value-sleeve]]
"""


def main():
    print("=" * 60)
    print("Backfill Value-Sleeve Thesis Files (AI Berkshire port)")
    print("=" * 60)

    positions = get_alpaca_positions()
    value_tickers = get_value_sleeve_tickers()

    print(f"Alpaca positions: {len(positions)}")
    print(f"Value-sleeve tagged: {len(value_tickers)} ({list(value_tickers.keys())})")

    # Intersect: Value sleeve tag AND actually held
    targets = [t for t in value_tickers if t in positions]
    print(f"Value sleeve + actually held: {len(targets)} ({targets})")
    print()

    if not targets:
        print("No Value sleeve holdings to backfill. Exiting.")
        return

    backfilled = []
    skipped = []
    for ticker in targets:
        out_path = THESIS_DIR / f"{ticker}.md"
        if out_path.exists():
            print(f"  SKIP {ticker}: {out_path.name} already exists")
            skipped.append(ticker)
            continue
        body = render_thesis(ticker, positions[ticker], value_tickers[ticker])
        out_path.write_text(body)
        print(f"  WROTE {ticker} -> {out_path.relative_to(ROOT)}")
        backfilled.append(ticker)

    # System review summary
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    review_path = SYSTEM_REVIEWS / f"{today}-value-thesis-backfill.md"
    review_body = f"""---
title: "Value-Sleeve Thesis Backfill — {today}"
date: {today}
tags:
  - system-review
  - value-sleeve
  - thesis-tracker
  - ai-berkshire-adoption
---

# Value-Sleeve Thesis Backfill — {today}

Part of the AI Berkshire × FundManager port (2026-06-27).

## Summary

- Value sleeve holdings discovered: {len(value_tickers)}
- Currently held positions: {len(positions)}
- Backfill targets (Value AND held): {len(targets)}
- Thesis files written: {len(backfilled)} ({backfilled})
- Thesis files skipped (already exist): {len(skipped)} ({skipped})

## Holdings Backfilled

"""
    for t in backfilled:
        p = positions[t]
        review_body += f"- **{t}** — entry ${float(p['avg_entry_price']):.2f}, current ${float(p['current_price']):.2f}, P&L ${float(p['unrealized_pl']):.2f} ({float(p['unrealized_plpc']) * 100:+.2f}%)\n"

    review_body += f"""
## Information Richness

All backfilled files are rated **C** (information-scarce). The backfill
captures the quantitative snapshot (qty, entry, current, P&L, sleeve
score) using live Alpaca data + exact decimal arithmetic via
`algo-trading/tools/financial_rigor.py`.

**Narrative fields (original thesis, hypotheses, red lines, valuation
anchors) are TBD.** They require either:

1. The next quarterly thesis-review cron run with DeepSeek V4 Pro (max
   variant) enrichment, or
2. Manual fill-in by a human reading the relevant 10-K/10-Q

## Rollout

The thesis file format mirrors the `Phase 5.5: Post-Entry Thesis
Tracking` section added to `.claude/skills/adaptive-trading/SKILL.md`.

Going forward, every new BUY that enters the book will trigger thesis
file creation (no more C-rated backfills).

## Wikilinks

- [[ai-berkshire-adoption-2026-06-27]]
- [[fundmanager-architecture-v2-2026-06-14]]
"""
    review_path.write_text(review_body)
    print(f"\nSystem review: {review_path.relative_to(ROOT)}")

    print()
    print("=" * 60)
    print(f"DONE. {len(backfilled)} backfilled, {len(skipped)} skipped.")
    print("=" * 60)


if __name__ == "__main__":
    main()
