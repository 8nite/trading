---
title: "System Review — NVDA Candidate-Pool Cutoff"
date: 2026-06-04
tags: [system-review, candidate-pool, signal-engine, NVDA, AI-stocks, ranking-cutoff]
status: diagnostic
related: [[algo-trading-fixes-2026-05-16]] [[algo-trading-fixes-2026-06-01]] [[trading-journal/trades/2026-04-14-NVDA-long]]
---

# NVDA Coverage is Complete — But It's One Slot Below the Cutoff

## The structural fact

**NVDA ranks #21 in the Stock Analyst analysis pool** (raw_score=34, sector=Technology). The signal pass loads `top_n=20` candidates from MongoDB. **NVDA is on the bubble** — it can be silently skipped on any given day not because of a filter, but because a single higher-scoring ticker pushes it off the loaded list.

## What this means for debugging "why didn't NVDA get analyzed?"

| Question | Answer |
|---|---|
| Does the pipeline cover NVDA? | Yes — end-to-end (ETL → news → technicals → debate → execution) |
| Is NVDA in the candidate pool? | Yes — confirmed in `candidates` collection, `fundamental_score=0.4182` |
| Is NVDA always analyzed? | **No** — depends on whether higher-scoring tickers push it past rank 20 |
| Is there a hard filter excluding NVDA? | No — only `DEAD_TICKER_BLOCKLIST` (small-caps), preferred shares, and `sudden_death` flag |

## How to verify NVDA was actually loaded today

```bash
# 1. Check current rank in Stock Analyst pool
cd algo-trading && .venv/bin/python -c "
import sqlite3, json
con = sqlite3.connect('../stockAnalyst/data/stock-analyst.sqlite')
r = con.execute('''
SELECT COUNT(*)+1 FROM documents
WHERE type=\"analysis\"
  AND json_extract(data,'\$.score') > (
    SELECT json_extract(data,'\$.score') FROM documents
    WHERE type=\"analysis\" AND json_extract(data,'\$.symbol\")=\"NVDA\"
  )
''').fetchone()
print(f'NVDA rank: {r[0]}')
"

# 2. Check if NVDA was in today's signal pass
.venv/bin/python -c "
import os; from dotenv import load_dotenv; load_dotenv('.env')
import pymongo
c = pymongo.MongoClient(os.getenv('MONGO_URI'), serverSelectionTimeoutMS=3000)
db = c[os.getenv('MONGO_DB','trading')]
print('NVDA in candidates:', db.candidates.find_one({'ticker':'NVDA'}) is not None)
print('NVDA signals today:', db.signals.count_documents({'ticker':'NVDA','createdAt':{'\$gte': __import__('datetime').datetime.utcnow().replace(hour=0,minute=0,second=0,microsecond=0)}}))
"
```

## Related context

- The news scraper has a **dedicated `tech` feed** (line 44 of `data/news_scraper.py`) pulling AAPL/MSFT/NVDA/GOOGL/META/AMZN headlines daily regardless of the signal pass.
- `ai/agent.py` accepts "Analyze NVDA" as a direct query — bypassing the top_n cutoff entirely. This is the **ad-hoc path** if you want NVDA analyzed on demand without changing the signal config.
- NVDA is currently a **held position** (27 sh @ $194.56 from 2026-04-14; trimmed 2026-05-12 per semis-worst-day thesis). The held-ticker pre-filter in `engine.py:296` excludes held tickers from the candidate pool anyway, so re-entry of NVDA via the signal pass is the relevant path, not position-management.

## Fix if you want guaranteed NVDA coverage

Add a `must_analyze_tickers` whitelist in `algo-trading/etl/candidates.py` (~5-line change) — merge these into the candidate set after the top-N load, with their fundamentals pulled. Then they always get scored regardless of rank. Not done because the current system is designed to be **universe-agnostic** (no hardcoded tickers in the pipeline).

---

*Diagnosis completed: 2026-06-04*
*Trigger: user asked whether system covers major AI stocks like NVDA*
