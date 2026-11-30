---
title: DeepCopy REST EA Lot Sizing and Loop Prevention Fixes
date_modified: 2026-09-02
tags: [mt4, deepcopy, sizing, lot-ratio, balance, loop-prevention]
---

## Summary
Updated `mt4/DeepCopy_REST.mq4` (v1.07):
1. Scales lot size by ratio to account balance (0.04 lots per 2,350 balance).
2. Fixed multiple logic flaws that caused orders to open and close in loops or re-open continuously when closed.

## Fixes Implemented (v1.07)
- **Account History Deduplication (`IsMasterInHistory`)**: Dynamically verifies if a local order for the master ticket already exists in `MODE_HISTORY`. If found, it journals the ticket in `g_closed[]` to prevent re-opening trades closed manually by the trader or broker.
- **`FindLocal` Prefix Matching**: Replaced strict `OrderComment() == tag` with `StringFind(OrderComment(), tag, 0) == 0` to prevent duplicate opens when brokers append execution tags (e.g. `[sl]`, `/ticket`).
- **Pre-Snapshot Reconcile**: Reconciles vanishing orders before re-snapshotting active positions in `ManageCopies()`.
- **Protected `feedOK` Handshake**: `SyncFromJSON()` now returns `bool`. If the API response body has parse or bracket errors, `feedOK` stays `false`, preventing `MirrorMasterClose` from wiping all open positions on malformed data.
- **Soft SL Grace Period**: Added a 10-second minimum age check before evaluating Soft SL to prevent the initial broker entry spread from instantly tripping stop-loss on market execution.
- **JSON Parser Whitespace Tolerance**: `JStr()` and `JNum()` now handle spaces and whitespace around colons.
- **`PipPoint()` Gold Adjustment**: Corrected 1 pip calculation for 2-digit Gold (`XAUUSD`) to 0.10.
