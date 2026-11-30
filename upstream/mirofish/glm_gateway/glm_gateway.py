#!/usr/bin/env python3
"""GLM gateway — a tiny enforcing proxy in front of the Z.AI Coding Plan endpoint.

MiroFish (and the FM shadow runner) point their OpenAI-compatible base URL here.
The gateway is the ONLY component that sees the real API token.

Responsibilities (see trading-dashboard/MIROFISH-FM-PLAN.md §4–§5):
  * model aliases  glm-5.3-low|high|max  ->  upstream glm-5.3 + explicit
    reasoning_effort (never inferred from prompt contents)
  * per-calendar-day hard caps: input tokens / output tokens (incl. reasoning) /
    request count, with pre-dispatch output reservation
  * hard stop on 401/403/429/quota code 1113/policy errors (no retry); exactly one
    retry for transient 5xx/network errors; throttled requests are NEVER retried
  * JSONL usage telemetry with no prompts and no auth material in logs

Stdlib-only (no pip deps). Runs on the docker bridge IP so the MiroFish sidecar can
reach it; LAN clients cannot.

Env:
  GLM_GATEWAY_HOST=172.17.0.1   bind address (127.0.0.1 for local tests)
  GLM_GATEWAY_PORT=8488
  GLM_TOKEN_FILE=~/z.ai_token   real credential, mode 0600
  GLM_UPSTREAM_URL=https://api.z.ai/api/coding/paas/v4
  GLM_UPSTREAM_MODEL=glm-5.3
  GLM_DEFAULT_REASONING_EFFORT=high   used for the bare "glm-5.3" alias
  GLM_GATEWAY_TOKEN=          optional inbound bearer check
  GLM_STATE_DIR=~/.mirofish   state + usage logs live here
  GLM_DAILY_INPUT_CAP=1000000
  GLM_DAILY_OUTPUT_CAP=1000000
  GLM_DAILY_REQUEST_CAP=600
  GLM_DEFAULT_MAX_TOKENS=4096 reservation when the caller sets no max_tokens
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from zoneinfo import ZoneInfo
    NY_TZ = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - tzdata missing
    from datetime import timedelta, tzinfo as _tz
    class NY_TZ(_tz):  # type: ignore[valid-type]
        _dst = timedelta(hours=-4)
        def utcoffset(self, dt): return self._dst
        def dst(self, dt): return timedelta(0)
        def tzname(self, dt): return "EST-immutable-fallback"

ALIASES = {"glm-5.3-low": "low", "glm-5.3-high": "high", "glm-5.3-max": "max"}
HARD_STOP_STATUS = {401, 403, 429}


def log(msg):
    print(f"[{datetime.now(NY_TZ).isoformat(timespec='seconds')}] {msg}", flush=True)


class CapError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind, self.message = kind, message


class HardStop(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class State:
    """Daily usage counters + hard-stop flag, persisted so restarts don't reset caps."""

    def __init__(self, path, caps):
        self.path, self.caps, self.lock = path, caps, threading.Lock()
        self.d = self._load()

    def _today(self):
        return datetime.now(NY_TZ).strftime("%Y-%m-%d")

    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            if d.get("date") == self._today():
                d.setdefault("reserved_output_tokens", 0)
                return d
        except (OSError, json.JSONDecodeError):
            pass
        return {"date": self._today(), "input_tokens": 0, "output_tokens": 0,
                "requests": 0, "reserved_output_tokens": 0, "stopped": None}

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.d, f)
        os.replace(tmp, self.path)

    def reserve(self, reserve_output_tokens):
        """Admit one request and persist its output reservation pre-dispatch."""
        with self.lock:
            self.d = self._load() if self.d.get("date") != self._today() else self.d
            if self.d.get("stopped"):
                raise HardStop(self.d["stopped"].get("reason", "hard-stopped"))
            if self.d["requests"] + 1 > self.caps["requests"]:
                raise CapError("cap-requests", "daily request cap reached")
            outstanding = self.d.get("reserved_output_tokens", 0)
            if (self.d["output_tokens"] + outstanding + reserve_output_tokens
                    > self.caps["output"]):
                raise CapError("cap-output",
                               "daily output cap reached (incl. reservations)")
            if self.d["input_tokens"] >= self.caps["input"]:
                raise CapError("cap-input", "daily input cap reached")
            self.d["requests"] += 1
            self.d["reserved_output_tokens"] = outstanding + reserve_output_tokens
            self._save()
            return self.d["date"]

    def reconcile(self, reserved, prompt_tokens, completion_tokens, reserved_day=None):
        """Replace a pre-dispatch reservation with actual (or zero) usage."""
        with self.lock:
            if self.d.get("date") != self._today():
                # Midnight rolled between reserve and reconcile: drop the stale
                # reservation and attribute actual usage to the current NY day.
                self.d = self._load()
                reserved = 0
            if reserved_day is not None and reserved_day != self.d["date"]:
                # A health read or a new request may already have rolled the day.
                # Never release another request's new-day reservation.
                reserved = 0
            self.d["input_tokens"] += prompt_tokens
            self.d["output_tokens"] += completion_tokens
            self.d["reserved_output_tokens"] = max(
                0, self.d.get("reserved_output_tokens", 0) - reserved)
            self._save()

    def hard_stop(self, reason):
        with self.lock:
            if self.d.get("date") != self._today():
                self.d = self._load()
            offset = datetime.now(NY_TZ).strftime("%z")
            offset = f"{offset[:3]}:{offset[3:]}" if len(offset) == 5 else "-05:00"
            self.d["stopped"] = {"reason": reason,
                                 "until": self._today() + f"T23:59:59{offset}"}
            self._save()

    def summary(self):
        with self.lock:
            if self.d.get("date") != self._today():
                self.d = self._load()
            return dict(self.d)

    def readiness(self):
        """Separate reachability (handler responded) from readiness to accept work."""
        s = self.summary()
        if s.get("stopped"):
            return False, f"hard-stopped: {s['stopped'].get('reason', '')}"
        if s["requests"] >= self.caps["requests"]:
            return False, "daily request cap reached"
        if s["output_tokens"] + s.get("reserved_output_tokens", 0) >= self.caps["output"]:
            return False, "daily output cap reached"
        if s["input_tokens"] >= self.caps["input"]:
            return False, "daily input cap reached"
        return True, f"{s['requests']}req/{s['input_tokens']}in/{s['output_tokens']}out used"


class TokenFile:
    """Reads the upstream token lazily; re-reads when the file changes on disk."""

    def __init__(self, path):
        self.path, self._mtime, self._token, self.lock = path, None, None, threading.Lock()

    def get(self):
        with self.lock:
            try:
                mtime = os.stat(self.path).st_mtime
            except OSError as e:
                raise RuntimeError(f"token file unreadable: {self.path}") from e
            if mtime != self._mtime or self._token is None:
                with open(self.path) as f:
                    self._token = f.read().strip()
                self._mtime = mtime
            return self._token


class Gateway:
    def __init__(self, env=None):
        e = env if env is not None else os.environ
        self.upstream = e.get("GLM_UPSTREAM_URL", "https://api.z.ai/api/coding/paas/v4").rstrip("/")
        self.upstream_model = e.get("GLM_UPSTREAM_MODEL", "glm-5.3")
        self.default_effort = e.get("GLM_DEFAULT_REASONING_EFFORT", "high")
        self.default_max_tokens = int(e.get("GLM_DEFAULT_MAX_TOKENS", "4096"))
        self.inbound_token = e.get("GLM_GATEWAY_TOKEN", "")
        state_dir = os.path.expanduser(e.get("GLM_STATE_DIR", "~/.mirofish"))
        os.makedirs(state_dir, exist_ok=True)
        self.state = State(os.path.join(state_dir, "gateway-state.json"), {
            "input": int(e.get("GLM_DAILY_INPUT_CAP", "1000000")),
            "output": int(e.get("GLM_DAILY_OUTPUT_CAP", "1000000")),
            "requests": int(e.get("GLM_DAILY_REQUEST_CAP", "600")),
        })
        self.usage_log = os.path.join(state_dir, "gateway-usage.jsonl")
        self.token = TokenFile(os.path.expanduser(e.get("GLM_TOKEN_FILE", "~/z.ai_token")))
        # Upstream selector (2026-10-09: Z.AI balance exhausted, code 1113 —
        # default is now the local opencode-go CLI; "zai" keeps the legacy
        # HTTPS path dormant for emergency fallback).
        self.upstream_kind = e.get("GATEWAY_UPSTREAM", "opencode").strip().lower()
        self.opencode_bin = os.path.expanduser(e.get("OPENCODE_BIN", "~/.opencode/bin/opencode"))
        self.opencode_model = e.get("OPENCODE_MODEL", "opencode-go/muse-spark-1.3-contributor")
        self.opencode_cwd = os.path.expanduser(e.get("OPENCODE_CWD", "/tmp/opencode"))
        self.usage_lock = threading.Lock()

    # ── request translation ───────────────────────────────────────────────
    def translate(self, body):
        if body.get("stream"):
            raise ValueError("streaming not supported by the GLM gateway")
        rf = body.get("response_format")
        if rf is not None:
            # Honest plumbing (2026-11-07): the Z.AI path honors response_format
            # natively; the opencode CLI path is prompt-only (see call_opencode).
            # Reject anything we cannot honor-or-downgrade instead of dropping it.
            if not isinstance(rf, dict) or rf.get("type") not in ("json_object", "json_schema"):
                raise ValueError("response_format must be {\"type\": \"json_object\"} "
                                 "or {\"type\": \"json_schema\", ...}")
        model = str(body.get("model", ""))
        if model in ALIASES:
            effort = ALIASES[model]
        elif model == self.upstream_model:
            effort = self.default_effort
        else:
            raise ValueError(f"unknown model alias: {model!r} "
                             f"(use one of {sorted(ALIASES) + [self.upstream_model]})")
        out = dict(body)
        out["model"] = self.upstream_model
        out["reasoning_effort"] = effort  # explicit routing; overrides client value
        return out, effort

    # ── upstream call ─────────────────────────────────────────────────────
    # Effort → opencode variant map. #max is untested on muse-spark (proven:
    # #high via news-benefit, #xhigh via decision jobs), so max rides xhigh.
    OPENCODE_EFFORT_VARIANT = {"low": "high", "high": "xhigh", "max": "xhigh"}

    def _run_cli(self, argv, timeout):
        import subprocess
        return subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout, cwd=self.opencode_cwd)

    def call_opencode(self, body):
        """opencode-go upstream: one `opencode run --format json` per call.

        The CLI has no structured-output flag, so a requested response_format
        is honored prompt-only (JSON instruction appended); chat_completions
        logs this as json_mode="prompt-only" so callers can tell it apart
        from native enforcement. Nothing here is silently dropped.
        """
        msgs = body.get("messages") or []
        effort = body.get("reasoning_effort") or self.default_effort
        variant = self.OPENCODE_EFFORT_VARIANT.get(effort, "high")
        parts = []
        for m in msgs if isinstance(msgs, list) else []:
            if not isinstance(m, dict):
                continue
            content = m.get("content", "")
            if isinstance(content, list):
                content = "\n".join(b.get("text", "") for b in content
                                    if isinstance(b, dict))
            parts.append(f"{str(m.get('role', 'user')).upper()}:\n{content}")
        prompt = "\n\n".join(parts).strip() or "(empty prompt)"
        if body.get("response_format"):
            prompt += ("\n\nReturn ONLY a single valid JSON object matching the schema "
                       "requested in the conversation. No prose, no code fences.")
        argv = [self.opencode_bin, "run", "--auto", "--format", "json",
                "-m", f"{self.opencode_model}#{variant}", prompt]
        try:
            os.makedirs(self.opencode_cwd, exist_ok=True)
            proc = self._run_cli(argv, 600)
        except Exception as e:
            return None, {"error": str(e)[:200]}
        texts = []
        for line in (proc.stdout or "").splitlines():
            try:
                ev = json.loads(line)
            except Exception:
                continue
            p = ev.get("part") or {}
            if ev.get("type") == "text" and p.get("type") == "text" and p.get("text"):
                texts.append(p["text"])
        text = "\n".join(texts).strip()
        if proc.returncode != 0 and not text:
            err = (proc.stderr or "")[-500:]
            if any(k in err.lower() for k in ("quota", "balance", "insufficient",
                                              "unauthorized", "auth")):
                return 429, {"error": {"code": "opencode-quota",
                                       "message": (err[-160:] or "opencode quota/auth failure")}}
            return None, {"error": (err[-200:] or f"opencode exit {proc.returncode}")}
        est_in = max(1, len(prompt) // 4)
        est_out = max(1, len(text) // 4)
        return 200, {"choices": [{"message": {"content": text},
                                   # opencode CLI reports no stop reason; exit-0 with
                                   # text maps to OpenAI "stop" (callers key on it).
                                   "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": est_in, "completion_tokens": est_out,
                               "total_tokens": est_in + est_out}}

    def call_upstream(self, body):
        if self.upstream_kind == "opencode":
            return self.call_opencode(body)
        payload = json.dumps(body).encode()
        req = urllib.request.Request(
            f"{self.upstream}/chat/completions", data=payload,
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.token.get()}"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode())
            except Exception:
                detail = {}
            # Surface rate-limit guidance so 429 hard-stops are diagnosable
            # (transient RPM blip vs sustained limit) from the usage log.
            if e.headers and e.headers.get("Retry-After"):
                detail["retry_after"] = e.headers.get("Retry-After")
            return e.code, detail
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            return None, {"error": str(e)}

    def classify(self, status, resp):
        """-> ('hard-stop', reason) | ('transient', None) | ('ok'|'client-error', None)"""
        if status is None:
            return "transient", None
        # Body code 1113 (insufficient balance) must win over the generic
        # status branch — otherwise the recorded reason just says "HTTP 429"
        # and the recharge action never surfaces on the dashboard.
        # Z.AI nests it under error: {"error": {"code": "1113", ...}}.
        err = resp.get("error") if isinstance(resp, dict) else None
        code = (resp.get("code") if isinstance(resp, dict) else None)
        if code is None and isinstance(err, dict):
            code = err.get("code")
        if code in (1113, "1113"):
            return "hard-stop", "upstream quota/resource code 1113 (insufficient balance — recharge needed)"
        if code in ("opencode-quota",):
            msg = (err.get("message", "") if isinstance(err, dict) else "")[:160]
            return "hard-stop", f"opencode-go quota/auth failure ({msg})"
        if status in HARD_STOP_STATUS:
            return "hard-stop", f"upstream HTTP {status}"
        msg = str(resp.get("msg") or resp.get("message") or "")
        if status >= 500:
            return "transient", None
        if 400 <= status < 500:
            low = (msg + json.dumps(resp)).lower()
            if "policy" in low or "quota" in low or "balance" in low:
                return "hard-stop", f"upstream {status}: {msg[:160]}"
            return "client-error", None
        if code is not None and code not in (200, "200", 0, "0"):
            return "hard-stop", f"upstream code {code}: {msg[:160]}"
        return "ok", None

    def record(self, alias, effort, usage, status, latency_ms, error_kind=None,
                 json_mode="none"):
        row = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
               "date": datetime.now(NY_TZ).strftime("%Y-%m-%d"),
               "alias": alias, "effort": effort,
               "prompt_tokens": usage.get("prompt_tokens"),
               "completion_tokens": usage.get("completion_tokens"),
               "reasoning_tokens": ((usage.get("completion_tokens_details") or {})
                                    .get("reasoning_tokens")),
               "total_tokens": usage.get("total_tokens"),
               "latency_ms": latency_ms, "status": status,
               "json_mode": json_mode}
        if error_kind:
            row["error_kind"] = error_kind
        with self.usage_lock:
            with open(self.usage_log, "a") as f:
                f.write(json.dumps(row) + "\n")
        return row

    # ── main entrypoint for one /v1/chat/completions call ─────────────────
    def chat_completions(self, body):
        translated, effort = self.translate(body)
        alias = str(body.get("model", ""))
        # Honest JSON-mode label for the usage log: native enforcement on
        # upstreams that honor response_format, prompt-only instruction on
        # the opencode CLI path, none when unrequested.
        if translated.get("response_format"):
            json_mode = "prompt-only" if self.upstream_kind == "opencode" else "native"
        else:
            json_mode = "none"
        reserve = int(translated.get("max_tokens") or self.default_max_tokens)
        reserved_day = self.state.reserve(reserve)

        try:
            for attempt in (0, 1):  # exactly one retry for transient failures
                t0 = time.monotonic()
                status, resp = self.call_upstream(translated)
                latency_ms = int((time.monotonic() - t0) * 1000)
                kind, reason = self.classify(status, resp)
                if kind == "hard-stop":
                    ra = resp.get("retry_after")
                    if ra:
                        reason = f"{reason} Retry-After={ra}"
                    self.state.hard_stop(reason)
                    self.record(alias, effort, {}, status or 0, latency_ms, "hard-stop",
                                json_mode)
                    raise HardStop(reason)
                if kind == "transient":
                    self.record(alias, effort, {}, status or 0, latency_ms, "transient",
                                json_mode)
                    if attempt == 0:
                        time.sleep(1.5)
                        continue
                    raise RuntimeError("upstream unavailable after 1 retry")
                break
        except Exception:
            self.state.reconcile(reserve, 0, 0, reserved_day)
            raise

        if kind == "client-error":
            self.record(alias, effort, {}, status, latency_ms, "client-error", json_mode)
            self.state.reconcile(reserve, 0, 0, reserved_day)
            return status, resp

        usage = resp.get("usage") or {}
        self.state.reconcile(reserve, int(usage.get("prompt_tokens") or 0),
                             int(usage.get("completion_tokens") or 0), reserved_day)
        self.record(alias, effort, usage, status, latency_ms,
                      error_kind=None, json_mode=json_mode)
        return status, resp


def make_handler(gw):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # silence default per-request stderr noise
            pass

        def _send(self, status, obj, headers=None):
            payload = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(payload)

        def _auth_ok(self):
            if not gw.inbound_token:
                return True
            auth = self.headers.get("Authorization", "")
            return auth == f"Bearer {gw.inbound_token}"

        def do_GET(self):
            if self.path in ("/healthz", "/usage"):
                s = gw.state.summary()
                ready, ready_detail = gw.state.readiness()
                body = {"ok": True, "reachable": True, "ready": ready,
                        "ready_detail": ready_detail,
                        "date": s["date"], "requests": s["requests"],
                        "input_tokens": s["input_tokens"],
                        "output_tokens": s["output_tokens"],
                        "reserved_output_tokens": s.get("reserved_output_tokens", 0),
                        "stopped": s.get("stopped"),
                        "caps": {k: v for k, v in gw.state.caps.items()}}
                self._send(200, body)
            elif self.path == "/v1/models":
                self._send(200, {"object": "list", "data": [
                    {"id": m, "object": "model"} for m in
                    list(ALIASES) + [gw.upstream_model]]})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self._send(404, {"error": "not found"})
                return
            if not self._auth_ok():
                self._send(401, {"error": "unauthorized"})
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n).decode() or "{}")
            except (ValueError, json.JSONDecodeError):
                self._send(400, {"error": "invalid JSON body"})
                return
            try:
                status, resp = gw.chat_completions(body)
                self._send(status, resp, {"X-Glm-Gateway": "ok"})
            except CapError as e:
                self._send(429, {"error": {"type": e.kind, "message": e.message}},
                           {"X-Glm-Gateway": e.kind})
            except HardStop as e:
                log(f"HARD STOP: {e.reason}")
                self._send(503, {"error": {"type": "gateway-hard-stop",
                                           "message": e.reason}},
                           {"X-Glm-Gateway": "hard-stop"})
            except ValueError as e:
                self._send(400, {"error": {"type": "bad-request", "message": str(e)}})
            except RuntimeError as e:
                self._send(502, {"error": {"type": "upstream-unavailable",
                                           "message": str(e)}})
    return Handler


def main():
    host = os.environ.get("GLM_GATEWAY_HOST", "172.17.0.1")
    port = int(os.environ.get("GLM_GATEWAY_PORT", "8488"))
    gw = Gateway()
    httpd = ThreadingHTTPServer((host, port), make_handler(gw))
    log(f"GLM gateway listening on {host}:{port} -> {gw.upstream} "
        f"(model={gw.upstream_model}, caps={gw.state.caps})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
