#!/usr/bin/env python3
"""Mock OpenAI-compatible LLM endpoint for offline OASIS stall reproduction.

Binds the docker-bridge IP so the sidecar container can reach it. Returns
instant, deterministic tool-call responses (like_post / create_comment /
create_post / dislike_post) so the sim exercises the full agent -> platform
channel path with zero real tokens. Logs every request with a timestamp so
request pacing is visible.
"""
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CALLS = [
    ("like_post", {"post_id": 3}),
    ("create_comment", {"content": "mock comment: data verified.", "post_id": 5}),
    ("like_post", {"post_id": 7}),
    ("create_post", {"content": "mock post: session close recap."}),
    ("dislike_post", {"post_id": 2}),
    # Full reddit action surface (round 2 of the hunt): comment-level actions
    # and misc actions never exercised by the first mock.
    ("like_comment", {"comment_id": 1}),
    ("dislike_comment", {"comment_id": 2}),
    ("unlike_comment", {"comment_id": 1}),
    ("do_nothing", {}),
    ("create_comment",
     {"content": "回撤复盘：SPY 777.84→761.63 (−16.21pts, −2.1%)，"
                 "低波动率(VIX 14.53)环境下的技术性调整 ✅ 附序列数据。",
      "post_id": 8}),
    ("like_post", {"post_id": 9}),
    ("create_comment", {"content": "reply to comment", "post_id": 4}),
    ("like_comment", {"comment_id": 3}),
]
# MOCK_BAD_AFTER: after this many calls, emit hostile responses — an unknown
# action name (kills the platform via getattr->None->ValueError) alternating
# with a missing required arg (raises inside the action function).
BAD_AFTER = int(os.environ.get("MOCK_BAD_AFTER", "0"))
# MOCK_DELAY: seconds to hold each request before responding, emulating real
# glm-5.3 latency (16-22s typical) so concurrent agents' channel round-trips
# genuinely interleave — the last untested difference vs production stalls.
DELAY = float(os.environ.get("MOCK_DELAY", "0"))
LOG = "/home/herbert/trading-dashboard/logs/mock-llm.log"
_seen = {"n": 0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        n = int(time.time() * 1000)
        _seen["n"] += 1
        i = _seen["n"]
        try:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        except Exception:
            body = ""
        if DELAY:
            time.sleep(DELAY)
        if BAD_AFTER and i > BAD_AFTER:
            if i % 2 == 0:
                name, args = "create_reply", {"content": "unknown action!"}
            else:
                name, args = "create_comment", {"post_id": 5}  # content missing
        else:
            name, args = CALLS[n % len(CALLS)]
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} #{i} {self.path} "
                    f"prompt={len(body)}B -> {name} {args}\n")
        if "chat/completions" not in self.path:
            self._send(404, {"error": f"no route {self.path}"})
            return
        resp = {
            "id": f"chatcmpl-mock{n}",
            "object": "chat.completion",
            "created": n // 1000,
            "model": "mock-model",
            "choices": [{
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": f"call-mock{n}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }],
                },
                "finish_reason": "tool_calls",
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                      "total_tokens": 120},
        }
        self._send(200, resp)

    def _send(self, status, obj):
        payload = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    with open(LOG, "a") as f:
        f.write(f"--- mock-llm start {time.strftime('%F %T')} "
                f"BAD_AFTER={BAD_AFTER} ---\n")
    ThreadingHTTPServer(("172.17.0.1", 8499), Handler).serve_forever()
