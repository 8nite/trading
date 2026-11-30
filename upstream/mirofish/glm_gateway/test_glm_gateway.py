#!/usr/bin/env python3
"""Unit tests for the GLM gateway (stub upstream, no network)."""
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glm_gateway  # noqa: E402

import pytest  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class StubUpstream:
    """Records requests; replies with scripted (status, body) pairs (last one repeats)."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.lock = threading.Lock()
        port = free_port()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n).decode() or "{}")
                with outer.lock:
                    outer.requests.append({"auth": self.headers.get("Authorization"),
                                           "body": body})
                    status, payload = outer.script[-1] if len(outer.script) == 1 else outer.script.pop(0)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.port = port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def make_gateway(tmp_path, token="sk-test-token", **env_overrides):
    token_file = tmp_path / "token.txt"
    token_file.write_text(f"{token}\n")
    env = {
        "GATEWAY_UPSTREAM": "zai",
        "GLM_TOKEN_FILE": str(token_file),
        "GLM_STATE_DIR": str(tmp_path / "state"),
        "GATEWAY_UPSTREAM": "zai",
        "GLM_UPSTREAM_URL": "unused-by-tests",
        "GLM_DAILY_INPUT_CAP": "1000000",
        "GLM_DAILY_OUTPUT_CAP": "1000000",
        "GLM_DAILY_REQUEST_CAP": "250",
        "GLM_DEFAULT_REASONING_EFFORT": "high",
        "GLM_DEFAULT_MAX_TOKENS": "4096",
    }
    env.update(env_overrides)
    return glm_gateway.Gateway(env=env)


class GatewayServer:
    def __init__(self, gw):
        self.gw = gw
        self.server = ThreadingHTTPServer(("127.0.0.1", 0),
                                          glm_gateway.make_handler(gw))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, body, headers=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode()), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode()), dict(e.headers)

    def get(self, path):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode()), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode()), dict(e.headers)


@pytest.fixture
def gw_env(tmp_path):
    class Env:
        def __init__(self):
            self.stub = None
            self.gw = make_gateway(tmp_path)
            self.srv = GatewayServer(self.gw)
            self.base = {"GLM_TOKEN_FILE": None}  # placeholder

        def set_stub(self, script):
            self.stub = StubUpstream(script)
            self.gw.upstream = f"http://127.0.0.1:{self.stub.port}"
            self.gw.token = glm_gateway.TokenFile(str(self.gw.token.path))
    env = Env()
    yield env
    env.srv.stop()
    if env.stub:
        env.stub.stop()


USAGE = {"prompt_tokens": 100, "completion_tokens": 50,
         "total_tokens": 150, "completion_tokens_details": {"reasoning_tokens": 20}}


def test_alias_translation_and_effort_injection(gw_env):
    gw_env.set_stub([(200, {"choices": [{"message": {"content": "ok"}}], "usage": USAGE})])
    for alias, effort in [("glm-5.3-low", "low"), ("glm-5.3-max", "max"),
                          ("glm-5.3-high", "high")]:
        status, _, _ = gw_env.srv.post({"model": alias, "messages": [], "max_tokens": 100})
        assert status == 200
        sent = gw_env.stub.requests[-1]["body"]
        assert sent["model"] == "glm-5.3"
        assert sent["reasoning_effort"] == effort


def test_plain_model_uses_default_effort_and_overrides_client_value(gw_env):
    gw_env.set_stub([(200, {"usage": USAGE})])
    status, _, _ = gw_env.srv.post({"model": "glm-5.3", "messages": [],
                                    "reasoning_effort": "low"})
    assert status == 200
    assert gw_env.stub.requests[-1]["body"]["reasoning_effort"] == "high"


def test_unknown_alias_rejected(gw_env):
    status, body, _ = gw_env.srv.post({"model": "gpt-4o", "messages": []})
    assert status == 400
    assert "unknown model alias" in body["error"]["message"]


def test_streaming_rejected(gw_env):
    status, body, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": [],
                                       "stream": True})
    assert status == 400


def test_usage_accounting(gw_env):
    gw_env.set_stub([(200, {"usage": USAGE})])
    gw_env.srv.post({"model": "glm-5.3-low", "messages": [], "max_tokens": 100})
    gw_env.srv.post({"model": "glm-5.3-low", "messages": [], "max_tokens": 100})
    s = gw_env.gw.state.summary()
    assert s["requests"] == 2
    assert s["input_tokens"] == 200
    assert s["output_tokens"] == 100


def test_request_cap_rejects_without_upstream_call(gw_env):
    gw_env.gw.state.caps["requests"] = 1
    gw_env.set_stub([(200, {"usage": USAGE})])
    assert gw_env.srv.post({"model": "glm-5.3-low", "messages": []})[0] == 200
    status, body, headers = gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert status == 429 and body["error"]["type"] == "cap-requests"
    assert len(gw_env.stub.requests) == 1


def test_output_reservation_cap(gw_env):
    gw_env.gw.state.caps["output"] = 500
    gw_env.set_stub([(200, {"usage": USAGE})])
    # reserves 400 of 500; actual usage reconciles to 50
    assert gw_env.srv.post({"model": "glm-5.3-low", "messages": [],
                            "max_tokens": 400})[0] == 200
    # 50 used + 460 reserved > 500 -> rejected pre-dispatch
    status, body, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": [],
                                       "max_tokens": 460})
    assert status == 429 and body["error"]["type"] == "cap-output"


def test_concurrent_reservations_cannot_exceed_cap(gw_env):
    """A pre-dispatch reservation must be visible to overlapping requests."""
    gw_env.gw.state.caps["output"] = 500
    release = threading.Event()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            json.loads(self.rfile.read(n).decode() or "{}")
            release.wait(timeout=15)
            data = json.dumps({"choices": [{"message": {"content": "ok"}}],
                               "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                         "total_tokens": 15}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    gw_env.gw.upstream = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    result = {}

    def call():
        result["status"] = gw_env.srv.post({"model": "glm-5.3-low", "messages": [],
                                            "max_tokens": 400})[0]

    th = threading.Thread(target=call)
    th.start()
    # first request in flight: reservation outstanding, zero usage recorded yet
    s = None
    for _ in range(200):
        s = gw_env.gw.state.summary()
        if s.get("reserved_output_tokens") == 400:
            break
        time.sleep(0.05)
    assert s["reserved_output_tokens"] == 400 and s["output_tokens"] == 0

    # an overlapping 400-token request must be rejected pre-dispatch
    status2, body2, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": [],
                                         "max_tokens": 400})
    assert status2 == 429 and body2["error"]["type"] == "cap-output"

    release.set()
    th.join(30)
    assert result["status"] == 200
    s = gw_env.gw.state.summary()
    assert s["output_tokens"] == 5 and s["reserved_output_tokens"] == 0
    server.shutdown()
    server.server_close()


def test_429_hard_stops_and_never_retries(gw_env):
    gw_env.set_stub([(429, {"code": "1113", "msg": "insufficient balance"})])
    status, body, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert status == 503 and body["error"]["type"] == "gateway-hard-stop"
    assert len(gw_env.stub.requests) == 1  # no retry on throttle
    # The 1113 balance code must win over the generic 429 so the dashboard
    # shows the recharge action, not a cryptic HTTP status — in both the
    # flat and the nested {"error": {"code"}} body shapes Z.AI returns.
    reason = gw_env.gw.state.summary()["stopped"]["reason"]
    assert "1113" in reason and "recharge" in reason
    status2, _, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert status2 == 503
    assert len(gw_env.stub.requests) == 1  # subsequent calls blocked locally


def test_1113_nested_under_error_key_surfaces_recharge(gw_env):
    gw_env.set_stub([(429, {"error": {"code": "1113", "message": "Insufficient balance or no resource package. Please recharge."}})])
    status, body, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert status == 503 and body["error"]["type"] == "gateway-hard-stop"
    reason = gw_env.gw.state.summary()["stopped"]["reason"]
    assert "1113" in reason and "recharge" in reason


def test_healthz_without_stop_key_does_not_500(gw_env):
    # Fresh state files carry no "stopped" key — /healthz must still answer.
    gw_env.gw.state.d.pop("stopped", None)
    status, body, _ = gw_env.srv.get("/healthz")
    assert status == 200 and body["stopped"] is None


class FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def opencode_gw(tmp_path, **env):
    base = {
        "GLM_TOKEN_FILE": str(tmp_path / "token.txt"),
        "GLM_STATE_DIR": str(tmp_path / "state"),
        "GATEWAY_UPSTREAM": "opencode",
        "OPENCODE_MODEL": "opencode-go/muse-spark-1.3-contributor",
    }
    base.update(env)
    (tmp_path / "token.txt").write_text("dummy\n")
    return glm_gateway.Gateway(env={**{k: v for k, v in {
        "GLM_UPSTREAM_URL": "unused", "GLM_DAILY_INPUT_CAP": "1000000",
        "GLM_DAILY_OUTPUT_CAP": "1000000", "GLM_DAILY_REQUEST_CAP": "250",
        "GLM_DEFAULT_REASONING_EFFORT": "high", "GLM_DEFAULT_MAX_TOKENS": "4096",
    }.items()}, **base})


def test_opencode_happy_path_joins_text_parts(tmp_path):
    gw = opencode_gw(tmp_path)
    out = ('{"type":"text","part":{"type":"text","text":"{\\"a\\": 1}"}}\n'
           '{"type":"step_start","part":{"type":"step-start"}}\n'
           'not-json\n'
           '{"type":"text","part":{"type":"text","text":"tail"}}\n')
    gw._run_cli = lambda argv, timeout: FakeProc(0, out, "")
    captured = {}
    def fake(argv, timeout):
        captured["argv"] = argv
        return FakeProc(0, out, "")
    gw._run_cli = fake
    status, resp = gw.call_upstream({"model": "glm-5.3-low", "reasoning_effort": "low", "messages": [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hi"}]})
    assert status == 200
    assert resp["choices"][0]["message"]["content"] == '{"a": 1}\ntail'
    assert resp["choices"][0]["finish_reason"] == "stop"  # zep-local keys on this
    assert resp["usage"]["total_tokens"] > 0
    spec = " ".join(captured["argv"])
    assert "muse-spark-1.3-contributor#high" in spec  # low effort -> high variant
    assert "SYSTEM:\nbe brief" in captured["argv"][-1]


def test_opencode_transient_on_plain_failure(tmp_path):
    gw = opencode_gw(tmp_path)
    gw._run_cli = lambda argv, timeout: FakeProc(1, "", "boom")
    status, resp = gw.call_upstream({"model": "glm-5.3-low", "messages": [{"role": "user", "content": "hi"}]})
    assert status is None
    assert gw.classify(status, resp)[0] == "transient"


def test_opencode_quota_markers_hard_stop(tmp_path):
    gw = opencode_gw(tmp_path)
    gw._run_cli = lambda argv, timeout: FakeProc(1, "", "Error: insufficient balance")
    status, resp = gw.call_upstream({"model": "glm-5.3-low", "messages": [{"role": "user", "content": "hi"}]})
    assert status == 429
    kind, reason = gw.classify(status, resp)
    assert kind == "hard-stop" and "opencode-go" in reason


def test_5xx_retried_exactly_once_then_success(gw_env):
    gw_env.set_stub([(500, {"error": "boom"}), (200, {"usage": USAGE})])
    status, _, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert status == 200
    assert len(gw_env.stub.requests) == 2


def test_5xx_twice_returns_502(gw_env):
    gw_env.set_stub([(502, {"error": "bad"})])
    status, _, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert status == 502
    assert len(gw_env.stub.requests) == 2  # 1 initial + 1 retry


def test_upstream_token_forwarded_from_file(gw_env):
    gw_env.set_stub([(200, {"usage": USAGE})])
    gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert gw_env.stub.requests[-1]["auth"] == "Bearer sk-test-token"


def test_token_rotation_picked_up(gw_env, tmp_path):
    gw_env.set_stub([(200, {"usage": USAGE})])
    token_path = gw_env.gw.token.path
    gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    with open(token_path, "w") as f:
        f.write("sk-rotated-token")
    gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert gw_env.stub.requests[-1]["auth"] == "Bearer sk-rotated-token"


def test_logs_contain_no_secrets_or_prompts(gw_env):
    gw_env.set_stub([(200, {"usage": USAGE})])
    secret_prompt = "SECRET-CONTENT-XYZ"
    gw_env.srv.post({"model": "glm-5.3-low",
                     "messages": [{"role": "user", "content": secret_prompt}]})
    log_path = os.path.join(os.path.dirname(str(gw_env.gw.state.path)),
                            "gateway-usage.jsonl")
    with open(log_path) as f:
        contents = f.read()
    assert secret_prompt not in contents
    assert "sk-test-token" not in contents
    assert "messages" not in contents


def test_models_endpoint(gw_env):
    req = urllib.request.Request(
        f"http://127.0.0.1:{gw_env.srv.port}/v1/models")
    with urllib.request.urlopen(req, timeout=5) as r:
        data = json.loads(r.read().decode())
    ids = {m["id"] for m in data["data"]}
    assert {"glm-5.3-low", "glm-5.3-high", "glm-5.3-max", "glm-5.3"} == ids


def test_rollover_does_not_release_new_day_reservations(tmp_path, monkeypatch):
    day = ["2026-09-04"]
    monkeypatch.setattr(glm_gateway.State, "_today", lambda self: day[0])
    state = make_gateway(tmp_path).state
    reserved_day = state.reserve(400)
    day[0] = "2026-09-05"
    assert state.summary()["requests"] == 0
    state.reserve(200)
    state.reconcile(400, 10, 5, reserved_day)
    assert state.summary()["reserved_output_tokens"] == 200
    assert state.summary()["output_tokens"] == 5


def test_exact_input_cap_rejects_dispatch(gw_env):
    gw_env.set_stub([(200, {"usage": USAGE})])
    gw_env.gw.state.caps["input"] = 100
    assert gw_env.srv.post({"model": "glm-5.3-low", "messages": []})[0] == 200
    status, _, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": []})
    assert status == 429
    assert len(gw_env.stub.requests) == 1


def test_health_reports_reachable_but_not_ready(gw_env):
    gw_env.gw.state.hard_stop("test quota stop")
    with urllib.request.urlopen(
        f"http://127.0.0.1:{gw_env.srv.port}/healthz", timeout=5
    ) as response:
        data = json.loads(response.read())
    assert data["reachable"] is True
    assert data["ready"] is False
    assert "test quota stop" in data["ready_detail"]


# ── response_format honesty plumbing (2026-11-07) ────────────────────────

def test_bad_response_format_rejected(gw_env):
    status, body, _ = gw_env.srv.post({"model": "glm-5.3-low", "messages": [],
                                       "response_format": {"type": "xml"}})
    assert status == 400
    assert "response_format" in body["error"]["message"]


def test_response_format_forwarded_and_logged_native(gw_env):
    gw_env.set_stub([(200, {"choices": [{"message": {"content": "{}"}}],
                            "usage": USAGE})])
    status, _, _ = gw_env.srv.post({"model": "glm-5.3-max", "messages": [],
                                    "response_format": {"type": "json_object"}})
    assert status == 200
    assert gw_env.stub.requests[-1]["body"]["response_format"] == {"type": "json_object"}
    with open(gw_env.gw.usage_log) as f:
        row = json.loads(f.read().strip().splitlines()[-1])
    assert row["json_mode"] == "native"


def test_opencode_json_mode_prompt_only_and_logged(tmp_path):
    gw = opencode_gw(tmp_path)
    out = '{"type":"text","part":{"type":"text","text":"{\\"a\\": 1}"}}\n'
    prompts = {}
    def fake(argv, timeout):
        prompts["prompt"] = argv[-1]
        return FakeProc(0, out, "")
    gw._run_cli = fake
    status, _ = gw.chat_completions(
        {"model": "glm-5.3-max", "messages": [{"role": "user", "content": "hi"}],
         "response_format": {"type": "json_object"}})
    assert status == 200
    assert "ONLY a single valid JSON object" in prompts["prompt"]
    with open(gw.usage_log) as f:
        row = json.loads(f.read().strip().splitlines()[-1])
    assert row["json_mode"] == "prompt-only"


def test_no_response_format_logs_none(tmp_path):
    gw = opencode_gw(tmp_path)
    out = '{"type":"text","part":{"type":"text","text":"hi"}}\n'
    gw._run_cli = lambda argv, timeout: FakeProc(0, out, "")
    status, _ = gw.chat_completions(
        {"model": "glm-5.3-low", "messages": [{"role": "user", "content": "hi"}]})
    assert status == 200
    with open(gw.usage_log) as f:
        row = json.loads(f.read().strip().splitlines()[-1])
    assert row["json_mode"] == "none"
