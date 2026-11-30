# MT4 EA Releases

The MT4 side is split into two different release tracks:

- `publisher-ea`
  The no-execution EA that uploads closed bars to `signal-api`.
- `executor-ea`
  The EA that polls `signal-api` and places the actual MT4 orders.

Keep their release histories separate. They solve different problems and will change at different speeds.
