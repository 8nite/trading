"""Unit tests: merge-upsert semantics — an overlapping row is NEVER overwritten.

These tests pin the core mission invariant: existing canonical rows win
byte-for-byte; only genuinely new timestamps are added.
"""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wti_backfill.canonical import HEADER, UTC
from wti_backfill.merge import CsvRow, merge_upsert, ms_to_row, read_canonical_csv, write_canonical_csv


def row(date_s: str, time_s: str, line: str) -> CsvRow:
    ts = dt.datetime.strptime(f"{date_s} {time_s}", "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)
    return CsvRow(ts, line)


class TestMergeUpsert:
    def test_existing_row_never_overwritten(self):
        base = [row("2025.05.26", "23:59:00", "2025.05.26,23:59:00,61.46,61.46,61.46,61.46,1")]
        incoming = [
            row("2025.05.26", "23:59:00", "2025.05.26,23:59:00,99.99,99.99,99.99,99.99,999"),
            row("2025.05.27", "22:00:00", "2025.05.27,22:00:00,58.1,58.2,58.0,58.1,100"),
        ]
        merged, added = merge_upsert(base, incoming)
        assert added == 1
        by_ts = {r.ts: r for r in merged}
        # The original byte-exact line survives untouched.
        assert by_ts[base[0].ts].line == base[0].line
        # New timestamp inserted.
        assert "2025.05.27,22:00:00,58.1" in by_ts[
            dt.datetime(2025, 5, 27, 22, 0, tzinfo=UTC)].line

    def test_output_ascending_and_unique(self):
        base = [row("2025.05.26", "23:58:00",
                    "2025.05.26,23:58:00,61.4,61.5,61.3,61.4,10"),
                row("2025.05.26", "23:59:00",
                    "2025.05.26,23:59:00,61.46,61.46,61.46,61.46,1")]
        incoming = [
            row("2025.05.26", "23:57:00",  # earlier than all base rows
                "2025.05.26,23:57:00,61.3,61.4,61.2,61.3,7"),
            row("2025.05.27", "00:00:00",  # later than all
                "2025.05.27,00:00:00,61.5,61.6,61.4,61.5,12"),
            row("2025.05.26", "23:58:00",  # duplicate timestamp of a base row
                "2025.05.26,23:58:00,9,9,9,9,9"),
        ]
        merged, added = merge_upsert(base, incoming)
        tss = [r.ts for r in merged]
        assert tss == sorted(tss)
        assert len(set(tss)) == len(tss)
        assert added == 2
        # duplicate-of-base kept original bytes
        kept = [r.line for r in merged if r.ts == tss[1]][0]
        assert kept.endswith(",61.4,10") and not kept.endswith(",9,9")

    def test_duplicate_within_batch_keeps_first(self):
        base = []
        batch = [
            row("2025.06.02", "00:00:00", "2025.06.02,00:00:00,1,2,0.5,1.5,11"),
            row("2025.06.02", "00:00:00", "2025.06.02,00:00:00,3,4,1,2,22"),
        ]
        merged, added = merge_upsert(base, batch)
        assert added == 1
        assert merged[0].line.endswith(",11")

    def test_empty_base(self):
        batch = [row("2025.06.02", "00:01:00", "2025.06.02,00:01:00,1,2,0.5,1.5,11")]
        merged, added = merge_upsert([], batch)
        assert added == 1 and len(merged) == 1


class TestMsToRow:
    def test_formats_canonically_gmt0(self):
        from datetime import timezone
        ts_ms = int(dt.datetime(2025, 11, 14, 12, 34, tzinfo=timezone.utc).timestamp() * 1000)
        r = ms_to_row(ts_ms, "58.188", "58.225", "58.188", "58.217", 9630)
        assert r.line == "2025.11.14,12:34:00,58.188,58.225,58.188,58.217,9630"

    def test_utc_not_local_tz(self):
        # 23:59 UTC must stay 23:59 regardless of host timezone.
        ts_ms = int(dt.datetime(2025, 6, 15, 23, 59, tzinfo=UTC).timestamp() * 1000)
        r = ms_to_row(ts_ms, "1", "2", "0.5", "1.5", 5)
        assert r.ts.strftime("%H:%M:%S") == "23:59:00"


class TestRoundTrip:
    def test_write_then_read_preserves_lines_and_rejects_dupes(self, tmp_path):
        path = str(tmp_path / "m.csv")
        rows = [
            row("2025.06.02", "00:00:00", "2025.06.02,00:00:00,1,2,0.5,1.5,11"),
            row("2025.06.02", "00:01:00", "2025.06.02,00:01:00,1.5,2.5,1,2,12"),
        ]
        write_canonical_csv(path, rows)
        got, header = read_canonical_csv(path)
        assert header == HEADER
        assert [r.line for r in got] == [r.line for r in rows]

        with open(path) as fh:
            content = fh.read()
        assert "\r" not in content and content.endswith("\n")

        # Corrupt by appending a duplicate timestamp -> reader must raise.
        with open(path, "a") as fh:
            fh.write(rows[0].line + "\n")
        raised = False
        reason = ""
        try:
            read_canonical_csv(path)
        except ValueError as exc:
            raised = True
            reason = str(exc)
        assert raised, "duplicate/out-of-order timestamps must be rejected"
        assert "duplicate" in reason or "ascending" in reason

    def test_write_keeps_bak_of_previous_state(self, tmp_path):
        path = str(tmp_path / "m.csv")
        v1 = [row("2025.06.02", "00:00:00", "2025.06.02,00:00:00,1,2,0.5,1.5,11")]
        write_canonical_csv(path, v1)
        first_bytes = open(path, "rb").read()
        v2 = v1 + [row("2025.06.02", "00:01:00", "2025.06.02,00:01:00,1.5,2.5,1,2,12")]
        write_canonical_csv(path, v2)
        bak = open(path + ".bak", "rb").read()
        assert bak == first_bytes          # backup holds previous generation
        assert len(open(path).read().splitlines()) == 3  # header + 2 data rows


class TestReaderGuards:
    def test_non_seven_fields_raise(self, tmp_path):
        path = tmp_path / "bad.csv"
        path.write_text(HEADER + "\n2025.06.02,00:00:00,1,2,0.5\n")
        try:
            read_canonical_csv(str(path))
            assert False, "expected ValueError"
        except ValueError as exc:
            assert "7 fields" in str(exc)

    def test_descending_order_raises(self, tmp_path):
        path = tmp_path / "desc.csv"
        path.write_text(
            HEADER + "\n"
            "2025.06.02,00:02:00,1,2,0.5,1.5,11\n"
            "2025.06.02,00:01:00,1,2,0.5,1.5,12\n")
        try:
            read_canonical_csv(str(path))
            assert False, "expected ValueError"
        except ValueError as exc:
            assert "ascending" in str(exc)
