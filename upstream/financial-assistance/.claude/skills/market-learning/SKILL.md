---
name: market-learning
description: Learns from market conditions and notes down ONLY high-level strategic information affecting markets
---
# Market Learning Skill

This skill is used to document important market events, trends, and facts that will have an effect on markets (both good and bad). 

When invoked:
0. Read `graphify-out/wiki/index.md` to load the current community clusters and understand what macro themes and lessons are already captured. Use this to avoid duplicating existing insights and identifying gaps.
1. Analyze current market events and perform market research based on the request.
2. Filter the research to strictly note down **ONLY high-level strategic information** and explicitly identify **which specific sectors have tailwinds** based on current macro conditions.
   - Do NOT memorize day-to-day informative facts, as this will result in too much information to process.
3. Use the trading account and lessons learned from the `adaptive-trading` skill (`.claude/skills/adaptive-trading/SKILL.md`) to contextualize and enhance the market learning.
4. Append these strategic learnings to `memory.md` at `memory/market-learning/memory.md` (relative to the project root `/home/herbert/financial-assistance/`).
   - **CRITICAL FORMATTING:** When appending to the Strategic Insights History, always include a clear `Sector Tailwinds: [Sector(s)]` tag so the trading assistant can easily parse it for stock selection.
5. Ensure `memory.md` accurately tracks historical and current strategic facts to inform future trading decisions.

## FundManager Constraint: No ETFs

**This is a fund-manager system that holds individual stocks only.** When identifying
sector tailwinds, name **specific stocks** (e.g., "energy tailwind → XOM, CVX, COP")
rather than sector ETFs (e.g., "XLE"). The system buys single names, not wrappers.

- ✅ Acceptable: `Sector Tailwinds: Technology (NVDA, MSFT, GOOGL), Energy (XOM, CVX)`
- ❌ Not acceptable: `Sector Tailwinds: XLK, XLE`

If a sector has no clear single-stock leader, surface the top 2-3 names by market cap
in that sector instead of falling back to an ETF. The adaptive-trading skill will
screen for these names via `stockAnalyst`.

Rationale: direct ownership eliminates ETF expense ratio (~10-30 bps), tracking error
(~5-50 bps), and fund-flow noise. Diversification is earned by holding 8-12 uncorrelated
single names, not by buying a wrapper. The system may still short sector ETFs (XLE,
XLF, XLK) as **hedges** during macro events — but these are not "positions" in the
book, they are temporary risk-management overlays sized to neutralize book beta.
