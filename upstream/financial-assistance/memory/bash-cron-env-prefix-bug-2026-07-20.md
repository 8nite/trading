---
date_modified: 2026-07-20
tags: [bash, cron, debug, learned-pattern, infra]
status: active
---

# Bash Inline Env-Var Prefix Doesn't Define Shell Variables — DEBUG Pattern

## The Bug (encountered 2026-07-20)

In `algo-trading/scripts/algo-trading-review.sh:76` (pre-fix):

```bash
OPENCODE_BIN="$OPENCODE" /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $REVIEW_TIMEOUT \
    $OPENCODE_BIN run --dangerously-skip-permissions -m "$MODEL" --variant "$VARIANT" \
    ...
```

The `OPENCODE_BIN="$OPENCODE"` prefix was intended to define a shell variable.
But it's actually parsed by bash as an **inline environment-variable assignment
for the `timeout` command only** — it does NOT assign to `$OPENCODE_BIN` in the
surrounding shell scope.

So on the next line of the same command, `$OPENCODE_BIN` expands to **empty**,
and `timeout` is invoked as:

```
timeout [flags] 30m run --dangerously-skip-permissions -m opencode/deepseek-v4-flash-free ...
```

→ `timeout` interprets the command name as `run` → exit 127
"failed to run command 'run': No such file or directory".

This bug shipped on 2026-05-21 and ran silently for **64 days**, producing
17+ consecutive `exit=127` failures on every Tue/Fri 16:30 ET algo-trading
review cron. No system-review markdown notes were written during that period.

## Diagnostic Heuristic

When a cron job fails with `exit=127` and the error says "failed to run command
'X'" where X is a subcommand token (like `run`, `start`, `build`, etc.) rather
than a real binary path, suspect:

1. The wrapper script's variable is empty when the binary path is referenced.
2. The path was changed (e.g. `claude` → `opencode`) and the env-var prefix
   pattern was kept by mistake.
3. `set -u` (nounset) is NOT on, so the empty expansion silently passes through.

**Always** `crontab -l` + `bash -n <script>` + a manual invocation when a
critical cron has been failing silently for >1 day.

## The Fix (applied 2026-07-20)

Replace the env-prefix with direct use of the original variable:

```bash
/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $REVIEW_TIMEOUT \
    "$OPENCODE" run --dangerously-skip-permissions -m "$MODEL" --variant "$VARIANT" \
    ...
```

Or, if exporting was actually the intent, use a proper `export` on a separate
line BEFORE the command:

```bash
export OPENCODE_BIN="$OPENCODE"
/usr/bin/timeout ... "$OPENCODE_BIN" run ...
```

## The General Rule

Inline `VAR=value command ...` syntax is for **passing env vars to one specific
command** (similar to `env VAR=value command`). It is **not** a variable
assignment. To define a variable for use in subsequent command construction,
use either:

- `VAR=value` (standalone) — defines for the rest of the shell.
- `export VAR=value` — defines + exports to child processes.

If the variable needs to be used multiple times in the same compound command
and you want to avoid `export`, just reuse the original variable, or use a
shell function.

## Verification After Fix

```bash
# Syntax check
bash -n <script>

# Manual dry-run (don't let it run opencode for real — short-circuit with env var)
DRY_RUN=1 <script>

# Inspect log within 1 cron cycle
tail -50 <log-file>
```

## Related

- [[2026-07-20-w29-issue-scan|FM-W29-01 — original report]]
- [[fundmanager-cron-wiring-2026-06-14]] — FundManager cron patterns (different script)
- [[project_cronjobs]] — full cron inventory
