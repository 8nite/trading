---
title: Paper-mirror-live shadow lane — 2026-10-26
date_modified: 2026-10-26
tags: [polymarket, paper-trading, mirror, live-trading, shadow]
status: active
related: [INDEX, live-halt-and-resume-plan-2026-10-25, real-money-pilot-checklist-2026-09-30]
---

# Paper-mirror-live shadow lane (built 2026-10-26, default OFF)

Paper and live diverged because live adds gates paper never faces (40¢ cap,
5-share, FOK-only, 1-window slot, kill-cooldown, $100/day cap, 8–18 ET, 60s
cutoff). This lane records what live WOULD have done on every paper TAKER —
continuous, online, side-effect-free — so paper results stop being mistaken
for live predictions.

## How it works

- `engine/mirror.py` (new): `mirror_evaluate()` replays the `_auto_pilot`
  static gates (kind/size/notional/hours/price/cutoff) + dynamic gates
  (per-window cap, slot, daily cap) against the **mirror ledger**, never the
  live tables. No arm/confirm/send, no repo slot writes, no telegram, no keys.
- No online kill model (deliberate): confirm-step friction leaves no ledger
  row, so an online kill draw would be unverifiable. The lane records the
  no-kill path; `scripts/mirror_live.py` applies the 18.3% seeded MC offline.
- `engine/storage.py`: `engine_mirror_fills` table + `save/mirror_*` methods
  (slot/cooldown/notional-day reads). `ENGINE_TABLES` + 2 schema tests updated.
- `engine/execution.py`: `_mirror_shadow` hook after the auto-pilot block —
  env-gated (`ENGINE_PAPER_MIRROR_LIVE=1`), never raises (paper first).
- `engine/config.py`: `ENGINE_PAPER_MIRROR_LIVE` (default 0, bare alias
  `PAPER_MIRROR_LIVE`, in DOCUMENTED_KEYS so debug set-config accepts it).
- `api.py`: `GET /api/engine/mirror/status` (enabled, counts, skip funnel,
  accepts-today) + `GET /api/engine/mirror/fills?limit=` — same
  degrade-to-empty contract as the live surface, no dollar-truth.
- `k8s/polymarket.yaml`: flag pinned explicit `"0"` (no behavior change).
- Tests: `tests/test_mirror_api.py` (3: gate parity incl. window-cap,
  endpoint shapes + funnel, live-table isolation). Full suite 619 green
  (perf excluded); one transient `test_slot_released_on_rejected_send` fail
  under full-suite load, passes alone + in subset reruns 3/3 — load flake.

## Slot-gate bug + fix (2026-10-27)

- `mirror_slot_held` called `.get()` on `sqlite3.Row` (no such method) →
  every evaluation threw, swallowed by the never-break-paper guard → slot
  gate silently never fired. First live-hours day (2026-10-26 12:00–12:55
  UTC) recorded **60 accepts** where a faithful lane takes ~4.
- Offline `mirror_live.py` pass on the 60 (200 draws, 18.3% kills, Gamma):
  replay slot-gating kept **4/60** → settled **0W/4, −$7.00** no-kill;
  with kills **mean −$6.72, sd $2.56, p5 −$9.05** (EV/share −31.87¢).
- Fixed in `engine/storage.py` (`r["window_id"]`) + regression test
  (`test_mirror_slot_blocks_second_window_until_release`; the suite had
  covered per-window cap but not slot). Image `v4.50-mirror-slotfix`
  rolled out 2026-10-27 ~01:43Z (planned Gate-1, pod
  `polymarket-7456856b49-nn6d6`, 0 restarts).
- The 60 bad accepts were purged from `engine_mirror_fills` (backup
  `/tmp/opencode/mirror_accepts_20261026.json`; skips were correctly gated
  and kept). Ledger restarts clean; first faithful day is 2026-10-27
  08:00 ET. Lesson: fail-open guards need a counter — a gate that never
  fires is invisible. (Future: emit a `mirror_skip`/`mirror_gate_misfire`
  tape note or count evaluations vs accepts in `/mirror/status`.)

## Enable (operator, when ready)

`ENGINE_PAPER_MIRROR_LIVE` `"0"`→`"1"` + `kubectl apply` (Recreate restarts
the pod → Gate-1 green-zone: log anchor + gap + recovery per checklist).
Settled P&L still comes from `scripts/mirror_live.py --fills <mirror dump>`
(Gamma pass) until a v2 online settler exists. Dashboard read-only
`/api/engine/mirror/*` panel is the next step (dashboard repo, not here).
