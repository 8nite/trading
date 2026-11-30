#!/usr/bin/env python3
"""Debug driver: run the reddit sim with an INJECTED platform crash.

Replaces one platform action handler with a version that raises BEFORE its
internal try/except — the exact out-of-handler death path that silently kills
OASIS's platform task in production (three stalls on 2026-09-04). On an
unpatched image this must reproduce the stall (agents spin forever in
Channel.read_from_send_queue); on a patched image the sim must survive.

Usage (inside the sidecar container):
  python3 kill_platform_sim.py <config.json> <crash-after-secs>
"""
import asyncio
import sys
import time

sys.path.insert(0, "/app/backend/scripts")

import run_reddit_simulation as sim  # noqa: E402
from oasis.social_platform import platform as plat_mod  # noqa: E402

CRASH_AFTER = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
_t0 = time.monotonic()
_orig_refresh = plat_mod.Platform.refresh


async def poisoned_refresh(self, agent_id):
    if time.monotonic() - _t0 >= CRASH_AFTER:
        print(f"[INJECT] platform crash injected in refresh(agent_id={agent_id})",
              flush=True)
        raise RuntimeError("injected platform crash (out-of-handler death path)")
    return await _orig_refresh(self, agent_id)


plat_mod.Platform.refresh = poisoned_refresh

sys.argv = ["run_reddit_simulation.py", "--config", sys.argv[1],
            "--max-rounds", "12", "--no-wait"]
asyncio.run(sim.main())
