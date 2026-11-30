# MT4 Install Runbook

This project uses two different MT4 EAs:

- `publisher-ea`
  Collects closed market bars and uploads them to `signal-api`.
- `executor-ea`
  Polls `signal-api` and places trades in MT4.

## MT4 Install Path

In MT4:

1. Open `File -> Open Data Folder`
2. Go to `MQL4 -> Experts`
3. Copy the EA `.mq4` or `.ex4` file into that folder
4. Restart MT4 or right-click `Navigator -> Expert Advisors -> Refresh`

## Required MT4 Settings

Open `Tools -> Options -> Expert Advisors` and enable:

- `Allow automated trading`
- `Allow DLL imports` only if the EA release explicitly requires it
- `Allow WebRequest for listed URL`

Add this URL to the allowed WebRequest list:

- `https://signal-api.nexvision.cc`

## Attach The EA

1. Open the target chart
2. Use the correct symbol and timeframe for that EA release
3. Drag the EA from `Navigator -> Expert Advisors` onto the chart
4. Fill in the release-specific inputs
5. Confirm the chart shows a smiling face / enabled EA state

Executor notes:

- `Lots` must be greater than or equal to the broker minimum lot for every symbol returned by `GET /api/v1/instruments`
- on the current ThinkMarkets demo feed, WTI requires at least `0.10` lots, so the executor will reject WTI signals if `Lots=0.01`
- if you change executor inputs such as `Lots`, let MT4 reinitialize the EA so the new settings take effect

Publisher notes:

- the collector only needs one attached chart; it will fetch the active symbol list from `signal-api`
- keep that chart on a liquid symbol so `OnTimer` and broker time stay active
- recompile the EA after source changes; old `.ex4` builds can keep running stale collector logic

## Post-Install Verification

After attaching `SignalBarCollector`:

1. Check MT4 `Experts` log for successful `/api/v1/instruments` and `/api/v1/bars/ingest` calls.
2. Query `GET /api/v1/bars/history?symbol=<SYMBOL>&timeframe=M1&limit=5` on `signal-api`.
3. Confirm the newest bars are fresh and `open_time` values are minute-aligned (`...:00Z`).
4. If bars stop advancing, compare the live MT4 log strings with the current repo source before debugging the API. A mismatch usually means MT4 is still running an older compiled EA.
5. If MT4 shows `WebRequest failed: 4014`, re-check `Allow WebRequest for listed URL`, confirm `https://signal-api.nexvision.cc` is present exactly once, and make sure the EA is attached to a live chart instead of Strategy Tester.

## Current Project Status

The signal server is already live:

- `https://signal-api.nexvision.cc`

This repo now contains the current working EA sources under:

- `releases/mt4/publisher-ea/releases/`
- `releases/mt4/executor-ea/releases/`

So the remaining work is:

1. compile the publisher EA `.mq4` into the target MT4 terminal
2. compile the executor EA `.mq4` into the target MT4 terminal
3. place or refresh those files in MT4 `MQL4/Experts`
4. attach them to the charts and verify live API traffic

## If MT4 Is On Another Machine

You need one of these:

- the MT4 data-folder path
- remote desktop / file access to that machine
- or you manually copy the finished EA files there after they are generated here
