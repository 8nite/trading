# v2026-08-02-time-exit — BTCUSD research (REJECTED — cold-start artifact, but methodology win)

**Status: REJECTED.** The time-exit looked like the first BTC win (clean inverted-U curve, PF
1.130→1.170) but was **exposed as a window-start artifact by shifted-window replication.**
The candidate is rejected; the *methodology lesson* it produced is the durable output.

## Results — original window (2025-03-03 → 2026-03-20)

| max_bars | Net | PF | note |
|---|---|---|---|
| baseline (off) | 19624 | 1.130 | reference |
| 12 (12h) | 6473 | 1.050 | too aggressive — cuts winners |
| 24 (1 day) | 7748 | 1.050 | too aggressive |
| 48 (2 days) | 21348 | 1.150 | — |
| 60 (2.5 days) | 22022 | 1.150 | — |
| **72 (3 days)** | **24833** | **1.170** | PEAK — looked real |
| 96 (4 days) | 23744 | 1.160 | — |
| 120 (5 days) | 23620 | 1.160 | — |
| 168+ | 19624 | 1.130 | converges to baseline (no trades cut) |

Clean inverted-U with peak at 72. Theory-motivated (momentum should resolve fast). Monotonic.
Looked exactly like a real edge.

## The replication that killed it (the methodology win)

| Window | baseline PF | max_bars=72 PF | verdict |
|---|---|---|---|
| 2025-03-03 → 2026-03-20 (original) | 1.130 | **1.170** | +0.04 "win" |
| 2025-04-01 → 2026-03-20 (+1mo shift) | 1.120 | **1.120** | NO-OP |
| 2025-06-01 → 2026-03-20 (+3mo shift) | 1.240 | **1.240** | NO-OP |
| 2025-05-01 → 2026-03-20 (drops Mar+Apr) | 1.180 | **1.180** | NO-OP |

On EVERY shifted window the time-exit is a complete no-op. The entire +5209 net "improvement"
on the original window came from trades that **span the 2025-03-03 start boundary** (opened late
March, the 72-bar exit fires in April). Shift the start by a month and those trades don't exist.

## Why it happened (the trap)

The backtest is **not window-decomposable**: trades spanning the start boundary behave differently
than trades fully inside the window. The original window's first ~100 bars (`i_lookback=100` H1 ≈
4 days) are warm-up; the first signals fire ~2025-03-07 and some of those early trades run long
and get cut by the 72-bar exit, producing spurious P&L that doesn't replicate once the warm-up
period is excluded by shifting the start.

**This is a new catastrophic-veto class:** a result that holds on the original window but vanishes
on a shifted window. Added to `backtest-robustness-guide.md` §4 as "Shifted-window replication".

## The codified check (the durable deliverable)

Before any candidate promotes, re-run it vs baseline on windows shifted +1mo and +3mo from the
original. If the ΔPF doesn't persist on both shifted windows → cold-start/boundary artifact → REJECT.
This would have caught the time-exit false-positive; it will catch future ones too.

## Do NOT pursue
- Time-based exits on BTC (debunked — the stalled-trade thesis was an artifact).
- Any single-window result that hasn't been shifted-window-validated.
