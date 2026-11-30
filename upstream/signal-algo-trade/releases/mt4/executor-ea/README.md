# Executor EA

This track is for the MT4 EA that polls `signal-api`, deduplicates by signal id or consumer id, and places the broker order.

Current live-control model:

- `signal-api` publishes `OPEN` and `CLOSE` actions
- the executor opens or closes broker positions based on those actions
- broker SL/TP attachment is always disabled in the EA
- the API stop price can still be used locally for lot sizing and risk checks

Each new release should go under `releases/` and include:

- `.mq4` source
- optional compiled `.ex4`
- `RELEASE.md`
- notes about polling interval, risk settings, and order placement behavior
