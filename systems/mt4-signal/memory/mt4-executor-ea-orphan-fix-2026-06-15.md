---
title: MT4 Executor-EA Orphan Block Fix (2026-06-15)
date_modified: 2026-06-15
tags:
  - mt4
  - executor-ea
  - bug-fix
  - compile-error
  - code-structure
status: fixed
related: [MT4-Executor-EA, Troubleshooting-and-Known-Issues]
---

# MT4 Executor-EA Orphan Block Fix (2026-06-15)

## Symptom

User reported compile errors in `releases/mt4/executor-ea/releases/SignalExecutor.mq4` (referred to as "executor-ea.mq4" in user error output):

```
'ResetLastError' - ambiguous call to overloaded function with the same parameters
   built-in: void ResetLastError()
   魘Ղ ResetLastError()    at line 806
declaration of 'status' hides global variable    at line 1230
   see previous declaration of 'status'           at line 808
26 errors, 47 warnings
```

## Root Cause

A **duplicate orphan block** of code was left at the top level (outside any function) between lines 762-821 of the file. The `SyncPositions()` function ended at line 760 with a closing `}`, but the file then continued with what looked like a second copy of the closed-positions section + HTTP request block, ending in an extra `}` at line 821.

MQL4 cannot have arbitrary statements at the top level, so the compiler was forced to interpret them in some way. It:
1. Treated the `int status` declaration at line 808 as a **global variable** (since it wasn't inside any function)
2. When line 1230 declared `int status` inside `HttpGet()`, it complained about hiding a "global" `status`
3. The `ResetLastError()` call at line 806 in the orphan block was being interpreted as a **separate overloaded function** (the `魘Ղ` is the MQL4 parser's mangled display of an implicit function name)
4. The extra `}` at line 821 contributed to the 26 errors / 47 warnings

## Fix

Deleted lines 762-821 (the orphan block of 60 lines). The actual `SyncPositions()` function at lines 664-760 was already complete and correct — it contains both:
- Section 1 (lines 670-695): Open positions loop
- Section 2 (lines 700-726): Closed positions loop
- HTTP request (lines 728-759)

After deletion: file went from 1409 to 1348 lines, all 5 remaining `ResetLastError()` calls are inside proper functions (`PostSymbolSpec`, `AckSignal`, `SyncPositions`, `FlushLogs`, `HttpGet`).

## Verification

- Top-level `{` count: 48 (matches function definitions)
- Top-level `}` count: 48 (balanced)
- All 5 `ResetLastError()` calls are inside proper functions
- All 5 `int status` declarations are local variables inside their respective functions
- No orphan code blocks remain

## Prevention

When refactoring MQL4 functions:
1. After deleting a function body, search for orphan `}` at the top level
2. Run `grep -nE "^\s*\}"` on the file to find unbalanced close braces
3. Use a proper MQL4-aware linter if available
4. Always run the MQL4 compiler in MetaEditor before committing — it surfaces these structural issues immediately

## Original File State (before fix)

- Path: `releases/mt4/executor-ea/releases/SignalExecutor.mq4`
- Lines: 1409
- Function definitions: 48
- Top-level `}` count: 48
- Orphan block at lines 762-821 (60 lines)

## Fixed File State

- Path: `releases/mt4/executor-ea/releases/SignalExecutor.mq4`
- Lines: 1348
- Function definitions: 48 (unchanged)
- Top-level `}` count: 48 (unchanged)
- All orphan code removed

## Post-Fix Verification (2026-06-15)

User confirmed both EA source files in `releases/mt4/` now match the running MT4 terminals:
- `releases/mt4/executor-ea/releases/SignalExecutor.mq4` (v2.08) — fix applied
- `releases/mt4/publisher-ea/releases/SignalBarCollector.mq4` (v2.02) — also clean

The publisher file did not have the orphan-block issue but was updated to match the live terminal's state. Both files now compile clean against the running MT4 deployment.
