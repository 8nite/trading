#!/usr/bin/env python3
"""AI Team — verified market snapshot (PR2) with point-in-time clamp (PR4).

Reads the ai_precheck JSONs for one system and emits a compact markdown block
that is the decision agent's SOURCE OF TRUTH for market figures (TradingAgents
snapshot.py pattern). The agent quotes only snapshot figures; conflicts with
journals/logs go to `errors`, never averaged in. Missing sources render as
`ABSENT: <name> (<reason>)` — the agent must REPORT ABSENT / REVIEW, not guess.

Point-in-time (PR4): --as-of YYYY-MM-DD withholds any source file whose own
timestamp (generatedAt/pushedAt/asOf/... else file mtime) is newer than the
end of that date. Replay/historical runs pass --as-of; live runs omit it.

Never fails: on any error writes a minimal all-ABSENT snapshot and exits 0,
so ai_precheck stays green.
Usage:
  snapshot.py --system mt4 --state-dir ~/.ai-team [--as-of 2026-09-24] [--out PATH]
"""
import argparse
import datetime
import json
import os
import sys

VALID_SYSTEMS = {"mt4", "fund-manager", "hsi"}
NATIVE_VOCAB = {
    "mt4": "BUY|SELL|HOLD",
    "fund-manager": "BUY|SELL|HOLD",
    "hsi": "CALL|PUT|HOLD",
}
# precheck files the snapshot consumes (* = mt4 only)
SOURCES = ("quality", "actions", "health", "market", "exposure", "approvals", "executions", "consumers")
TS_KEYS = ("generatedAt", "generated_at", "pushedAt", "asOf", "as_of", "checked_at", "created_at")


def _today():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def _parse_ts(v):
    if not isinstance(v, str) or not v:
        return None
    try:
        s = v.strip().replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt
    except Exception:
        return None


def _load(path, name=""):
    try:
        with open(path) as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("error"):
            return None, d["error"]
        if isinstance(d, list) and name in ("approvals", "executions"):
            return {"items": d}, None  # fixture/legacy shape: bare list
        if not isinstance(d, dict):
            return None, "not a JSON object"
        return d, None
    except FileNotFoundError:
        return None, "file missing"
    except Exception as e:
        return None, f"unparseable: {e}"


def _source_ts(doc, path):
    for k in TS_KEYS:
        ts = _parse_ts(doc.get(k))
        if ts:
            return ts, k
    try:
        return datetime.datetime.fromtimestamp(os.path.getmtime(path), datetime.timezone.utc), "mtime"
    except Exception:
        return None, None


def _items(doc, *keys):
    cur = doc
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur if isinstance(cur, list) else None


def _fmt_pct(v):
    try:
        return f"{float(v):+.1f}%"
    except Exception:
        return "—"


def _fmt_price(v):
    try:
        f = float(v)
        return f"{f:,.2f}"
    except Exception:
        return "—"


def build(system, state_dir, as_of):
    lines = []
    cutoff = None
    if as_of:
        try:
            cutoff = datetime.datetime.strptime(as_of, "%Y-%m-%d").replace(
                hour=23, minute=59, second=59, tzinfo=datetime.timezone.utc)
        except ValueError:
            lines.append(f"NOTE: bad --as-of {as_of!r}, ignored (live mode).")
            as_of = None
    lines.append(f"# Verified snapshot — {system} — {as_of or _today()}")
    lines.append(f"Identity: system={system}, native actions={NATIVE_VOCAB[system]}, "
                 f"as_of={as_of or 'live'}. This block is the SOURCE OF TRUTH for "
                 "every market figure, position, and trend number in your decision. "
                 "Quote only figures below; a journal/log that disagrees is a "
                 "conflict for `errors`, not a number to average in.")
    lines.append("## Sources")
    docs = {}
    for name in SOURCES:
        if name == "consumers" and system != "mt4":
            continue
        path = os.path.join(state_dir, f"precheck-{system}-{name}.json")
        doc, err = _load(path, name)
        if err:
            lines.append(f"- ABSENT: {name} ({err})")
            continue
        ts, via = _source_ts(doc, path)
        if cutoff and ts and ts > cutoff:
            lines.append(f"- WITHHELD: {name} (newer than as_of={as_of}, {via}={ts.strftime('%Y-%m-%dT%H:%MZ')})")
            continue
        stamp = ts.strftime("%Y-%m-%dT%H:%MZ") if ts else "unstamped"
        lines.append(f"- OK: {name} (as_of={stamp})")
        docs[name] = doc

    def sec(title):
        lines.append(f"## {title}")

    # Market quotes (flat across groups; cap rows so the prompt stays lean).
    # Shape: groups[]:{id,label,quotes[]}, quote:{symbol,price,changePct}
    # (legacy fixtures used groups[]:{group,items[]} with change_pct).
    sec("Market")
    mkt = docs.get("market", {})
    rows = 0
    groups = mkt.get("groups") if isinstance(mkt.get("groups"), list) else []
    for g in groups:
        if not isinstance(g, dict):
            continue
        quotes = g.get("quotes", g.get("items")) or []
        if not isinstance(quotes, list):
            continue
        for it in quotes[:12]:
            if not isinstance(it, dict) or not it.get("symbol"):
                continue
            lines.append(f"- {g.get('label') or g.get('group') or g.get('id', '?')} {it['symbol']}: "
                         f"{_fmt_price(it.get('price'))} ({_fmt_pct(it.get('changePct', it.get('change_pct')))})")
            rows += 1
        if rows >= 30:
            break
    if rows == 0:
        lines.append("- REPORT ABSENT: no market rows")

    # Positions — this system's slice only (isolation preserved).
    # The exposure doc keys systems by DISPLAY label ("MT4 Signals"), not
    # job id ("mt4"), and carries per-symbol aggregates in topSymbols (there
    # is no per-system legs list) — match the label, slice topSymbols.
    sec("Positions")
    SYS_LABEL = {"mt4": "MT4 Signals", "fund-manager": "Fund Manager", "hsi": "HSI Options"}
    label = SYS_LABEL.get(system, system)
    expo = docs.get("exposure", {})
    sys_rows = [s for s in (expo.get("systems") or [])
                if isinstance(s, dict) and s.get("system") == label]
    open_count = sys_rows[0].get("openCount") if sys_rows else None
    syms = [t for t in (expo.get("topSymbols") or [])
            if isinstance(t, dict) and label in (t.get("systems") or [])]
    if not syms:
        if not sys_rows:
            lines.append("- REPORT ABSENT: no exposure row for this system (source missing — NOT a flat book)")
        elif open_count:
            lines.append(f"- {open_count} open per exposure aggregate, symbol detail unavailable in topSymbols")
        else:
            lines.append("- none open (flat book — NOT the same as missing data)")
    for t in syms[:20]:
        try:
            n = float(t.get("netQty", 0) or 0)
        except (TypeError, ValueError):
            n = 0
        direction = "short" if n < 0 else "long"
        lines.append(f"- {t.get('symbol', '?')} {direction} "
                     f"qty={t.get('grossQty', '—')} ({t.get('assetClass', '?')})")

    # Health / hard blocks
    # Health / hard blocks. Shape: sources[]:{id,status,detail{...}}
    # (legacy fixtures used sources:{sid: {status,runtime{...}}}).
    sec("Health / blocks")
    health = docs.get("health", {})
    srcs = health.get("sources") or {}
    pairs = []
    if isinstance(srcs, dict):
        pairs = list(srcs.items())
    elif isinstance(srcs, list):
        pairs = [(s.get("id", "?"), s) for s in srcs if isinstance(s, dict)]
    if not pairs:
        lines.append("- REPORT ABSENT: no source health")
    for sid, sdoc in pairs:
        if not isinstance(sdoc, dict):
            continue
        rt = sdoc.get("runtime") or {}
        bars = rt.get("bars") or {}
        detail = sdoc.get("detail") or {}
        stale = bars.get("stale_symbols", detail.get("stale_symbols", [])) or []
        brk = rt.get("circuit_breaker", sdoc.get("circuit_breaker_state",
              detail.get("circuit_breaker", detail.get("breaker", "n/a"))))
        extra = ""
        if isinstance(detail, dict):
            bits = []
            for k in ("strategies", "signals_active", "open_positions"):
                if detail.get(k) not in (None, ""):
                    bits.append(f"{k}={detail[k]}")
            if bits:
                extra = " " + " ".join(bits)
        lines.append(f"- {sid}: status={sdoc.get('status', '?')} "
                     f"stale_symbols={','.join(map(str, stale)) or 'none'} "
                     f"breaker={brk if brk is not None else 'n/a'}{extra}")

    # Action items (detectors + counts, first few titles)
    sec("Actions")
    acts = _items(docs.get("actions", {}), "items") or []
    lines.append(f"- {len(acts)} open action item(s) total; first {min(len(acts), 5)} listed below")
    for a in acts[:5]:
        if isinstance(a, dict):
            lines.append(f"  - {a.get('id') or a.get('rule') or '?'}: "
                         f"{str(a.get('title') or a.get('reason') or a.get('detail') or '')[:120]}")

    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", required=True, choices=sorted(VALID_SYSTEMS))
    ap.add_argument("--state-dir", default=os.environ.get(
        "AI_TEAM_STATE_DIR", "/home/herbert/financial-assistance/.ai-team"))
    ap.add_argument("--as-of", default=None, help="YYYY-MM-DD replay clamp (PR4)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    try:
        text = build(args.system, args.state_dir, args.as_of)
    except Exception as e:  # never break precheck
        text = (f"# Verified snapshot — {args.system} — BUILD FAILED\n"
                f"- ABSENT: all sources (builder error: {e})\n")
    out = args.out or os.path.join(args.state_dir, f"snapshot-{args.system}.md")
    try:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w") as f:
            f.write(text)
        print(f"[snapshot] {args.system} -> {out} ({len(text)} chars)")
    except Exception as e:
        print(f"[snapshot] ERROR writing {out}: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
