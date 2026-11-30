---
date_modified: 2026-09-15
tags: [lesson, trailing-stop, order-management, exit-bug]
---

# Lesson: Trailing-stop exit submits full QTY already held by the bracket

**Symptom:** `[TRAIL] IDR sell failed: insufficient qty available for order (requested: 130, available: 0), held_for_orders=130, related_orders=e23494a8-...` — repeated every snapshot cycle on 2026-09-15 (8 log lines).

**Root cause:** `trail_profit_stops()` (`execution/orders.py:2038`) computes a trail trigger, then submits a **full-position market SELL** without checking how many shares are already committed to existing bracket/trailing legs. Alpaca held all 130 IDR shares against the bracket's related order, so a second full-qty sell is rejected (`40310000 insufficient qty available`).

**Implication:** The exit path is permanently blocked for positions with live bracket legs. IDR sat unmanaged at -0.62% while the trail tried and failed to close it.

**Fix direction:** Before submitting a trail sell, read open orders/position `held_for_orders` and either (a) submit `qty = total_qty - held_for_orders`, (b) cancel the bracket legs first, or (c) skip when a same-side exit order already exists for the day (the existing dedup only checks `col_orders` records, not live Alpaca held qty).

**Related:** [[system-reviews/2026-09-15]], [[execution/orders.py]], [[trades/2026-09-15-IDR]]