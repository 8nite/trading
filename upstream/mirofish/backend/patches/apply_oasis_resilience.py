#!/usr/bin/env python3
"""Build-time resilience patch for the pinned OASIS 0.2.5 in the sidecar image.

Applies surgical same-indentation replacements to the venv's oasis sources.
Fails loudly (exit 1) if any anchor is missing so image builds never silently
skip the patch.

Why: on 2026-09-04 three production runs stalled forever because any exception
raised OUTSIDE an action handler's internal try/except kills the platform
task silently (its exception is stored on the never-awaited task), after which
every agent spins forever in Channel.read_from_send_queue's 0.1s poll loop.
Patches:
  1. platform.py running(): bad-message unpack / ActionType conversion,
     >3-params, action-execution, and unsupported-action raise sites all
     become logged error responses + loop continuation — the platform task
     can no longer die from message processing.
  2. channel.py read_from_send_queue(): bounded 300s wait raising TimeoutError
     so a dead platform (from any other cause) fails loudly instead of
     hanging the simulation forever.
"""
import sys

PLATFORM = ("/app/backend/.venv/lib/python3.11/site-packages/"
            "oasis/social_platform/platform.py")
CHANNEL = ("/app/backend/.venv/lib/python3.11/site-packages/"
           "oasis/social_platform/channel.py")


def patch(path, pairs):
    with open(path) as f:
        src = f.read()
    for old, new in pairs:
        if src.count(old) != 1:
            print(f"PATCH ANCHOR ERROR in {path}: expected exactly 1 of "
                  f"{old[:60]!r}, found {src.count(old)}", file=sys.stderr)
            sys.exit(1)
        src = src.replace(old, new)
    with open(path, "w") as f:
        f.write(src)
    print(f"patched {path}: {len(pairs)} replacement(s)")


patch(PLATFORM, [
    # (a) bad message unpack / unknown action value -> error response, continue
    (
        "            agent_id, message, action = data\n"
        "            action = ActionType(action)\n",
        "            try:  # MIROFISH PATCH: message errors must not kill the platform\n"
        "                agent_id, message, action = data\n"
        "                action = ActionType(action)\n"
        "            except Exception as e:\n"
        "                print(f\"[PLATFORM] bad message: {e!r}\", flush=True)\n"
        "                await self.channel.send_to(\n"
        "                    (message_id,\n"
        "                     data[0] if isinstance(data, tuple) else 0,\n"
        "                     {\"success\": False, \"error\": str(e)[:200]}))\n"
        "                continue\n",
    ),
    # (b) >3-params ValueError -> error response, continue
    (
        "                if len_param_names > 3:\n"
        "                    raise ValueError(\n"
        "                        f\"Functions with {len_param_names} parameters are not \"\n"
        "                        f\"supported.\")\n",
        "                if len_param_names > 3:  # MIROFISH PATCH: respond, don't die\n"
        "                    print(f\"[PLATFORM] unsupported arity for \"\n"
        "                          f\"{action.value}\", flush=True)\n"
        "                    await self.channel.send_to(\n"
        "                        (message_id, agent_id,\n"
        "                         {\"success\": False, \"error\": \"unsupported arity\"}))\n"
        "                    continue\n",
    ),
    # (c) action execution failure -> logged error response, loop continues
    (
        "                # Call the function with the parameters\n"
        "                result = await action_function(**params)\n"
        "                await self.channel.send_to((message_id, agent_id, result))\n"
        "            else:\n"
        "                raise ValueError(f\"Action {action} is not supported\")\n",
        "                # Call the function with the parameters\n"
        "                try:  # MIROFISH PATCH: action errors must not kill the platform\n"
        "                    result = await action_function(**params)\n"
        "                except Exception as e:\n"
        "                    print(f\"[PLATFORM] action {action.value} failed: \"\n"
        "                          f\"{e!r}\", flush=True)\n"
        "                    result = {\"success\": False, \"error\": str(e)[:200]}\n"
        "                await self.channel.send_to((message_id, agent_id, result))\n"
        "            else:\n"
        "                # MIROFISH PATCH: unsupported action -> error response\n"
        "                print(f\"[PLATFORM] unsupported action: {action}\", flush=True)\n"
        "                await self.channel.send_to(\n"
        "                    (message_id, agent_id,\n"
        "                     {\"success\": False,\n"
        "                      \"error\": f\"Action {action} is not supported\"}))\n",
    ),
])

patch(CHANNEL, [
    (
        "    async def read_from_send_queue(self, message_id):\n"
        "        while True:\n"
        "            if message_id in await self.send_dict.keys():\n"
        "                # Attempting to retrieve the message\n"
        "                message = await self.send_dict.pop(message_id, None)\n"
        "                if message:\n"
        "                    return message  # Return the found message\n"
        "            # Temporarily suspend to avoid tight looping\n"
        "            await asyncio.sleep(\n"
        "                0.1)  # set a large one to reduce the workload of cpu\n",
        "    async def read_from_send_queue(self, message_id):\n"
        "        # MIROFISH PATCH: bounded wait — a dead platform task must raise,\n"
        "        # not hang every awaiting agent forever (2026-09-04 stall).\n"
        "        deadline = asyncio.get_event_loop().time() + 300.0\n"
        "        while True:\n"
        "            if message_id in await self.send_dict.keys():\n"
        "                # Attempting to retrieve the message\n"
        "                message = await self.send_dict.pop(message_id, None)\n"
        "                if message:\n"
        "                    return message  # Return the found message\n"
        "            if asyncio.get_event_loop().time() > deadline:\n"
        "                raise TimeoutError(\n"
        "                    f\"channel response for {message_id} never arrived \"\n"
        "                    \"within 300s (platform task dead?)\")\n"
        "            # Temporarily suspend to avoid tight looping\n"
        "            await asyncio.sleep(\n"
        "                0.1)  # set a large one to reduce the workload of cpu\n",
    ),
])
print("OASIS resilience patch applied")
