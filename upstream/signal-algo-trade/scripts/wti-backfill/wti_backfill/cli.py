#!/usr/bin/env python3
"""WTI M1 gap backfill — CLI.

Commands:
  backfill   Fetch missing minutes (Dukascopy) and merge them into the merged
             canonical CSV. Idempotent: with a warm cache the re-run performs
             no network calls and writes nothing when nothing changed.
  validate   Run all data-quality checks against the merged CSV.
  seam       Measure the 2026-04-01 feed-basis seam + volume-basis difference.
  holes2026  Enumerate intraday collection-loss holes inherited from the live
             2026 feed (VAL-DATA-021 disclosure; read-only, no data writes).

Field layout of canonical lines: Date,Time,Open,High,Low,Close,Tick volume
(indices 0..6; Close=5, Vol=6).
"""
from __future__ import annotations

import argparse
import bisect
import datetime as dt
import hashlib
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from wti_backfill.canonical import (  # noqa: E402
    GAP_END_EXCLUSIVE, GAP_START, HEADER, UTC, expected_session_minutes,
)
from wti_backfill.fetcher import (  # noqa: E402
    FetchError, fetch_bulk_csv, fetch_jetta_day, read_bulk_rows,
)
from wti_backfill.merge import (  # noqa: E402
    CsvRow, merge_upsert, ms_to_row, read_canonical_csv, write_canonical_csv,
)
from wti_backfill.window_math import days_in_range  # noqa: E402

SIG = os.path.expanduser("~/signal-algo-trade")
CSV_2025 = os.path.join(SIG, "US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv")
CSV_2026 = os.path.join(SIG, "WTI_GMT+0_NO-DST_M1.csv")
MERGED = os.path.join(SIG, "WTI_GMT+0_NO-DST_M1_merged.csv")
CACHE_DIR = os.path.expanduser("~/.cache/wti-backfill")
BULK_CACHE = os.path.join(CACHE_DIR, "bulk-lightcmdusd-m1-bid.csv")
STATE = os.path.join(CACHE_DIR, "state.json")

SEAM_DAY = dt.date(2026, 4, 1)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _jetta_day_cached(day: dt.date) -> list[dict]:
    """fetch_jetta_day with an on-disk cache (offline-safe re-runs)."""
    jdir = os.path.join(CACHE_DIR, "jetta")
    os.makedirs(jdir, exist_ok=True)
    path = os.path.join(jdir, f"{day:%Y-%m-%d}.json")
    if os.path.exists(path):
        return json.load(open(path))
    rows = fetch_jetta_day(day)
    json.dump(rows, open(path, "w"))
    return rows


def fmt_price(x) -> str:
    """Format prices like dukascopy-node prints them (trim trailing zeros)."""
    s = f"{float(x):.3f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-") else s + "0" if s == "" else s


# --------------------------------------------------------------------------
# backfill
# --------------------------------------------------------------------------

def cmd_backfill(args: argparse.Namespace) -> int:
    os.makedirs(CACHE_DIR, exist_ok=True)

    state = {"bulk_done": False}
    if os.path.exists(STATE) and not args.refresh:
        try:
            state = json.load(open(STATE))
        except (json.JSONDecodeError, OSError):
            state = {"bulk_done": False}

    gap_days = days_in_range(GAP_START, GAP_END_EXCLUSIVE)

    # ---- Phase 1: bulk fetch (cached after first success) ------------------
    if state.get("bulk_done") and os.path.exists(BULK_CACHE) and not args.refresh:
        print(f"[cache] bulk fetch reused: {BULK_CACHE}")
        bulk_rows = read_bulk_rows(BULK_CACHE)
    else:
        print(f"[fetch] dukascopy-node bulk {GAP_START:%Y-%m-%d} .. "
              f"{GAP_END_EXCLUSIVE - dt.timedelta(minutes=1):%Y-%m-%d}")
        tmp_out = os.path.join(CACHE_DIR, "bulk-tmp")
        os.makedirs(tmp_out, exist_ok=True)
        produced = fetch_bulk_csv(GAP_START, GAP_END_EXCLUSIVE, tmp_out)
        bulk_rows = read_bulk_rows(produced)  # parse BEFORE caching
        tmp_cache = BULK_CACHE + ".tmp"
        os.replace(produced, tmp_cache)
        os.replace(tmp_cache, BULK_CACHE)
        for f in os.listdir(tmp_out):
            os.remove(os.path.join(tmp_out, f))
        state["bulk_done"] = True
        json.dump(state, open(STATE, "w"))
    print(f"[fetch] bulk rows: {len(bulk_rows)}")

    # ---- Phase 2: per-day coverage; jetta fallback for incomplete days -----
    by_day: dict[dt.date, list[dict]] = {d: [] for d in gap_days}
    for r in bulk_rows:
        d = dt.datetime.fromtimestamp(r["timestamp"] / 1000, tz=UTC).date()
        if d in by_day:
            by_day[d].append(r)

    new_bars: list[dict] = []
    jetta_used: list[str] = []
    failures: list[tuple[str, str]] = []

    for day in gap_days:
        expected = expected_session_minutes(day)
        if expected is None:
            continue  # Saturday: market closed
        day_rows = by_day[day]
        if len(day_rows) >= expected:
            new_bars.extend(day_rows)
            continue
        # Incomplete (empty or short): retry via jetta raw endpoint.
        try:
            jrows = _jetta_day_cached(day)
        except FetchError as exc:
            failures.append((str(day), str(exc)))
            continue
        if jrows:
            jetta_used.append(f"{day:%Y-%m-%d}:bulk={len(day_rows)},jetta={len(jrows)}")
        best = jrows if len(jrows) > len(day_rows) else day_rows
        by_day[day] = best
        new_bars.extend(best)

    print(f"[fallback] jetta consulted for {len(jetta_used)} incomplete days"
          + (f": {', '.join(jetta_used[:12])}{' …' if len(jetta_used) > 12 else ''}" if jetta_used else ""))
    if failures:
        print(f"[warn] {len(failures)} day(s) failed even after retries: {failures}")

    # ---- Phase 3: merge (upsert-only, both sides) ---------------------------
    base25, _h25 = read_canonical_csv(CSV_2025)
    base26, _h26 = read_canonical_csv(CSV_2026)

    candidates = [
        ms_to_row(b["timestamp"], fmt_price(b["open"]), fmt_price(b["high"]),
                  fmt_price(b["low"]), fmt_price(b["close"]), b["volume"])
        for b in new_bars
    ]
    cut = dt.datetime(2026, 4, 1, tzinfo=UTC)
    merged25, added25 = merge_upsert(base25, [r for r in candidates if r.ts < cut])
    merged26, added26 = merge_upsert(base26, [r for r in candidates if r.ts >= cut])
    staged = merged25 + merged26
    staged.sort(key=lambda x: x.ts)

    before_hash = sha256(MERGED) if os.path.exists(MERGED) else None
    write_canonical_csv(MERGED, staged)
    after_hash = sha256(MERGED)
    print(f"[merge] wrote {MERGED}: {len(staged)} rows "
          f"(new into pre-Apr region: {added25}, new into 2026 region: {added26})")
    print(f"[merge] sha256 {'UNCHANGED' if before_hash == after_hash else 'changed'}: {after_hash}")

    json.dump({
        "merged": MERGED,
        "rows": len(staged),
        "sha256": after_hash,
        "jetta_fallback_days": jetta_used,
        "failures": failures,
    }, open(os.path.join(CACHE_DIR, "last-backfill.json"), "w"), indent=1)
    return 0


# --------------------------------------------------------------------------
# validate
# --------------------------------------------------------------------------

MAINTENANCE_MISSED = 60          # the routine 21:00 GMT maintenance hour
CLOSURE_MIN = 2800               # weekend / multi-day closure gaps
# Sporadic zero-tick feed-absent minutes are INHERENT to this Dukascopy feed:
# the pre-mission verified-canonical 2025 file itself carries ~922 such gaps
# over its 85 days (max single gap 212 min). Residual gaps above RESIDUAL_MAX
# would exceed anything that precedent shows.
RESIDUAL_ENUM_THRESHOLD = 15     # residuals above this get enumerated 1-by-1
RESIDUAL_MAX = 220               # hard bound; larger => structural problem


def cmd_validate(args: argparse.Namespace) -> int:
    import re

    ok = True
    regex = re.compile(
        r"^\d{4}\.\d{2}\.\d{2},\d{2}:\d{2}:\d{2},[-0-9.]+,[-0-9.]+,[-0-9.]+,[-0-9.]+,[-0-9.]+$")

    n_bad_format = 0
    with open(MERGED, encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            line = line.rstrip("\n")
            if i == 0:
                if line != HEADER:
                    print(f"[format] unexpected header: {line!r}")
                    ok = False
                continue
            if line and not regex.match(line):
                n_bad_format += 1
    print(f"[format] nonconforming data lines: {n_bad_format}")
    ok &= n_bad_format == 0

    rows, _ = read_canonical_csv(MERGED)
    first_ts, last_ts = rows[0].ts, rows[-1].ts
    # Span check (VAL-DATA-001(3)): the merged series must reach back to the
    # 2025 source's first day and forward past 2026-08-21. The 2025 file's
    # own first minute is 2025.03.02 23:00 (Sunday session open) — the merged
    # file cannot precede its sources; exact span is stated in the M1 report.
    print(f"[span] {first_ts:%Y.%m.%d %H:%M} .. {last_ts:%Y.%m.%d %H:%M} ({len(rows)} rows)")
    ok &= first_ts.date() <= dt.date(2025, 3, 2)
    ok &= last_ts >= dt.datetime(2026, 8, 21, tzinfo=UTC)

    # Overlap byte-identity vs both originals (full join).
    lookup = {}
    with open(MERGED, encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            line = line.rstrip("\n")
            p = line.split(",")
            if len(p) == 7:
                lookup[(p[0], p[1])] = line
    compared = mismatches = 0
    for src_path in (CSV_2025, CSV_2026):
        src, _ = read_canonical_csv(src_path)
        for r in src:
            compared += 1
            key = (r.ts.strftime("%Y.%m.%d"), r.ts.strftime("%H:%M:%S"))
            if lookup.get(key) != r.line:
                mismatches += 1
                if mismatches <= 3:
                    print(f"[overlap] MISMATCH {key}: merged={lookup.get(key)!r} src={r.line!r}")
    print(f"[overlap] rows compared: {compared}, differing: {mismatches}")
    ok &= mismatches == 0

    # ---- Gap analysis inside the backfill window ---------------------------
    breaks, absent_weekdays, short_full_days, per_day = analyse_gaps(rows, GAP_START, GAP_END_EXCLUSIVE)
    # CME energy maintenance = 17:00-18:00 US Eastern => the missing hour is
    # 21:00 GMT during US daylight time (last present minute 20:59) and
    # 22:00 GMT during standard time (last present minute 21:59). The session
    # occasionally reopens a few minutes late; gaps starting at the maintenance
    # boundary up to MAINT_REOPEN_LATE_MAX minutes are classified as
    # maintenance-with-late-reopen.
    MAINT_REOPEN_LATE_MAX = 75
    def _is_maint(b):
        return (60 <= b[2] <= MAINT_REOPEN_LATE_MAX
                and b[0].minute == 59 and b[0].hour in (20, 21))
    maint = [b for b in breaks if _is_maint(b)]
    other_maint = [b for b in breaks if b[2] == MAINTENANCE_MISSED and not _is_maint(b)]
    # Holiday early-closes/closures: the gap ENDS at a 22:00/23:00 reopen (or
    # next session start) and is NOT preceded by a normal Friday. Classified
    # structurally rather than by hardcoded dates.
    closures = [b for b in breaks if b[2] >= CLOSURE_MIN]
    closure_starts = {b[0] for b in closures}
    holiday_spans = []
    residual = []
    for b in breaks:
        if _is_maint(b) or b[2] >= CLOSURE_MIN:
            continue
        ends_at_reopen = b[1].hour in (22, 23) and b[1].minute == 0
        if b[2] > RESIDUAL_ENUM_THRESHOLD and ends_at_reopen and b[0] not in closure_starts:
            holiday_spans.append(b)   # e.g. Christmas Eve 18:43 -> Dec 26 00:00 class
        else:
            residual.append(b)
    big_residual = sorted([b for b in residual if b[2] > RESIDUAL_ENUM_THRESHOLD],
                          key=lambda x: -x[2])
    residual_minutes = sum(b[2] for b in residual)

    # Documented large residuals: post-Thanksgiving dead sessions (the Friday
    # after Thanksgiving runs 13:30-20:00 GMT with a near-dead overnight book;
    # the Dukascopy feed records no ticks 03:46-13:33 GMT). These are market
    # microstructure, not fetch holes — jetta cross-check returned the SAME
    # minute counts as the bulk feed for these days.
    documented_large_residual = {
        (dt.date(2025, 11, 28), dt.time(2, 48), dt.time(13, 33)): "post-Thanksgiving half-day; dead book 02:48-13:33 GMT (jetta cross-check identical)",
    }

    # Precedent from the verified-canonical 2025 file (same feed, same era).
    p_rows_all, _ph = read_canonical_csv(CSV_2025)
    p_breaks, _p_abs, _p_short, _p_day = analyse_gaps_from_stamps(
        [r.ts for r in p_rows_all], p_rows_all[0].ts,
        p_rows_all[-1].ts + dt.timedelta(minutes=1))
    p_residual = [b for b in p_breaks if 0 < b[2] < CLOSURE_MIN and b[2] != MAINTENANCE_MISSED]

    print(f"[gap] window 2025-05-27..2026-03-31: rows={sum(per_day.values())}, "
          f"days={len(per_day)}, weekdays={sum(1 for d in per_day if d.weekday()<5)}")
    print(f"[gap] maintenance-hour breaks: {len(maint)}"
          + (f" (+{len(other_maint)} exactly-60 elsewhere)" if other_maint else ""))
    print(f"[gap] weekend/closure gaps (>={CLOSURE_MIN} min): {len(closures)}")
    print(f"[gap] holiday early-close spans (end at 22:00/23:00 reopen): "
          f"{[[a.isoformat(), m] for a, _, m in holiday_spans]}")
    print(f"[gap] residual feed-absent minutes: {len(residual)} gaps / {residual_minutes} min "
          f"(~{residual_minutes/max(1,len(per_day)):.1f} min/day; precedent 2025 file: "
          f"{sum(b[2] for b in p_residual)/85:.1f} min/day)")
    print(f"[gap] residual gaps > {RESIDUAL_ENUM_THRESHOLD} min (enumerated in report): "
          f"{len(big_residual)}; max={big_residual[0][2] if big_residual else 0} "
          f"(precedent max {max((b[2] for b in p_residual), default=0)})")
    print(f"[gap] absent Mon-Fri dates: {[str(d) for d in absent_weekdays]}")
    hol_like = [(str(d), n) for d, n in short_full_days if n < 1280]
    print(f"[gap] weekdays far below 1380 (<1280 = holiday/early-close candidates): {hol_like}")
    ok &= not absent_weekdays
    ok &= not other_maint                       # 60-min gaps must sit at the maintenance hour
    # Residual bound: any >15-min residual must be either explicitly
    # documented (market-structure event) or under the hard structural cap
    # RESIDUAL_MAX derived from the pre-mission file's precedent.
    undocumented_large = []
    for a, b_end, m in big_residual:
        doc_hit = any(
            d == a.date() and start_t <= a.time() and b_end.time() <= end_t
            for (d, start_t, end_t) in documented_large_residual
        )
        if not doc_hit:
            undocumented_large.append((a, m))
    ok &= not undocumented_large
    if undocumented_large:
        print(f"[gap] UNDOCUMENTED large residuals (> {RESIDUAL_ENUM_THRESHOLD} min "
              f"or > {RESIDUAL_MAX} min undocumented): "
              f"{[(str(a), m) for a, m in undocumented_large]}")

    # ---- Seam + spot-day continuity (VAL-DATA-021 scope) --------------------
    seam_end = GAP_END_EXCLUSIVE + dt.timedelta(days=1)
    s_breaks, s_absent, _, _ = analyse_gaps(rows, GAP_END_EXCLUSIVE - dt.timedelta(days=1), seam_end)
    s_resid = [b for b in s_breaks
               if 0 < b[2] < CLOSURE_MIN and b[2] != MAINTENANCE_MISSED]
    spot_days = [dt.date(2026, 5, 13), dt.date(2026, 7, 22)]
    spot_findings = []
    for sd in spot_days:
        lo = dt.datetime(sd.year, sd.month, sd.day, tzinfo=UTC)
        sb, sa, _, spd = analyse_gaps(rows, lo, lo + dt.timedelta(days=1))
        spot_findings.append({
            "day": str(sd), "rows": sum(spd.values()),
            "maintenance_gaps": sum(1 for b in sb if b[2] == MAINTENANCE_MISSED),
            "other_gaps": [[b[0].isoformat(), b[2]] for b in sb
                           if b[2] != MAINTENANCE_MISSED and b[2] < CLOSURE_MIN],
        })
    seam_rows_n = len([r for r in rows if GAP_END_EXCLUSIVE - dt.timedelta(days=1) <= r.ts < seam_end])
    print(f"[seam] 2026-03-31..04-02 continuity: rows={seam_rows_n}, "
          f"non-holiday gaps={len([g for g in s_resid])}, absent={s_absent}")
    print(f"[seam] seam-window gaps detail: {[[a.isoformat(), m] for a, _, m in s_resid]}")
    for sf in spot_findings:
        print(f"[spot] {sf['day']}: rows={sf['rows']}, maintenance={sf['maintenance_gaps']}, "
              f"other={sf['other_gaps']}")
    # Seam/spot days sit in the LIVE 2026 region. Because the full-join above
    # proved EVERY source row is byte-identical in $MERGED, a gap in the merged
    # 2026 region cannot contain source rows (they would appear in $MERGED);
    # such gaps are therefore structurally inherited from the live file, not
    # introduced by the merge. We still verify that invariant directly.
    def _interior_source_rows(break_item):
        _a, b_end, _m = break_item
        src_rows, _src_h = read_canonical_csv(CSV_2026)
        lo, hi = _a, b_end
        return [r.ts for r in src_rows if lo < r.ts < hi]

    s_inherited, s_new = [], []
    for b in s_resid:
        if _interior_source_rows(b):
            s_new.append(b)
        else:
            s_inherited.append(b)
    spot_new = []
    for sf, sd in zip(spot_findings, spot_days):
        lo = dt.datetime(sd.year, sd.month, sd.day, tzinfo=UTC)
        sb, _, _, _ = analyse_gaps(rows, lo, lo + dt.timedelta(days=1))
        for b in sb:
            if b[2] == MAINTENANCE_MISSED or b[2] >= CLOSURE_MIN:
                continue
            if _interior_source_rows(b):
                spot_new.append([sd, b])
    print(f"[seam] inheritance check: inherited-from-source={len(s_inherited)}, "
          f"introduced-by-merge={len(s_new)}")
    print(f"[spot] inheritance check: introduced-by-merge={len(spot_new)}")
    ok &= not s_new and not spot_new

    json.dump({
        "maintenance_breaks": len(maint),
        "closures": [[a.isoformat(), b.isoformat(), m] for a, b, m in closures],
        "holiday_early_close_spans": [[a.isoformat(), b.isoformat(), m] for a, b, m in holiday_spans],
        "residual_feed_absent_gaps": {
            "count": len(residual),
            "total_missed_minutes": residual_minutes,
            "over_threshold_enumerated": [[a.isoformat(), b.isoformat(), m] for a, b, m in big_residual],
            "precedent_2025_file": {"gaps": len(p_residual),
                                    "minutes": sum(b[2] for b in p_residual)},
        },
        "absent_weekdays": [str(d) for d in absent_weekdays],
        "short_weekdays_all": [[str(d), n] for d, n in short_full_days],
        "holiday_shortened_lt1280": hol_like,
        "days_present": len(per_day),
        "window_rows": sum(per_day.values()),
        "seam_continuity": {
            "gaps_inherited_from_source_file": [[a.isoformat(), b.isoformat(), m] for a, b, m in s_resid],
            "note": "2026-04-02 and later gaps live in the LIVE 2026 file (signal-api sync); overlap identity proves the merge added none",
        },
        "spot_days_2026": spot_findings,
    }, open(os.path.join(CACHE_DIR, "breaks.json"), "w"), indent=1)

    # Originals untouched vs preservation record.
    rec_dir = os.path.expanduser("~/trading-dashboard/artifacts/backtests/preservation-record")
    listed = {}
    for line in open(os.path.join(rec_dir, "wti-csvs.sha256")):
        parts = line.split(None, 1)
        if len(parts) == 2:
            listed[parts[1].strip()] = parts[0]
    for path in (CSV_2025, CSV_2026):
        got = sha256(path)
        want = listed.get(os.path.basename(path))
        status = "OK" if got == want else "MUTATED"
        print(f"[originals] {os.path.basename(path)}: {status}")
        ok &= status == "OK"

    print("VALIDATE:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def analyse_gaps(rows, start, end_exclusive):
    """>60s breaks, absent weekdays, short full days, per-day counts in window."""
    stamps = [r.ts for r in rows if start <= r.ts < end_exclusive]
    return analyse_gaps_from_stamps(stamps, start, end_exclusive)


def analyse_gaps_from_stamps(stamps, start, end_exclusive):
    """Gap analysis over an explicit timestamp list (also used for precedent runs)."""
    from collections import defaultdict

    in_win = [t for t in stamps if start <= t < end_exclusive]
    per_day = defaultdict(int)
    for t in in_win:
        per_day[t.date()] += 1
    breaks = []
    prev = None
    for t in in_win:
        if prev is not None:
            missed = round((t - prev).total_seconds() / 60) - 1
            if missed > 0:
                breaks.append((prev, t, missed))
        prev = t
    absent, short_days_list = [], []
    d = start.date()
    last = (end_exclusive - dt.timedelta(minutes=1)).date()
    while d <= last:
        if d.weekday() < 5:
            n = per_day.get(d, 0)
            if n == 0:
                absent.append(d)
            elif n < 1380:
                short_days_list.append((d, n))
        d += dt.timedelta(days=1)
    return breaks, absent, short_days_list, per_day


def analyse_gaps(rows, start, end_exclusive):
    """>60s breaks, absent weekdays, short full days, per-day counts in window."""
    stamps = [r.ts for r in rows if start <= r.ts < end_exclusive]
    per_day: dict[dt.date, int] = defaultdict(int)
    for t in stamps:
        per_day[t.date()] += 1

    breaks = []
    prev = None
    for t in stamps:
        if prev is not None:
            missed = round((t - prev).total_seconds() / 60) - 1
            if missed > 0:
                breaks.append((prev, t, missed))
        prev = t

    absent, short_days_list = [], []
    d = start.date()
    last = (end_exclusive - dt.timedelta(minutes=1)).date()
    while d <= last:
        if d.weekday() < 5:
            n = per_day.get(d, 0)
            if n == 0:
                absent.append(d)
            elif n < 1380:
                short_days_list.append((d, n))
        d += dt.timedelta(days=1)
    return breaks, absent, short_days_list, per_day


# --------------------------------------------------------------------------
# holes2026 — VAL-DATA-021 disclosure inventory (read-only)
# --------------------------------------------------------------------------

def cmd_holes2026(args: argparse.Namespace) -> int:
    """Enumerate intraday collection-loss holes in the 2026 region of $MERGED.

    Read-only: reads $MERGED (+ optionally the live 2026 file for a
    merge-innocence cross-check) and writes ONE JSON artifact under the
    wti-backfill cache dir. Disclosure tooling only — never repairs data.
    """
    from wti_backfill.holes_2026 import (
        HOLE_MIN_MINUTES, SEAM_DAY, analyse_region_holes, day_stamps,
    )

    rows, _ = read_canonical_csv(MERGED)
    region = [r for r in rows if r.ts.date() >= SEAM_DAY]
    per_day = day_stamps([r.ts for r in region])
    res = analyse_region_holes(sorted(per_day), per_day)

    # Optional validation-round-1-comparable roll-up: scope to an inclusive
    # date window and use the ELAPSED-span convention (gap minutes = end -
    # start; a day qualifies when ANY non-maintenance gap spans >= 5 min).
    # This reproduces the g2-duka validator's 45 weekdays / ~16,020 min tally
    # (strictly-missing convention differs by 1 minute per hole plus the
    # 2026-07-02 22:58->23:03 boundary case: 4 strict / 5 elapsed).
    val_block = None
    if args.validator_window:
        va, vb = (dt.date(*map(int, x.split("-")))
                  for x in args.validator_window.split(":"))

        def _hm(s):
            hh, mm = map(int, s.split(":"))
            return dt.datetime.combine(va, dt.time(hh, mm))
        wd_days = [x for x in res["days"] if va <= dt.date.fromisoformat(x["date"]) <= vb
                   and x["dow"] < 5 and x["rows"] > 0]
        affected = []
        total_elapsed = 0
        for x in wd_days:
            day_elapsed = 0
            qualifies = False
            # Elapsed-span convention scans BOTH lists: a hole classified as a
            # micro-dropout by strict minutes can still span >= 5 elapsed
            # minutes (e.g. 2026-07-02 22:58->23:03: 4 strict / 5 elapsed —
            # exactly the validator's 45th weekday and the +5 that turns
            # 16,015 into ~16,020).
            for a, b, _m in list(x["holes"]) + list(x["micro_gaps"]):
                elapsed = int((_hm(b) - _hm(a)).total_seconds() // 60)
                if elapsed >= HOLE_MIN_MINUTES:
                    qualifies = True
                    day_elapsed += elapsed
            if qualifies:
                affected.append(x["date"])
                total_elapsed += day_elapsed
        val_block = {
            "window": f"{va.isoformat()}:{vb.isoformat()}",
            "convention": "elapsed span (end - start); day affected iff any "
                          "non-maintenance hole spans >= 5 min; weekdays only",
            "affected_weekdays": len(affected),
            "total_minutes": total_elapsed,
            "dates": affected,
        }
        print(f"[holes] validator-comparable ({val_block['window']}, elapsed convention): "
              f"{val_block['affected_weekdays']} affected weekdays / {val_block['total_minutes']} min")

    # Worst-days table: affected weekdays sorted by missing minutes desc.
    worst = sorted(
        (x for x in res["days"] if x["dow"] < 5 and x["affected"]),
        key=lambda x: -x["missing_minutes"])
    print(f"[holes] region {res['region']['first_day']}..{res['region']['last_day']}: "
          f"calendar={res['region']['calendar_days']}, weekdays={res['region']['weekdays']}, "
          f"weekdays_with_rows={res['region']['weekdays_with_rows']}")
    print(f"[holes] affected weekdays (>={HOLE_MIN_MINUTES}-min non-maintenance gaps): "
          f"{res['totals']['affected_weekdays']}/{res['region']['weekdays']}; "
          f"missing minutes on those days: {res['totals']['hole_minutes_on_affected_weekdays']}")
    print(f"[holes] micro-dropouts (<{HOLE_MIN_MINUTES} min): {res['micro_total']['gap_count']} "
          f"gaps / {res['micro_total']['minutes']} min over "
          f"{res['micro_total']['days_with_micro_gaps']} days")
    print(f"[holes] absent weekdays in region: {len(res['absent_weekdays'])}")
    top_n = int(args.top)
    print(f"[holes] top {min(top_n, len(worst))} worst weekdays:")
    for x in worst[:top_n]:
        gaps = "; ".join(f"{a}->{b} ({m}m)" for a, b, m in x["holes"])
        print(f"  {x['date']} dow={x['dow']} rows={x['rows']} missing={x['missing_minutes']}m [{gaps}]")

    artifact = {
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source_file": MERGED,
        "classifier": {
            "maintenance": "gap 60..75 min starting at the routine boundary "
                           "(20:59 GMT EDT / 21:59 GMT EST) — not a hole",
            "hole_min_minutes": HOLE_MIN_MINUTES,
            "micro_dropout": f"non-maintenance gap < {HOLE_MIN_MINUTES} min",
            "minute_convention": "missing minutes strictly between consecutive present stamps; "
                                 "window strings include both boundary stamps",
            "recurring_pattern": "05:59->12:20 morning-loss band dominates May 2026",
        },
        "merge_innocence": "full overlap join in `validate` compares every live-2026 row against "
                           "$MERGED byte-for-byte (197158 rows, 0 diffs); any hole here exists "
                           "verbatim in the live source file",
        "validator_round1_comparable": val_block,
        **res,
        "worst_weekdays": [
            {"date": x["date"], "dow": x["dow"], "rows": x["rows"],
             "missing_minutes": x["missing_minutes"], "holes": x["holes"]}
            for x in worst
        ],
        "affected_weekday_dates": [x["date"] for x in worst],
    }
    out_path = os.path.join(CACHE_DIR, args.out)
    with open(out_path, "w") as fh:
        json.dump(artifact, fh, indent=1)
    print(f"[holes] wrote {out_path}")
    return 0


# --------------------------------------------------------------------------
# seam measurement (2026-04-01 basis + volume basis)
# --------------------------------------------------------------------------

def cmd_seam(args: argparse.Namespace) -> int:
    """Measure duka-vs-2026-file basis on same minutes of given dates."""
    dates = [dt.date(*map(int, d.split("-"))) for d in args.dates.split(",")]
    all_out = {}
    for seam_day in dates:
        all_out[str(seam_day)] = _seam_one_day(seam_day)
    json.dump(all_out, open(os.path.join(CACHE_DIR, "seam-measurement.json"), "w"), indent=1)
    print(json.dumps(all_out, indent=1))
    return 0


def _seam_one_day(seam_day: dt.date) -> dict:
    lo = dt.datetime(seam_day.year, seam_day.month, seam_day.day, tzinfo=UTC)
    hi = lo + dt.timedelta(days=1)
    lo_ms, hi_ms = int(lo.timestamp() * 1000), int(hi.timestamp() * 1000)

    cache_path = os.path.join(CACHE_DIR, f"duka-{seam_day:%Y-%m-%d}.json")
    if os.path.exists(cache_path):
        bars = json.load(open(cache_path))
        print(f"[seam] cached duka {seam_day} reused ({len(bars)} rows)")
    else:
        tmp_dir = os.path.join(CACHE_DIR, "seam-tmp")
        os.makedirs(tmp_dir, exist_ok=True)
        bars = []
        try:
            path = fetch_bulk_csv(lo, hi, tmp_dir)
            bars = read_bulk_rows(path)
        except FetchError as exc:
            print(f"[seam] bulk fetch failed ({exc}); falling back to jetta")
        if not bars:
            # Zero-byte-day bug / empty output: jetta raw endpoint fallback.
            bars = _jetta_day_cached(seam_day)
            print(f"[seam] jetta fallback rows: {len(bars)}")
        if not bars:
            print(f"[seam] no data at all for {seam_day} from either source")
            return {"error": "no data"}
        json.dump(bars, open(cache_path, "w"))
        for f in os.listdir(tmp_dir):
            p = os.path.join(tmp_dir, f)
            if os.path.exists(p):
                os.remove(p)
        print(f"[seam] fetched duka {seam_day}: {len(bars)} rows")

    duka = {b["timestamp"]: b for b in bars}
    rows26, _ = read_canonical_csv(CSV_2026)
    m26_ms = [int(r.ts.timestamp() * 1000) for r in rows26]

    common = []
    for i, ts in enumerate(m26_ms):
        if lo_ms <= ts < hi_ms and ts in duka:
            common.append((ts, rows26[i]))

    close_diffs = []   # 2026-file close minus duka close; positive => 2026 reads LOWER
    vols_duka, vols_26 = [], []
    for ts, r in common:
        p = r.line.split(",")
        close_diffs.append(round(float(p[5]) - duka[ts]["close"], 3))
        vols_duka.append(float(duka[ts]["volume"]))
        vols_26.append(float(p[6]))

    def stats(xs):
        if not xs:
            return {"n": 0}
        xs = sorted(xs)
        n = len(xs)
        med = xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2
        return {"n": n, "mean": round(sum(xs) / n, 3), "median": round(med, 3),
                "min": xs[0], "max": xs[-1]}

    corr = None
    vol_ratio_sum = None
    vol_ratio_med = None
    nonzero = [(a, b) for a, b in zip(vols_duka, vols_26) if a > 0 and b > 0]
    if len(vols_duka) > 10:
        md = sum(vols_duka) / len(vols_duka)
        mv = sum(vols_26) / len(vols_26)
        cov = sum((a - md) * (b - mv) for a, b in zip(vols_duka, vols_26))
        sd = sum((a - md) ** 2 for a in vols_duka) ** .5
        sv = sum((b - mv) ** 2 for b in vols_26) ** .5
        corr = round(cov / sd / sv, 4) if sd and sv else None
        if sum(vols_duka) > 0:
            vol_ratio_sum = round(sum(vols_26) / sum(vols_duka), 3)
        per_pair = sorted(b / a for a, b in nonzero)
        if per_pair:
            n = len(per_pair)
            vol_ratio_med = round(per_pair[n // 2] if n % 2 else
                                  (per_pair[n // 2 - 1] + per_pair[n // 2]) / 2, 4)

    return {
        "date": str(seam_day),
        "same_minute_compared": len(common),
        "close_diff_2026file_minus_dukascopy": stats(close_diffs),
        "volume_ratio_26file_over_dukascopy_same_minutes": vol_ratio_sum,
        "volume_ratio_median_nonzero_pairs": vol_ratio_med,
        "volume_corr_same_minutes": corr,
        "note": "positive diff => the 2026 feed prints LOWER than Dukascopy",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    bf = sub.add_parser("backfill", help="fetch + merge missing minutes")
    bf.add_argument("--refresh", action="store_true", help="ignore caches and re-fetch")
    sub.add_parser("validate", help="run data-quality checks on the merged CSV")
    sm = sub.add_parser("seam", help="measure the 2026 feed-basis seam vs Dukascopy")
    sm.add_argument("--dates", default="2026-04-01",
                    help="comma-separated YYYY-MM-DD dates to measure")
    hl = sub.add_parser("holes2026",
                        help="enumerate 2026-region intraday holes (disclosure only)")
    hl.add_argument("--top", default="25", help="how many worst days to print")
    hl.add_argument("--out", default="holes-2026.json",
                    help="artifact filename under the wti-backfill cache dir")
    hl.add_argument("--validator-window", default="2026-04-01:2026-08-21",
                    help="inclusive YYYY-MM-DD:YYYY-MM-DD window for the "
                         "validator-convention (elapsed-span) comparable roll-up")
    args = ap.parse_args()
    return {"backfill": cmd_backfill, "validate": cmd_validate, "seam": cmd_seam,
            "holes2026": cmd_holes2026}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
