#!/bin/sh
# signals.jsonl compaction script v2
# Rules (from SOP):
#  - bars (type="bar_upserted"): keep last 1000 per (symbol,timeframe)
#  - signals (type contains "signal_"): keep ALL
#  - positions (type="position_upserted"): keep ALL
#  - logs (type="log_entry"): keep last 1 hour only
#  - other types: keep ALL

INFILE="$1"
OUTFILE="${2:-/tmp/compacted.jsonl}"

[ -z "$INFILE" ] && { echo "Usage: $0 <input.jsonl> [output.jsonl]"; exit 1; }
[ ! -f "$INFILE" ] && { echo "Error: $INFILE not found"; exit 1; }

# Get current UTC epoch for log pruning
NOW_EPOCH=$(date -u +%s)
ONE_HOUR=$((NOW_EPOCH - 3600))

echo "Now epoch: $NOW_EPOCH, pruning logs before: $(date -u -d @$ONE_HOUR +%Y-%m-%dT%H:%M:%SZ)"

# Use awk for processing
awk -v outfile="$OUTFILE" -v one_hour_ago="$ONE_HOUR" '
function parse_iso(ts) {
  # Parse ISO8601 like 2026-06-18T04:59:00Z
  # Returns epoch seconds
  gsub(/[TZ]/, " ", ts)
  # ts now like "2026-06-18 04:59:00 "
  split(ts, d, " ")
  split(d[1], ymd, "-")
  split(d[2], hms, ":")
  # mktime expects YYYY MM DD HH MM SS
  return mktime(ymd[1] " " ymd[2] " " ymd[3] " " hms[1] " " hms[2] " " hms[3])
}

BEGIN {
  bar_max = 1000
  total = 0
  bars = 0
  signals = 0
  positions = 0
  logs_total = 0
  logs_kept = 0
  others = 0
  # Clear output file
  printf "" > outfile
}

{
  line = $0
  total++

  if (line ~ /"type":"bar_upserted"/) {
    # Extract symbol and timeframe
    match(line, /"symbol":"[^"]+"/)
    sym = substr(line, RSTART+10, RLENGTH-11)
    match(line, /"timeframe":"[^"]+"/)
    tf = substr(line, RSTART+12, RLENGTH-13)
    key = sym "|" tf
    bars++
    bar_count[key]++
    bar_buf[key, bar_count[key]] = line
    bar_key_list[key] = 1
  }
  else if (line ~ /"type":"signal_published"/ || line ~ /"type":"signal_acknowledged"/) {
    signals++
    print line > outfile
  }
  else if (line ~ /"type":"position_upserted"/) {
    positions++
    print line > outfile
  }
  else if (line ~ /"type":"log_entry"/) {
    logs_total++
    # Extract timestamp field value
    match(line, /"timestamp":"[^"]+"/)
    ts_field = substr(line, RSTART+13, RLENGTH-14)
    ts_epoch = parse_iso(ts_field)
    if (ts_epoch >= one_hour_ago) {
      logs_kept++
      print line > outfile
    }
  }
  else {
    others++
    print line > outfile
  }
}

END {
  # Now append bar records - keep last bar_max per key
  for (k in bar_key_list) {
    n = bar_count[k]
    start = (n > bar_max) ? (n - bar_max + 1) : 1
    for (i = start; i <= n; i++) {
      print bar_buf[k, i] > outfile
    }
    printf "  %s: %d bars, kept last %d\n", k, n, (n > bar_max ? bar_max : n) > "/dev/stderr"
  }

  printf "\n=== Compaction Summary ===\n" > "/dev/stderr"
  printf "Total lines in : %d\n", total > "/dev/stderr"
  printf "Bars           : %d\n", bars > "/dev/stderr"
  printf "Signals        : %d (kept ALL)\n", signals > "/dev/stderr"
  printf "Positions      : %d (kept ALL)\n", positions > "/dev/stderr"
  printf "Logs           : %d total, %d kept (last 1h, pruned %d)\n", logs_total, logs_kept, (logs_total - logs_kept) > "/dev/stderr"
  printf "Other          : %d\n", others > "/dev/stderr"
  close(outfile)

  # Count output lines
  cmd = "wc -l < " outfile
  cmd | getline out_lines
  close(cmd)
  printf "Output lines   : %d\n", out_lines > "/dev/stderr"
}
' "$INFILE"

echo "Done: $INFILE -> $OUTFILE"
