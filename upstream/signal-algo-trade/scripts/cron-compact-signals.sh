#!/bin/sh
# signals.jsonl weekly compaction — runs inside a busybox pod with the PVC mounted.
# Invoked by k8s CronJob `signals-compactor` (weekly, Sun 04:00 UTC).
#
# Safety properties:
#   1. Backs up + MD5-verifies before touching the live file.
#   2. Skips compaction if file is already small (< MIN_BYTES AND < MIN_LINES).
#   3. Only replaces the live file if compacted output passes sanity checks.
#   4. ALWAYS exits cleanly — caller (CronJob) guarantees signal-api scale-back-up.
#   5. Prunes old backups beyond KEEP_BACKUPS (PVC is 1Gi).
#
# Real file schema (verified against production 2026-06-18):
#   bar:     {"type":"bar_upserted","timestamp":"...","bar":{"symbol":"XAUUSD","timeframe":"M1",...}}
#   signal:  {"type":"signal_published"|"signal_acknowledged","timestamp":"...","signal":{...}}
#   position:{"type":"position_upserted","timestamp":"...","position":{...}}
#   log:     {"type":"log_entry","timestamp":"...","log":{...}}
#
# Rules (from memory/signals-jsonl-compaction-procedure-2026-06-15.md):
#   - bars:    keep last 1000 per (symbol,timeframe) — extract from "bar":{...}
#   - signals: keep ALL
#   - positions: keep ALL
#   - logs:    keep last LOG_PRUNE_HOURS only
#   - other:   keep ALL
#
# DO NOT use raw `tail -N` — starves 500-bar lookback warmup.

set -eu

# All timestamps in signals.jsonl are UTC. mktime() interprets its arguments in
# the process timezone, so force UTC — otherwise log pruning drifts by the host
# TZ offset (e.g. EDT = -4h keeps 4h more logs than intended, or worse).
export TZ=UTC

DATA="${DATA_DIR:-/data}"
INFILE="$DATA/signals.jsonl"
MIN_BYTES=${MIN_BYTES:-5000000}        # 5MB
MIN_LINES=${MIN_LINES:-10000}          # 10k lines (SOP threshold)
KEEP_BACKUPS=${KEEP_BACKUPS:-4}        # keep last 4 weekly backups
LOG_PRUNE_HOURS=${LOG_PRUNE_HOURS:-1}  # keep last 1h of log entries
BAR_KEEP=${BAR_KEEP:-1000}             # bars per (symbol,timeframe) bucket

log() { printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

# ── Preflight ──────────────────────────────────────────────────────────────
[ -f "$INFILE" ] || { log "ERROR: $INFILE not found — aborting"; exit 1; }

IN_SIZE=$(wc -c < "$INFILE")
IN_LINES=$(wc -l < "$INFILE")
log "input: $INFILE  size=${IN_SIZE}B  lines=${IN_LINES}"

if [ "$IN_SIZE" -lt "$MIN_BYTES" ] && [ "$IN_LINES" -lt "$MIN_LINES" ]; then
  log "SKIP: below both thresholds (${IN_SIZE}B < ${MIN_BYTES}B AND ${IN_LINES} < ${MIN_LINES}). No compaction needed."
  exit 0
fi

# ── Step 1: Backup + MD5 verify ────────────────────────────────────────────
BK_TS=$(date -u +%Y%m%dT%H%M%SZ)
BK="$DATA/signals.jsonl.backup.$BK_TS"
log "backup → $BK"
cp "$INFILE" "$BK"

IN_MD5=$(md5sum "$INFILE" | awk '{print $1}')
BK_MD5=$(md5sum "$BK" | awk '{print $1}')
if [ "$IN_MD5" != "$BK_MD5" ]; then
  log "ERROR: backup MD5 mismatch (in=$IN_MD5 bk=$BK_MD5) — aborting, live file untouched"
  rm -f "$BK"
  exit 1
fi
log "backup OK (md5=$IN_MD5)"

# ── Step 2: Compaction ────────────────────────────────────────────────────
NOW_EPOCH=$(date -u +%s)
CUTOFF=$((NOW_EPOCH - LOG_PRUNE_HOURS * 3600))
OUT="$DATA/signals.compacted.$BK_TS.jsonl"
log "compacting (log cutoff=$(date -u -d @"$CUTOFF" +%Y-%m-%dT%H:%M:%SZ), bar keep=$BAR_KEEP) → $OUT"

# Field extraction helpers:
#   get_bar_key: pulls "symbol":"X","timeframe":"Y" from the bar object. We anchor
#     on the FIRST occurrence after "bar":{ to avoid matching signal/position symbols.
#   parse_iso: ISO8601 (with optional fractional seconds) → epoch via mktime.
awk -v outfile="$OUT" -v cutoff="$CUTOFF" -v bar_keep="$BAR_KEEP" '
# Convert "YYYY-MM-DDTHH:MM:SS[.fff]Z" to epoch seconds. Drop fractional part.
function parse_iso(ts,    d, ymd, hms) {
  sub(/\.[0-9]+/, "", ts)        # strip fractional seconds
  gsub(/[TZ]/, " ", ts)
  split(ts, d, " ")
  split(d[1], ymd, "-")
  split(d[2], hms, ":")
  return mktime(ymd[1] " " ymd[2] " " ymd[3] " " hms[1] " " hms[2] " " hms[3])
}
# Extract "symbol":"X" and "timeframe":"Y" from the substring starting at "bar":
function bar_key(line,    barpart, sym, tf) {
  # Slice from "bar":{ onwards so we only look inside the bar object
  if (match(line, /"bar":\{/)) barpart = substr(line, RSTART)
  else barpart = line
  sym=""; tf=""
  if (match(barpart, /"symbol":"[^"]+"/)) sym=substr(barpart,RSTART+10,RLENGTH-11)
  if (match(barpart, /"timeframe":"[^"]+"/)) tf=substr(barpart,RSTART+13,RLENGTH-14)
  return sym "|" tf
}
BEGIN { printf "" > outfile }
{
  if ($0 ~ /"type":"bar_upserted"/) {
    k = bar_key($0)
    bar_count[k]++
    bar_buf[k, bar_count[k]] = $0
    bar_key_list[k] = 1
  } else if ($0 ~ /"type":"signal_published"/ || $0 ~ /"type":"signal_acknowledged"/) {
    print > outfile
  } else if ($0 ~ /"type":"position_upserted"/) {
    print > outfile
  } else if ($0 ~ /"type":"log_entry"/) {
    # log timestamp is top-level
    if (match($0, /"timestamp":"[^"]+"/)) {
      tsf = substr($0, RSTART+13, RLENGTH-14)
      if (parse_iso(tsf) >= cutoff) print > outfile
    }
  } else {
    print > outfile
  }
}
END {
  for (k in bar_key_list) {
    n = bar_count[k]
    start = (n > bar_keep) ? (n - bar_keep + 1) : 1
    for (i = start; i <= n; i++) print bar_buf[k, i] > outfile
    printf "  %s: %d bars, kept last %d\n", k, n, (n > bar_keep ? bar_keep : n) > "/dev/stderr"
  }
}
' "$INFILE"

OUT_LINES=$(wc -l < "$OUT")
OUT_SIZE=$(wc -c < "$OUT")
log "compacted: lines=${OUT_LINES} size=${OUT_SIZE}B (was ${IN_LINES} / ${IN_SIZE}B)"

# ── Step 3: Sanity check ───────────────────────────────────────────────────
if [ "$OUT_LINES" -lt 100 ]; then
  log "ERROR: compacted output only ${OUT_LINES} lines — looks broken, aborting (live file untouched)"
  rm -f "$OUT"
  exit 1
fi
log "sanity OK"

# ── Step 4: Atomic replace ────────────────────────────────────────────────
mv "$OUT" "$INFILE"
log "replaced $INFILE"

# ── Step 5: Prune old backups ─────────────────────────────────────────────
BACKUPS=$(ls -1 "$DATA"/signals.jsonl.backup.* 2>/dev/null | sort || true)
TOTAL=$(printf '%s\n' "$BACKUPS" | grep -c . || true)
if [ "$TOTAL" -gt "$KEEP_BACKUPS" ]; then
  DELETE_COUNT=$((TOTAL - KEEP_BACKUPS))
  printf '%s\n' "$BACKUPS" | head -n "$DELETE_COUNT" | while IFS= read -r old; do
    [ -n "$old" ] || continue
    rm -f "$old"
    log "pruned old backup: $(basename "$old")"
  done
  log "pruned $DELETE_COUNT old backup(s), kept $KEEP_BACKUPS"
fi

log "DONE. ${IN_LINES}→${OUT_LINES} lines, ${IN_SIZE}→${OUT_SIZE}B"
