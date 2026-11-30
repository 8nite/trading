#!/usr/bin/env bash
# Push stocks summary (top-N by score + latest quotes + market benchmarks) to the dashboard ingest API.
# Run after the stockAnalyst daily cron (17:30 ET).
# Extracts via sqlite3 — avoids pushing the full 118MB DB.
# Usage: push-stocks.sh [dashboard-url] [api-key]
set -euo pipefail

DASH="${1:-${DASHBOARD_URL:-http://127.0.0.1:3010}}"
KEY="${2:-${INGEST_API_KEY:-}}"
DB="${STOCKS_DB:-$HOME/financial-assistance/stockAnalyst/data/stock-analyst.sqlite}"
TODAY=$(date +%Y-%m-%d)

if [[ -z "$KEY" ]]; then echo "ERROR: INGEST_API_KEY not set" >&2; exit 1; fi
if [[ ! -f "$DB" ]]; then echo "ERROR: SQLite not found at $DB" >&2; exit 1; fi

MARKET_SYMS="${MARKET_SYMBOLS:-SPY,QQQ,IWM,GLD}"
MARKET_DAYS="${MARKET_DAYS:-20}"
# yfinance fallback for benchmark ETFs needs a python that has it; the FM venv does.
PY="${PUSH_PYTHON:-$HOME/financial-assistance/algo-trading/.venv/bin/python3}"
[[ -x "$PY" ]] || PY=python3

# Extract summary + top 200 stocks + their quotes + market benchmarks as a single JSON payload
PAYLOAD=$(MARKET_SYMS="$MARKET_SYMS" MARKET_DAYS="$MARKET_DAYS" "$PY" -c "
import sqlite3, json, sys, os

db_path = os.environ['STOCKS_DB'] if 'STOCKS_DB' in os.environ else '''$DB'''
db = sqlite3.connect(db_path)
db.row_factory = sqlite3.Row
c = db.cursor()

# Summary
total = c.execute(\"SELECT COUNT(*) FROM documents WHERE type='symbols'\").fetchone()[0]
active = c.execute(\"SELECT COUNT(*) FROM documents WHERE type='symbols' AND json_extract(data,'\$.active')=1\").fetchone()[0]
with_quote = c.execute(\"SELECT COUNT(DISTINCT json_extract(data,'\$.symbol')) FROM documents WHERE type='prices'\").fetchone()[0]
with_analysis = c.execute(\"SELECT COUNT(DISTINCT json_extract(data,'\$.symbol')) FROM documents WHERE type='analysis'\").fetchone()[0]
top_row = c.execute(\"SELECT MAX(CAST(json_extract(data,'\$.score') AS INTEGER)) FROM documents WHERE type='analysis'\").fetchone()[0]
last_update = c.execute(\"SELECT MAX(updated_at) FROM documents\").fetchone()[0]

summary = {
    'totalTickers': total,
    'activeTickers': active,
    'withQuote': with_quote,
    'withAnalysis': with_analysis,
    'topScore': top_row,
    'asOf': str(last_update or '')[:10] or '$TODAY',
    'source': 'sqlite-snapshot'
}

# Top 200 by score
rows = c.execute('''
    SELECT json_extract(data,'\$.symbol') as symbol,
           CAST(json_extract(data,'\$.score') AS INTEGER) as score,
           json_extract(data,'\$.sector') as sector,
           json_extract(data,'\$.passedRules') as passedRules,
           json_extract(data,'\$.failedRules') as failedRules,
           updated_at
    FROM documents WHERE type='analysis' AND score IS NOT NULL
    ORDER BY score DESC LIMIT 200
''').fetchall()

import json as J
def arr_len(s):
    try:
        v = J.loads(s) if s else None
        return len(v) if isinstance(v, list) else 0
    except: return 0

top_stocks = [{
    'symbol': r['symbol'] or '—',
    'score': r['score'] or 0,
    'sector': r['sector'] or '—',
    'passed': arr_len(r['passedRules']),
    'failed': arr_len(r['failedRules']),
    'updated': str(r['updated_at'] or '—')[:16]
} for r in rows]

# Latest quotes for those symbols
symbols = [s['symbol'] for s in top_stocks if s['symbol'] != '—']
quotes = {}
if symbols:
    placeholders = ','.join('?' * len(symbols))
    qrows = c.execute(f'''
        SELECT json_extract(data,'\$.symbol') as symbol,
               json_extract(data,'\$.close') as close,
               json_extract(data,'\$.date') as date
        FROM documents WHERE type='prices'
        AND json_extract(data,'\$.symbol') IN ({placeholders})
        ORDER BY json_extract(data,'\$.date') DESC
    ''', symbols).fetchall()
    for r in qrows:
        sym = r['symbol']
        if sym and sym not in quotes:
            quotes[sym] = {'close': float(r['close'] or 0), 'date': r['date'] or ''}

# Market quotes for overview glance: benchmark ETFs + configured watchlist.
# Source: sqlite price rows (stockAnalyst universe). Benchmark ETFs (SPY, QQQ,
# IWM, GLD) are NOT in that universe — fall back to yfinance daily closes for
# any configured symbol sqlite doesn't have.
market_syms = [s.strip() for s in os.environ.get('MARKET_SYMS', 'SPY,QQQ,IWM,GLD').split(',') if s.strip()]
market_days = int(os.environ.get('MARKET_DAYS', '20'))
market_quotes = {}
missing_syms = []
for sym in market_syms:
    mrows = c.execute('''
        SELECT CAST(json_extract(data,'\$.close') AS REAL) as close,
               json_extract(data,'\$.date') as date
        FROM documents WHERE type='prices'
        AND json_extract(data,'\$.symbol') = ?
        ORDER BY json_extract(data,'\$.date') DESC LIMIT ?
    ''', (sym, market_days)).fetchall()
    closes = [float(r['close'] or 0) for r in reversed(mrows)]
    dates = [r['date'] or '' for r in reversed(mrows)]
    if closes:
        market_quotes[sym] = {'series': closes, 'asOf': dates[-1] if dates else '',
                              'close': closes[-1],
                              'previousClose': closes[-2] if len(closes) >= 2 else None}
    else:
        missing_syms.append(sym)
if missing_syms:
    try:
        import yfinance as yf
        for sym in missing_syms:
            try:
                hist = yf.Ticker(sym).history(period='1mo', auto_adjust=False)
                closes = [round(float(v), 4) for v in hist['Close'].dropna().tolist()[-market_days:]]
                dates = [str(d)[:10] for d in hist['Close'].dropna().index[-market_days:]]
                if len(closes) >= 2:
                    market_quotes[sym] = {'series': closes, 'asOf': dates[-1] if dates else '',
                                          'close': closes[-1],
                                          'previousClose': closes[-2]}
            except Exception:
                pass  # leave the symbol absent — honest gap, never zero-filled
    except ImportError:
        pass  # no yfinance in this interpreter; benchmarks stay absent

db.close()
print(json.dumps({'asOf': summary['asOf'], 'summary': summary, 'topStocks': top_stocks, 'quotes': quotes, 'marketQuotes': market_quotes}))
")

curl -sf -X POST "$DASH/api/ingest/stocks" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $KEY" \
  -d "$PAYLOAD" && echo " ✓ Stocks pushed ($TODAY, $(echo "$PAYLOAD" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["topStocks"]))') stocks)" || echo " ✗ Stocks push failed" >&2
