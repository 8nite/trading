#!/bin/bash
# Run freehunter-job-search skill at Hong Kong Time 9 AM, 10 AM, 11 AM
# Checks HKT time internally — immune to system DST changes.

TELEGRAM=/home/herbert/.claude/skills/telegram-notify/scripts/send_telegram.py
MEMORY_JSON=/home/herbert/.openclaw/skills/freehunter-job-search/memory.json
SNAPSHOT=/tmp/freehunter-snapshot-$(date +%s).json
POST_REPORT=/home/herbert/work-assistance/scripts/freehunter-post-report.js

HKT_HOUR=$(TZ=Asia/Hong_Kong date +%H)
HKT_TIME=$(TZ=Asia/Hong_Kong date "+%Y-%m-%d %H:%M HKT")

case "$HKT_HOUR" in
    09|10|11)
        echo "[$(date)] HKT hour=$HKT_HOUR — running freehunter-job-search"

        # Snapshot memory.json before the run
        cp "$MEMORY_JSON" "$SNAPSHOT" 2>/dev/null || echo "[]" > "$SNAPSHOT"

        cd /home/herbert/work-assistance
        OUTPUT=$(CLAUDECODE= /home/herbert/.local/bin/claude -p --dangerously-skip-permissions "/freehunter-job-search" 2>&1)
        EXIT_CODE=$?
        echo "$OUTPUT"

        if [ $EXIT_CODE -ne 0 ]; then
            python3 "$TELEGRAM" "<b>❌ Freehunter Job Search Failed</b>
Time: $HKT_TIME
Exit code: $EXIT_CODE

<code>$(echo "$OUTPUT" | tail -10)</code>"
        else
            # Send Telegram report with email bodies for newly sent jobs
            node "$POST_REPORT" "$SNAPSHOT"
        fi

        # Clean up snapshot
        rm -f "$SNAPSHOT"
        ;;
    *)
        echo "[$(date)] HKT hour=$HKT_HOUR — skipping (not 9-11 AM HKT)"
        ;;
esac
