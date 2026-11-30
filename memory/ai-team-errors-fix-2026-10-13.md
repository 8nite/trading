---
title: AI Team page errors audit + fixes (snapshot shape mismatch, nightly TZ, CSS tones)
date_modified: 2026-10-13
tags: [ai-team, snapshot, decisions, ingest, css, deploy]
status: active
related: [ai-team-review-2026-10-03, ai-team-adjudicator-2026-10-03, ai-team-fixes-2026-09-09]
---

# AI Team errors audit + fixes — 2026-10-13

Live `/ai-team` (783KB HTML) rendered structurally fine — every red item was
data/content, not a page crash. Root-caused each visible error class:

## Root causes (all: snapshot written against API shapes that don't exist)

Upstream `~/financial-assistance/scripts/ai-team/snapshot.py` never matched
the dashboard APIs it consumes, so EVERY decision row carried false errors:

1. **Positions "flat book" CONFLICT (every row)**: matched job id (`mt4`)
   against exposure display labels (`MT4 Signals`) → never hit; plus read a
   `legs` key that `/api/exposure` never returns (aggregates only). Fixed:
   map id→label, slice legs from `topSymbols` by label, direction from
   netQty sign; missing source now reports ABSENT instead of flat.
2. **Market "REPORT ABSENT" (every row)**: read `groups[].items[]` /
   `change_pct`; real shape is `groups[].quotes[]` / `changePct`. Fixed.
3. **Health "REPORT ABSENT" (every row)**: expected `sources` dict with
   `runtime.bars`; real shape is a LIST of `{id,status,detail}` (detail
   carries strategies/signals_active/open_positions/stale_symbols). Fixed.
4. **Actions "TRUNCATED, header says N but lists 5"**: header wording now
   "N open action item(s) total; first 5 listed below".
5. **Nightly briefs always fallback ("stale file", 3 red cards/day)**:
   `emit-brief.py today()` is UTC; nightly heal runs 20:xx ET (= 00:xx UTC
   next day) while the agent correctly stamps the ET date. Added
   `business_today()` (America/New_York) + `is_fresh_date()` accepting
   either. Verified: fm/hsi snapshots now list real legs, market 8-10
   quotes, health 7 sources.

## Dashboard fixes (deployed `ai-team-fix-20261013`)

- `app/globals.css`: added missing `.muted/.up/.down` text-tone rules —
  ~150 dimmed-text usages (incl. journal ret/α, FM stats) rendered bright.
- `components/ApprovalQueue.tsx`: no longer returns null while settings
  load (card vanished on slow fetch); shows loading state instead.
- `app/api/ingest/[type]/route.ts`: `variant`/`rules_hash` `"-"` sentinel
  normalized to absent at ingest.
- `lib/ai-team.ts`: `getDecisions`/`getBriefs` fail-soft (legacy `"-"` →
  null, missing arrays → `[]`) so one malformed doc can't 500 the page.
- `tests/ai-team-readers.test.ts`: 2 tests. Full suite 186 pass, `tsc` clean.

## Deliberately NOT touched (operator/trading judgment, upstream systems)

- MT4 WTI 10% WR / SPX500 rollback-gate trip (5th day) / store 0-byte
  truncation watch / 100%-synthetic feed — live-system matters.
- HSI stale SUBMITTED order 8407749, FM concentration (INGR 47%/NFG 38%).
- `/api/ai-team/{approvals,decisions}` 401 without key + `/executions`
  405 on GET are by design (key-gated host endpoints; UI uses SSR reads).

## Security note

`DASHBOARD_PASSWORD` value appeared in harness tool output during this
session (via `grep k8s/secret.yaml`, gitignored but plaintext on disk).
Recommend rotating it: update k8s `dashboard-secret`, redeploy.
