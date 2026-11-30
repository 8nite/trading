---
title: Orphaned Decision Engine — Non-Functional
date_modified: 2026-08-21
tags: [mt4, decision-engine, orphaned, deepcopy, non-functional]
status: active
related: [INDEX, mt4-signal-fix-2026-08-21, build-2026-07-20]
---

# Orphaned Decision Engine — Non-Functional

## What it is

The dashboard contains a server-side order decision engine consisting of:

- **`app/api/mt4/decisions/`** — a cookie-gated API route
- **`calculateOrderDecision`** in `lib/mt4.ts` — a risk-lot calculator
- **DeepCopy EAs** (`DeepCopy_REST.mq4`, `DeepCopy_Sender.mq4`, `DeepCopy_Receiver.mq4`) in the repo root

## Why it is non-functional

1. **No consumer exists.** The `/api/mt4/decisions` endpoint has no caller — no EA, no cron job, no UI component consumes it.
2. **Cookie-gated.** The endpoint requires dashboard session auth, making it inaccessible to MT4 EAs (which use API keys).
3. **Hardcoded to OPEN.** `calculateOrderDecision` always returns `action: "OPEN"` — it never decides to CLOSE or HOLD.
4. **No DeepCopy EA deployed.** The three DeepCopy EA files in the repo root point at `mt4.nexvision.cc` (k8s ns `mt4`), a separate system that is out of scope. No DeepCopy EA is installed on the live MT4 terminal.

## What this means

The decision engine is **not the fix** for the MT4 signal execution problem. Any prior claim that `/api/mt4/decisions` resolves the execution gap is incorrect. The actual fix is in `SignalTrader.mq4` v3.04+ (see the signal-api mission).

## What was done about it

- **Documented** this non-functional state here (VAL-OVERSIGHT-058/059/060).
- **Updated** `memory/INDEX.md` to remove any claim that the decision engine fixes execution.
- **Kept the code** as-is — it is not wired into any oversight surface, nor deleted. If a future consumer emerges, the infrastructure is available, but it is explicitly not deployed and not recommended for live use without significant changes (CLOSE/HOLD support, API-key auth, consumer wiring).

## Verification

```bash
# No oversight surface references the decisions endpoint
grep -r "mt4/decisions" app/ lib/ | grep -v "app/api/mt4/decisions"
# (empty — not wired into any oversight path)

# No memory doc claims it fixes execution
grep -rl "decisions.*fix\|fix.*decisions" memory/
# (empty — prior claims corrected)
```
