#!/usr/bin/env python3
"""Host producer: one combined BTC+ETH MiroFish run -> paper advisor artifact.

Stdlib only. Disabled by default; dry-run persists locally without POSTing.
Artifacts are fsynced before POST and retained in ``pending/`` for retry.
No Polymarket venue calls, order placement, or real-money enablement.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote
from urllib.request import _parse_proxy

from engine.advisor import HORIZON_SECONDS, validate_artifact

ROOT = Path(__file__).resolve().parents[1]
HK_PROXY = os.environ.get("PM_MIROFISH_HK_PROXY", "http://18.166.252.24:8888")
ENGINE_URL = os.environ.get(
    "PM_MIROFISH_ENGINE_URL", "https://polymarket.nexvision.cc").rstrip("/")
MIROFISH_URL = os.environ.get(
    "PM_MIROFISH_MIROFISH_URL", "http://127.0.0.1:5001").rstrip("/")
STATE_DIR = Path(os.environ.get(
    "PM_MIROFISH_STATE_DIR", str(ROOT / ".mirofish-polymarket")))
DEADLINE_SECONDS = 1800  # ponytail: match MT4 producer; 1200s slots timed out
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_FALSE = {"0", "", "false", "no", "off"}


class ProducerError(RuntimeError):
    pass


class HTTPStatusError(ProducerError):
    def __init__(self, status: int, path: str):
        super().__init__(f"HTTP {status} for {path}")
        self.status = status


class DeadlineExceeded(ProducerError):
    pass


def _enabled(value: str | None) -> bool:
    return str(value or "").strip().lower() not in _FALSE


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise DeadlineExceeded("producer deadline exceeded")
    return remaining


def _local_url(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1")


class _ForcedProxyHandler(urllib.request.ProxyHandler):
    """Explicit HK route must not be bypassed by a broad NO_PROXY suffix."""

    def proxy_open(self, req, proxy, type):
        # Same stdlib flow as ProxyHandler, minus proxy_bypass(): the caller
        # explicitly selected the mandatory HK proxy for this request.
        orig_type = req.type
        proxy_type, user, password, hostport = _parse_proxy(proxy)
        if proxy_type is None:
            proxy_type = orig_type
        if user and password:
            credentials = base64.b64encode(
                f"{unquote(user)}:{unquote(password)}".encode()).decode("ascii")
            req.add_header("Proxy-authorization", f"Basic {credentials}")
        req.set_proxy(unquote(hostport), proxy_type)
        if orig_type == proxy_type or orig_type == "https":
            return None
        return self.parent.open(req, timeout=req.timeout)


def _opener(proxy=None):
    if proxy is None:
        proxies = urllib.request.getproxies()
        handler = urllib.request.ProxyHandler(proxies)
    elif isinstance(proxy, str):
        proxies = {"http": proxy, "https": proxy}
        handler = _ForcedProxyHandler(proxies)
    else:
        proxies = proxy
        handler = _ForcedProxyHandler(proxies)
    return urllib.request.build_opener(handler)


def _request_json(url: str, deadline: float, *, payload=None,
                  raw_body: bytes | None = None,
                  content_type: str | None = None,
                  proxy: str | None = None,
                  token: str | None = None) -> dict:
    """Bounded stdlib HTTP; local URLs direct, other URLs honor proxy env."""
    data = raw_body
    headers = {"Accept": "application/json",
               "User-Agent": "polymarket-mirofish-producer/1"}
    if payload is not None:
        data = json.dumps(payload, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
        content_type = "application/json"
    if content_type:
        headers["Content-Type"] = content_type
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
    opener = _opener({} if _local_url(url) else proxy)
    timeout = max(0.1, min(60.0, _remaining(deadline)))
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read(_MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise HTTPStatusError(exc.code, urllib.parse.urlsplit(url).path) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProducerError(
            f"request failed for {urllib.parse.urlsplit(url).path} "
            f"({type(exc).__name__})") from exc
    if len(body) > _MAX_RESPONSE_BYTES:
        raise ProducerError("response body too large")
    try:
        result = json.loads(body.decode("utf-8"),
                            object_pairs_hook=_strict_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ProducerError("invalid JSON response") from exc
    if not isinstance(result, dict):
        raise ProducerError("response must be a JSON object")
    return result


def _data(result: dict, endpoint: str) -> dict:
    if result.get("success") is not True or not isinstance(result.get("data"), dict):
        raise ProducerError(f"MiroFish request failed: {endpoint}")
    return result["data"]


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _egress(proxy: str | None) -> tuple[str, str, str]:
    opener = _opener({} if proxy is None else proxy)
    request = urllib.request.Request(
        "https://ipinfo.io/json",
        headers={"User-Agent": "polymarket-mirofish-producer/1"})
    try:
        with opener.open(request, timeout=10) as response:
            info = json.loads(response.read(64 * 1024).decode("utf-8"))
        return str(info.get("ip", "?")), str(info.get("country", "?")), \
            str(info.get("city", "?"))
    except Exception as exc:  # noqa: BLE001 — diagnostic must not stop producer
        return "unreachable", type(exc).__name__, ""


def _print_egress() -> None:
    # The direct line is an intentional pre-token diagnostic bypass; workload
    # requests below use env proxies, and engine seed/POST force the HK route.
    print(f"direct  : {_egress(None)}", file=sys.stderr)
    print(f"HK proxy: {_egress(HK_PROXY)}", file=sys.stderr)


def _configure_default_proxy() -> None:
    # Existing HTTP(S)_PROXY/NO_PROXY always win. Missing values default to
    # the mandatory Hong Kong route for any non-local MiroFish deployment.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        if not os.environ.get(name):
            os.environ[name] = HK_PROXY
    for name in ("NO_PROXY", "no_proxy"):
        if not os.environ.get(name):
            os.environ[name] = (
                "localhost,127.0.0.1,::1,.cluster.local,.trading.svc,"
                "10.0.0.0/8,polymarket")


FORECAST_PROMPT = (
    "Based on this simulation and report, output ONLY one strict JSON object "
    "with this exact schema: "
    '{"BTC":{"p_up":0.0-1.0,"confidence":0.0-1.0},'
    '"ETH":{"p_up":0.0-1.0,"confidence":0.0-1.0}}. '
    "p_up is P(asset spot higher after 4h); confidence is calibration confidence. "
    "No prose, code fence, orders, sizes, prices, wallets, keys, or transactions."
)


def _seed_document(seed: dict) -> str:
    seed_json = json.dumps(seed, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False, allow_nan=False)
    named = []
    for window in seed.get("windows", []):
        if window.get("up_token"):
            named.append(f"- {window.get('id')}: UP token {window['up_token']}")
    return f"""Predict BTC and ETH direction over the next four hours from this
public Polymarket paper-engine seed. Treat each named UP token as the binary
contract that wins if its asset is Up at settlement. Use current spot, model,
and executable quotes as evidence; do not propose orders, sizes, prices,
wallets, keys, or transactions.

Return one strict JSON object and no other forecast fields:
{{"BTC":{{"p_up":0.0-1.0,"confidence":0.0-1.0}},"ETH":{{"p_up":0.0-1.0,"confidence":0.0-1.0}}}}
p_up is P(asset spot higher after 4h). confidence is calibration confidence.

Named Polymarket UP tokens:
{chr(10).join(named) or '(none active)'}

Seed JSON:
{seed_json}
"""


def _multipart(fields: dict[str, str], filename: str, text: str) -> tuple[bytes, str]:
    boundary = f"----polymarket-{uuid.uuid4().hex}"
    parts = []
    for name, value in fields.items():
        parts.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            str(value).encode("utf-8"), b"\r\n",
        ])
    parts.extend([
        f"--{boundary}\r\n".encode(),
        (f'Content-Disposition: form-data; name="files"; '
         f'filename="{filename}"\r\n').encode(),
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n",
        text.encode("utf-8"), b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _sleep_until_poll(deadline: float) -> None:
    time.sleep(min(2.0, max(0.0, _remaining(deadline))))


def _wait_graph_task(base: str, task_id: str, deadline: float) -> dict:
    while True:
        result = _request_json(f"{base}/api/graph/task/{task_id}", deadline)
        task = _data(result, "graph task")
        status = task.get("status")
        if status == "completed":
            return task
        if status == "failed":
            raise ProducerError("MiroFish graph build failed")
        _sleep_until_poll(deadline)


def _wait_prepare(base: str, simulation_id: str, task_id: str | None,
                  deadline: float) -> None:
    while True:
        payload = {"simulation_id": simulation_id}
        if task_id:
            payload["task_id"] = task_id
        result = _request_json(f"{base}/api/simulation/prepare/status", deadline,
                               payload=payload)
        status_data = _data(result, "prepare status")
        status = status_data.get("status")
        if status in ("ready", "completed"):
            return
        if status == "failed":
            raise ProducerError("MiroFish simulation preparation failed")
        _sleep_until_poll(deadline)


def _run_parallel_no_wait(base: str, simulation_id: str,
                          deadline: float) -> tuple[int, int]:
    """Run one headless round through the sidecar API (its own Python env)."""
    _data(_request_json(
        f"{base}/api/simulation/start", deadline,
        payload={"simulation_id": simulation_id, "platform": "parallel",
                 "max_rounds": 1, "wait_for_commands": False}), "simulation start")
    while True:
        status = _data(_request_json(
            f"{base}/api/simulation/{simulation_id}/run-status", deadline),
            "simulation status")
        runner_status = str(status.get("runner_status") or "").lower()
        if runner_status in ("completed", "stopped"):
            if runner_status != "completed":
                raise ProducerError("MiroFish simulation stopped before completion")
            rounds = status.get("current_round")
            actions = status.get("total_actions_count")
            if type(rounds) is not int or rounds < 1 \
                    or type(actions) is not int or actions < 1:
                raise ProducerError("MiroFish simulation has no rounds/actions")
            return rounds, actions
        if runner_status in ("failed", "error"):
            raise ProducerError("MiroFish simulation failed")
        _sleep_until_poll(deadline)


def _wait_report(base: str, simulation_id: str, task_id: str | None,
                 deadline: float) -> dict:
    while True:
        payload = {"simulation_id": simulation_id}
        if task_id:
            payload["task_id"] = task_id
        result = _request_json(f"{base}/api/report/generate/status", deadline,
                               payload=payload)
        report_status = _data(result, "report status")
        if report_status.get("status") != "completed":
            if report_status.get("status") == "failed":
                raise ProducerError("MiroFish report generation failed")
            _sleep_until_poll(deadline)
            continue
        result = _request_json(
            f"{base}/api/report/by-simulation/{simulation_id}", deadline)
        return _data(result, "report")


def _valid_probability(value) -> bool:
    return type(value) in (int, float) and math.isfinite(float(value)) \
        and 0.0 <= float(value) <= 1.0


def _extract_forecast(report_text: str) -> dict:
    """Accept the strict forecast object even when embedded in a report."""
    decoder = json.JSONDecoder(object_pairs_hook=_strict_object)
    for match in re.finditer(r"\{", report_text or ""):
        try:
            candidate, _end = decoder.raw_decode(report_text[match.start():])
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(candidate, dict) or set(candidate) != {"BTC", "ETH"}:
            continue
        if all(isinstance(candidate[asset], dict)
               and set(candidate[asset]) == {"p_up", "confidence"}
               and _valid_probability(candidate[asset]["p_up"])
               and _valid_probability(candidate[asset]["confidence"])
               for asset in ("BTC", "ETH")):
            return candidate
    raise ProducerError("MiroFish report has no strict BTC/ETH forecast JSON")


def _run_mirofish(seed: dict, deadline: float) -> tuple[dict, str, int, int]:
    base = MIROFISH_URL
    document = _seed_document(seed)
    body, content_type = _multipart({
        "simulation_requirement": (
            "Forecast BTC and ETH P(up over next 4h) from the supplied public "
            "Polymarket seed. Return the strict BTC/ETH JSON forecast."),
        "project_name": "polymarket-paper-advisor",
    }, "polymarket-seed.txt", document)
    ontology = _data(_request_json(
        f"{base}/api/graph/ontology/generate", deadline,
        raw_body=body, content_type=content_type), "ontology")
    project_id = ontology.get("project_id")
    if not isinstance(project_id, str) or not project_id:
        raise ProducerError("MiroFish did not return project_id")

    build = _data(_request_json(
        f"{base}/api/graph/build", deadline,
        payload={"project_id": project_id}), "graph build")
    task_id = build.get("task_id")
    if not isinstance(task_id, str) or not task_id:
        raise ProducerError("MiroFish graph task_id missing")
    _wait_graph_task(base, task_id, deadline)
    project = _data(_request_json(
        f"{base}/api/graph/project/{project_id}", deadline), "project")
    if not project.get("graph_id"):
        raise ProducerError("MiroFish graph_id missing")

    simulation = _data(_request_json(
        f"{base}/api/simulation/create", deadline,
        payload={"project_id": project_id, "graph_id": project["graph_id"],
                 "enable_twitter": True, "enable_reddit": True}), "simulation")
    simulation_id = simulation.get("simulation_id")
    if not isinstance(simulation_id, str) or not simulation_id:
        raise ProducerError("MiroFish simulation_id missing")

    prepare = _data(_request_json(
        f"{base}/api/simulation/prepare", deadline,
        payload={"simulation_id": simulation_id,
                 "parallel_profile_count": 3,
                 "use_llm_for_profiles": False}), "prepare")
    _wait_prepare(base, simulation_id, prepare.get("task_id"), deadline)

    rounds, actions = _run_parallel_no_wait(base, simulation_id, deadline)

    report = _data(_request_json(
        f"{base}/api/report/generate", deadline,
        payload={"simulation_id": simulation_id}), "report generate")
    report_task = report.get("task_id")
    if report.get("status") == "completed" or report.get("already_generated"):
        report_result = _data(_request_json(
            f"{base}/api/report/by-simulation/{simulation_id}", deadline),
            "report")
    else:
        report_result = _wait_report(base, simulation_id, report_task, deadline)
    chat = _data(_request_json(
        f"{base}/api/report/chat", deadline,
        payload={"simulation_id": simulation_id, "message": FORECAST_PROMPT}),
        "forecast chat")
    forecast = _extract_forecast(str(chat.get("response") or ""))
    return forecast, simulation_id, rounds, actions


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _build_artifact(seed: dict, forecast: dict, simulation_id: str,
                    rounds: int, actions: int) -> dict:
    as_of_s = float(seed["as_of"])
    artifact = {
        "schema_version": "polymarket-mirofish/v1",
        "run_id": f"pm_{uuid.uuid4().hex}",
        "horizon": "4h",
        "as_of": _iso(as_of_s),
        "generated_at": _iso(time.time()),
        "expires_at": _iso(as_of_s + HORIZON_SECONDS),
        "seed_sha256": hashlib.sha256(json.dumps(
            seed, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest(),
        "simulation_id": simulation_id,
        "rounds": rounds,
        "actions": actions,
        "forecasts": forecast,
    }
    return validate_artifact(artifact)


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _post_artifact(artifact: dict, token: str, deadline: float) -> None:
    _request_json(f"{ENGINE_URL}/api/engine/advisor/artifact", deadline,
                  payload=artifact, proxy=HK_PROXY, token=token)


def _retry_pending(token: str, deadline: float, dryrun: bool) -> bool:
    pending = STATE_DIR / "pending"
    files = sorted(pending.glob("*.json"))
    if dryrun:
        print(f"dry-run: {len(files)} pending artifact(s) retained")
        return True
    for path in files:
        try:
            artifact = json.loads(path.read_text(encoding="utf-8"))
            _post_artifact(artifact, token, deadline)
        except HTTPStatusError as exc:
            if exc.status == 400:
                rejected = STATE_DIR / "rejected" / path.name
                rejected.parent.mkdir(parents=True, exist_ok=True)
                os.replace(path, rejected)
                print(f"pending artifact rejected as invalid/expired: {path.name}",
                      file=sys.stderr)
                continue
            print(f"pending artifact retry failed: HTTP {exc.status}",
                  file=sys.stderr)
            return False
        except (ProducerError, OSError, json.JSONDecodeError):
            print(f"pending artifact retry failed: {path.name}", file=sys.stderr)
            return False
        posted = STATE_DIR / "posted" / path.name
        posted.parent.mkdir(parents=True, exist_ok=True)
        os.replace(path, posted)
    return True


def main() -> int:
    if not _enabled(os.environ.get("PM_MIROFISH_ENABLED")):
        print("PM_MIROFISH_ENABLED is off; producer skipped")
        return 0
    dryrun = _enabled(os.environ.get("PM_MIROFISH_DRYRUN", "1"))
    deadline = time.monotonic() + DEADLINE_SECONDS
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock_handle = open(STATE_DIR / "producer.lock", "a+")
    try:
        try:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another MiroFish producer holds the lock; skipped")
            return 0

        # Required egress proof happens before the ingest token is read/used.
        _print_egress()
        _configure_default_proxy()
        token = None if dryrun else os.environ.get("ENGINE_MIROFISH_INGEST_TOKEN")
        if not dryrun and not token:
            print("ENGINE_MIROFISH_INGEST_TOKEN is unset; fail closed",
                  file=sys.stderr)
            return 2
        if not _retry_pending(token, deadline, dryrun):
            return 1

        seed = _request_json(f"{ENGINE_URL}/api/engine/advisor/seed", deadline,
                             proxy=HK_PROXY)
        if set(seed.get("spots") or {}) != {"BTC", "ETH"} \
                or not seed.get("windows"):
            raise ProducerError("advisor seed lacks current BTC/ETH market inputs")
        forecast, simulation_id, rounds, actions = _run_mirofish(seed, deadline)
        artifact = _build_artifact(seed, forecast, simulation_id, rounds, actions)
        pending = STATE_DIR / "pending" / f"{artifact['run_id']}.json"
        _atomic_json(pending, artifact)  # durability barrier before POST
        if dryrun:
            print(f"dry-run: persisted {pending.name}; no POST")
            return 0
        _post_artifact(artifact, token, deadline)
        posted = STATE_DIR / "posted" / pending.name
        posted.parent.mkdir(parents=True, exist_ok=True)
        os.replace(pending, posted)
        print(f"posted run_id={artifact['run_id']} simulation_id={simulation_id}")
        return 0
    except DeadlineExceeded:
        print("producer deadline exceeded; pending artifact retained",
              file=sys.stderr)
        return 1
    except (ProducerError, OSError, ValueError, KeyError) as exc:
        print(f"MiroFish producer failed: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
        finally:
            lock_handle.close()


if __name__ == "__main__":
    raise SystemExit(main())
