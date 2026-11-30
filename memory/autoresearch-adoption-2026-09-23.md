---
title: Autoresearch adoption — install, rails, Phase 1 trial
date_modified: 2026-09-23
tags: [autoresearch, ai-team, loops, guardrails, vitest, regression, opencode, coverage]
status: active
related: [ai-team-dashboard-2026-08-04, ai-team-llm-decisions-2026-08-08, ai-team-fixes-2026-09-09, system-workflows-pipelines-2026-09-19, k8s-deploy-2026-07-22]
---

# Autoresearch adoption (2026-09-23)

Claude Autoresearch (`uditgoenka/autoresearch`, Karpathy-loop generalized:
Modify → Verify → Keep/Discard, git as memory, TSV logging) installed for
OpenCode. Study + full command mapping was done 2026-09-23 (plan-only
session); this doc records the install, the mandatory rails, and the
Phase 1 read-only trial.

## Install (Phase 0, done)

- `./scripts/install.sh --opencode --global` from a `--depth 1` clone
  (`/tmp/opencode/autoresearch`, since removed).
- Installed version **2.2.2**: `~/.config/opencode/skills/autoresearch/SKILL.md`
  + 14 commands in `~/.config/opencode/commands/` with underscore naming:
  `/autoresearch`, `/autoresearch_plan`, `/autoresearch_debug`,
  `/autoresearch_fix`, `/autoresearch_security`, `/autoresearch_ship`,
  `/autoresearch_scenario`, `/autoresearch_predict`, `/autoresearch_learn`,
  `/autoresearch_reason`, `/autoresearch_probe`, `/autoresearch_improve`,
  `/autoresearch_evals`, `/autoresearch_regression`.
- **No hook parity on OpenCode**: scout-block / privacy-block /
  dangerous-cmd-block / simplify-gate are Claude-Code-only. The rails below
  compensate manually. Re-check parity on every autoresearch upgrade.

## Rails (mandatory for every loop — no exceptions)

**Scope denylist** (never in `Scope:`, never read into context, never modified):
`systems/**` (vendored mirrors — host dirs canonical), `.env*`,
`dashboard-secret`, `*.key`, `*.pem`, `~/.ai-team/`, host paths
(`~/financial-assistance/**`, `~/signal-algo-trade/**`,
`~/prediction-market/**` — read their memory, never their code from here).

**Verify blocklist** (safety screen before every loop's iteration 0):
no `rm -rf`, no `curl|sh`, no credential echo, no outbound writes, no
`kubectl apply/set image`, no `docker push`, no trading-pipeline triggers
(host crons, `trading-cron.sh`, `social-signals.py` publishes).

**Approved Verifies** (local, fast, mechanical, output a number):
`npx vitest run` (pass count), `tsc --noEmit` (error count),
`next build` (0/1 + bundle bytes), `next lint` (warning/error counts).
Live endpoints (`/api/health`, `/api/actions` cold fan-out 5–13s) are NOT
Verifies — probe-sensitive, too slow, too noisy.

**Loop rules**: dashboard-only paths (`app/ lib/ components/ tests/`
minus denylist); scratch branch, never `main`; bounded (`Iterations: ≤25`);
always a `Guard:` (`vitest run` and/or `tsc --noEmit`); registry /
decision-rules / execution-path changes go via `reason` → human approval,
never direct loop mutation; strategies/promotions NEVER loop targets
(M1–M4 gates own that). Deploys never `--auto` (`ship --checklist-only`;
yaml pins tag — tag-first-then-apply per [[k8s-deploy-2026-07-22]]).

## Phase 1 trial (read-only, 2026-09-23)

Followed the `plan` protocol for pilot candidate (a) with zero mutations:

```
/autoresearch
Goal: reduce vitest failure count to zero (then grow coverage)
Scope: tests/** lib/** app/** (minus Scope denylist above)
Metric: failing-test count (lower_is_better)
Verify: npx vitest run 2>&1 | awk '/Tests/{print $2}'   # "115 passed" → 115
Guard: tsc --noEmit
Iterations: 15
```

- Dry-run Verify result: **15 files / 115 tests, all pass, ~23.5s**
  (baseline iteration 0 whenever the loop runs for real).
- Note: current failure count is already 0, so the loop's first real use is
  either coverage-growth (needs a coverage Verify, e.g. `vitest run
  --coverage` pass rate) or parked until failures appear. `fix` (auto-stops
  at zero errors) is the right command when failures do appear.

## Command map (short — full mapping in the 2026-09-23 session)

Adopt now: `plan`, `probe`, `predict`, `reason` (registry debates),
`scenario --format test-scenarios` (detector edge cases → vitest),
`evals` (loop TSVs + `ai_fix_audit`), `learn` (our frontmatter format),
`security` read-only (no `--fix` on auth), `regression --select full`
(pre-deploy gate), `ship --checklist-only` (k8s drill). Defer: `improve`.
Never: unbounded loops, auto-ship, strategy optimization.

## Phase 2 pilot — coverage loop (2026-09-23, branch `autoresearch/coverage-pilot`)

First real loop, 2 bounded iterations + baseline. Log:
`autoresearch/loop-260923-0150/coverage-results.tsv`.

- **Verify** (final): `npx vitest run --coverage --retry 2` → Lines %,
  higher_is_better. **Guard**: `tsc --noEmit` (must pass; 1 rework used).
- **Result**: 52.81 → 53.22 → **54.42** (+1.61pp). Iter 1:
  `tests/hsi-social.test.ts` (+5, file 0→100% lines). Iter 2:
  `tests/social.test.ts` (+8, file 3.44→93.1% lines). 128/128 pass,
  tsc clean. Kept 2/2, reverted 0.
- Mock pattern that transfers: `vi.mock("@/lib/mongo")` + chainable
  cursor fake (`find→sort/limit→toArray/next`), copied from
  `tests/stocks-ingest.test.ts`. Next targets: `stocks.ts` (18%),
  `market.ts` (20.5%), `fm-oversight.ts` (31.6%). `mongo.ts` (2.5%)
  needs a live-mongo strategy — skip until then.

**Findings (do not rediscover)**:

1. `VAL-OVERSIGHT-070` (`tests/oversight.test.ts`) is timing-flaky under
   `--coverage` (~50%: uses real `new Date()` hour-ago boundary, no fake
   timers). Fails single-file AND full-suite, with AND without loop
   changes → pre-existing, not a regression. `--retry 2` is the documented
   noise handling. Real fix (fake timers / widen margin) is a queued
   follow-up, not a loop iteration.
2. `--retry` may UNDERSTATE absolute coverage: when the flake triggers,
   the retried file contributes only retried-test lines (exposure.ts
   74→44 in retry runs). Deltas within one config stay valid; do not
   compare across configs (an early 54.42 no-retry reading was superseded
   for exactly this reason — same number, different meaning).
3. `npm i` is broken in this env (`edgesOut` arborist crash, deterministic
   across retries; registry PONGs fine). Workaround: `--legacy-peer-deps`.
   `@vitest/coverage-v8` major MUST match vitest major (v5 auto-installed
   first, repinned to 4.1.11). Dep lives on the pilot branch only
   (`package.json`/`package-lock.json` modified) — merge decision pending.
4. Sibling-convention check before "fixing" source: `lib/social.ts` lets
   `getDb()` propagate and only `.catch()`es cursor chains — hsi-social.ts
   matches, so the test was corrected, not the source. Check convention
   before changing error paths.
5. Loop economics: ~40s/Verify run (coverage), ~3 runs/iteration with
   flake retries. Fine for files with dedicated deterministic tests;
   noisy-global-metric iterations are not worth grinding — pivot metric
   or deflake first.

## Phase 2 round 2 — loop continues (2026-09-23, branch `autoresearch/coverage-2`)

Merged round 1 to main first (2 experiment commits + deflake + coverage-v8
devDep commit; main green 128/128). Round-2 log:
`autoresearch/loop-260923-0635/coverage-results.tsv`.

- **Result**: 55.93 → 57.71 → 59.13 → **59.91** (+3.98pp, 3/3 keep).
  Iter 3: `tests/stocks-mongo.test.ts` (mongo-first branches 18→52%,
  +7 tests). Iter 4: `tests/market.test.ts` (aggregation+breadth, +2).
  Iter 5: `tests/fm-oversight.test.ts` (pure mappers + fail-soft, +6).
  143/143 pass, tsc clean throughout.
- **Diminishing**: +1.78 → +1.42 → +0.78. Remaining low files need
  heavier setups (`mongo.ts` 2.5% needs live mongo; sqlite fallbacks need
  the 132MB read) — stop blanket loop after 1–2 more max, then targeted
  `fix` mode / per-PR `regression` gating instead.
- **Deflake root cause** (VAL-OVERSIGHT-070): NOT assertion boundary, NOT
  fake-timer territory — **5s test timeout under full-suite + coverage
  contention**. Each `getActionItems` call burns ~1–2s on the sqlite
  stocks leg (132MB) + HSI file scan. Fix: stub `cachedHSISummary` +
  `cachedStocksSummary` in `tests/oversight.test.ts` (no assertions touch
  those items). File time 27s→13s, full-suite + coverage 3/3 clean, and
  the true total lifted 54.42→55.93 (exposure lines restored). Fake timers
  would NOT have fixed this — wall-clock I/O was the sink.
- **Loop surfaced 2 display-only source quirks** (documented in
  `tests/fm-oversight.test.ts` QUIRK comments, source untouched):
  explicit-null threshold → `Number(null)=0` instead of 0.45 default;
  lesson emptiness-check trims but returns untrimmed. Human to triage.
- **Coverage text table omits some per-file rows** (market.ts row absent
  post-cover). Total metric unaffected; use json reporter if per-file
  numbers are ever load-bearing.

## Phase 2 round 3 — merge, more iterations, quirk fixes (2026-09-23)

Branch `autoresearch/coverage-3`, log
`autoresearch/loop-260923-1045/coverage-results.tsv`.

- **Merge**: round 2 → main (fast-forward, main green), then branched again.
- **Deflake part 2**: the same 5s timeout tripped once more under heavier
  (20-file) contention — stubs cut time but not tail risk. Added
  `vi.setConfig({ testTimeout: 20000 })` to `tests/oversight.test.ts`
  with rationale comment. Full-suite + coverage green since.
- **Result**: 59.91 → 60.87 → **60.91** (2 keeps + 1 fix-keep).
  Iter 6: `tests/fm-oversight-readers.test.ts` (dual-db merge/dedupe/limit,
  +5 tests, +0.96). Iter 7 (fix-type): null-threshold→default + trimmed
  lesson in `lib/fm-oversight.ts`, QUIRK tests converted to regression
  locks (+0.04 — success was behavior+green, not metric).
- Cumulative all rounds: **52.81 → 60.91 (+8.1pp), 8 keeps, 0 discards**,
  148 tests (was 115), tsc clean throughout.
- **Stop signal**: remaining low files need live-mongo (`mongo.ts` 2.5%)
  or read the 132MB sqlite per call; per-iteration gains now <1pp.
  Recommendation: merge round 3, retire the blanket loop, switch to
  per-PR `regression` gating + targeted `fix` mode.

