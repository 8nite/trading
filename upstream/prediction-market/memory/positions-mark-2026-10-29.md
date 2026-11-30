---
title: Positions mark_mid_cents (engine v4.51)
date_modified: 2026-10-29
tags: [polymarket, engine, positions, unrealized, api]
status: active
related: [INDEX]
---

# Positions `mark_mid_cents` — engine v4.51-pos-mark

`GET /api/engine/positions` rows gained `mark_mid_cents`: live book mid in
the row's side terms (UP-space `mark_mid()` mirrored for DOWN), `None` when
unquoted or no runtime (tests/degraded). Read-only, O(1) per row
(`window_copy` + single-token book lookup) — no state deep-copy, no DB, no
venue. Consumer: trading-dashboard open-positions unrealized column
(`(mark − avg)/100 × shares`).

Deployed 2026-10-29 (planned restart, pilot halted; positions/cash durable in
SQLite, recovery contract held). Prior image `v4.50-mirror-slotfix`.
