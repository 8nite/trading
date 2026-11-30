# Publisher EA

This track is for the MT4 EA that uploads closed `M1` bars to `signal-api`.

It does not calculate the Pine strategy locally and it does not place orders.

Operational notes:

- one collector attached to a single chart can publish every symbol returned by `GET /api/v1/instruments`
- the collector should send minute-aligned UTC `open_time` values
- after install, confirm `signal-api /api/v1/bars/history` is advancing and the newest `open_time` ends in `:00Z`
- if the live MT4 logs do not match the source strings in this repo, the terminal is running an older compiled EA and should be rebuilt from the latest `.mq4`

Each new release should go under `releases/` and include:

- `.mq4` source
- optional compiled `.ex4`
- `RELEASE.md`
- any config or deployment notes needed to verify bar publishing and API connectivity
