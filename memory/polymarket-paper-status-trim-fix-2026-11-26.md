---
title: Paper trade "positive profit + LOST" label bug (2026-11-26)
date_modified: 2026-11-27
tags: [polymarket, dashboard, paper-trading, bug-fix, status-label, dockerignore]
status: active
related: [polymarket-bad-image-tag-2026-11-26, polymarket-paper-trades-2026-10-29, polymarket-paper-earn-2026-10-31, INDEX]
---

# Paper trade label bug: profitable TRIM exit shown as LOST (2026-11-26)

## Symptom / diagnosis
User saw rows with positive profit and a `LOST` badge, e.g.
`eth-updown-5m-1795727700`: buy 45 @ avg 29.4¢ ($13.25), sell all 45 @99¢
($44.55) at 21:18:34Z, SETTLE `outcome=UP credited=$0.00` at 21:20:00Z,
profit +$31.02, badge LOST. Same shape on `btc-updown-5m-1795727700`
(+$14.69). Engine data was correct: tape shows `CUT_UP_RISK → TRIM SELL`,
which flattened the book; the $0 credit means nothing left to redeem, not a
losing side.

## Root cause
`buildPaperTrades` (`lib/polymarket.ts`) derived status from the SETTLE row
alone: `credited > 0 ? WON : LOST`. A full exit before settlement therefore
got LOST despite positive sell proceeds.

## Fix
- `lib/polymarket.ts`: if `sellShares >= buyShares` and `buyShares > 0`, a
  `$0` settle reads `CLOSED` (exited before settlement); partial trims with
  unredeemed shares stay `LOST`.
- `app/polymarket/page.tsx`: exit cell says `settle $0 (UP, flat before
  settlement)` for CLOSED rows; footnote explains TRIM exits.
- `tests/polymarket-paper-trades.test.ts`: 2 regression tests (full trim →
  CLOSED, partial trim → LOST). 241/241 vitest, tsc clean, `npm run build`
  green.
- Deployed image tag `paper-status-fix-20261126` (bumped from
  `mirofish-decisions-20261126` in `k8s/deployment.yaml`), digest
  `sha256:f74203206564eba422dd12fa626084139ba680bfac10446fe5b4d0289c88fcf7`.
  Live verify 2026-11-27: rollout 1/1, `/api/health` all 7 sources ok,
  authed `/polymarket` shows a `CLOSED` badge on a `settle $0 (UP, flat
  before settlement)` row with +$4.43; no-sell losses still `LOST`.

## Deploy context blow-up (2026-11-26/27)
First `docker build` transferred >4.3 GB of context and was cut off; the host
filesystem then filled and all writes failed. Cause: `.dockerignore` omitted
vendored `upstream/**/.venv` (3.5 GB tree), nested `node_modules` (~700 MB)
and `*.db`/`*.sqlite`. Fix: added those patterns to `.dockerignore` — the
standalone dashboard image needs none of them. Disk was cleared by the user
2026-11-27; the rebuild then finished and deployed. See [[polymarket-bad-image-tag-2026-11-26]]
for the earlier same-session engine image-tag incident.

## Durable lesson
- Vendored subsystem trees live in this monorepo but are NOT image inputs;
  `.dockerignore` must exclude their venvs/node_modules/data or every
  dashboard deploy ships gigabytes to the daemon.
- A `$0` SETTLE credit is not a loss verdict — check whether sell legs
  flattened the book first.
