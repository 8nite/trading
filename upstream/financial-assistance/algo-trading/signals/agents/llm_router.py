"""LLM Provider Router — Multi-Provider Fallback for the Debate Engine

Inspired by ValueCell's `adapters/models/factory.py` pattern (per-agent YAML
config + per-fallback-provider model mapping), but implemented in ~300 lines
of stdlib + `requests` to avoid adopting the Agno framework.

Why: debate calls are the highest-stakes LLM usage in the system. A single
provider outage (DeepSeek 4xx/5xx, SiliconFlow rate limit) would otherwise
silently degrade us to rule-based debates. The router provides:

  1. Multi-provider chain with ordered fallback
  2. Per-call MongoDB logging (provider, model, tokens, cost, latency)
  3. Daily cost cap (refuses new calls above $LLM_DAILY_COST_CAP_USD)
  4. Lazy provider registration (only enabled providers are instantiated)

Providers are added in priority order. The first one to return a non-empty
text wins. Failures are logged but do not stop the chain.

Default chain (env-driven, can be empty if no API keys are set):
  1. opencode CLI (DeepSeek V4 Pro max)        — primary, our existing path
  2. OpenAI-compatible (DEBATE_LLM_*)         — optional, if DEBATE_LLM_API_KEY set
  3. SiliconFlow (Qwen3-235B-Thinking)        — optional, if SILICONFLOW_API_KEY set
  4. OpenRouter (Gemini 2.5 Flash)            — optional, if OPENROUTER_API_KEY set

The final fallback is always the rule-based debate in debate.py:544 — the
router just returns None and the caller handles it.

Usage:
    from signals.agents.llm_router import call_llm
    text = call_llm(prompt, agent="debate", timeout=60)
    if text is None:
        # all providers failed, fall back to rule-based
        ...
"""

from __future__ import annotations

import os
import re
import sys
import json
import time
import shutil
import tempfile
import subprocess
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from typing import Optional, List

import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from db.log_setup import get_logger
from db.mongo import get_collection

# override=True: algo-trading/.env is authoritative; ambient env from cron wrappers
# (root .env sourced first) must not pin stale provider config. 2026-10-13 fix.
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"), override=True)

log = get_logger(__name__)

LLM_CALLS_COLLECTION = "llm_calls"
DAILY_COST_CAP_USD = float(os.getenv("LLM_DAILY_COST_CAP_USD", "10.0"))

# Approximate USD per 1M tokens (input/output blended). These are conservative
# estimates — adjust as pricing changes. Used for cost-cap enforcement.
# opencode CLI is platform-billed; plug in your actual blended rates via
# OPENCODE_COST_IN_PER_MIL / OPENCODE_COST_OUT_PER_MIL so the $/day cap is
# verifiable (default 0 = unknown → cost not counted).
_PROVIDER_COSTS: dict[str, dict[str, float]] = {
    "opencode":      {"in": float(os.getenv("OPENCODE_COST_IN_PER_MIL", "0.0")),
                      "out": float(os.getenv("OPENCODE_COST_OUT_PER_MIL", "0.0"))},
    "debate_api":    {"in": 0.6,  "out": 0.6},  # Moonshot/Kimi default
    "siliconflow":   {"in": 0.3,  "out": 0.3},  # Qwen3-235B-Thinking
    "openrouter":    {"in": 0.15, "out": 0.6},  # Gemini 2.5 Flash
}


@dataclass
class LLMResponse:
    """A single LLM provider response."""
    text: str
    provider: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    tokens_estimated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


# ─────────────────────────────────────────────────────────────────────
# Provider base + concrete implementations
# ─────────────────────────────────────────────────────────────────────


class LLMProvider:
    """Base class. `call()` returns LLMResponse or None on failure.

    Subclasses must set self.name and self.model in __init__.
    """
    name: str = "base"
    model: str = "unknown"
    type: str = "unknown"

    def call(self, prompt: str, timeout: int = 60,
             response_format: dict = None, system_prompt: str = None) -> Optional[LLMResponse]:
        raise NotImplementedError


class OpenCodeProvider(LLMProvider):
    """The opencode provider — supports both local HTTP server (:3030/:3031) and CLI fallback.

    First attempts fast HTTP session messaging against running opencode serve instance.
    Falls back to `opencode run --dangerously-skip-permissions` subprocess in /tmp if needed.
    """
    def __init__(self):
        self.name = "opencode"
        self.model = os.getenv("OPENCODE_DEBATE_MODEL", "opencode-go/muse-spark-1.3-contributor")
        self.variant = os.getenv("OPENCODE_DEBATE_VARIANT", "max")
        self.default_timeout = int(os.getenv("OPENCODE_DEBATE_TIMEOUT", "120"))
        self.type = "opencode-cli"

    def _estimate_cost(self, tokens_in: int, tokens_out: int) -> float:
        costs = _PROVIDER_COSTS.get(self.name, {"in": 0.0, "out": 0.0})
        return (tokens_in / 1_000_000) * costs["in"] + (tokens_out / 1_000_000) * costs["out"]

    def _call_http(self, prompt: str, timeout: int, system_prompt: str = None) -> Optional[LLMResponse]:
        server_urls = [
            os.getenv("OPENCODE_SERVER_URL", "").strip(),
            "http://127.0.0.1:3030",
            "http://127.0.0.1:3031",
        ]
        server_urls = [u for u in server_urls if u]

        model_name = self.model or "opencode-go/muse-spark-1.3-contributor"
        if "/" in model_name:
            provider_id, model_id = model_name.split("/", 1)
        else:
            provider_id, model_id = "opencode-go", model_name

        for base_url in server_urls:
            session_id = None
            try:
                sess_resp = requests.post(f"{base_url}/session", json={}, timeout=10)
                if sess_resp.status_code != 200:
                    continue
                session_id = sess_resp.json().get("id")
                if not session_id:
                    continue

                payload = {
                    "model": {
                        "providerID": provider_id,
                        "modelID": model_id,
                    },
                    "parts": [{"type": "text", "text": prompt}],
                }
                if self.variant:
                    payload["variant"] = self.variant
                if system_prompt:
                    payload["system"] = system_prompt

                msg_resp = requests.post(
                    f"{base_url}/session/{session_id}/message",
                    json=payload,
                    timeout=timeout,
                )
                if msg_resp.status_code != 200:
                    log.warning(f"opencode server {base_url} returned {msg_resp.status_code}: {msg_resp.text[:200]}")
                    continue

                data = msg_resp.json()
                text_parts = [
                    p["text"] for p in data.get("parts", [])
                    if p.get("type") == "text" and "text" in p
                ]
                output = "\n".join(text_parts).strip()
                if not output:
                    continue

                info = data.get("info", {}) or {}
                tokens = info.get("tokens", {}) or {}
                tokens_in = tokens.get("input", 0) or max(1, len(prompt) // 4)
                tokens_out = tokens.get("output", 0) or max(1, len(output) // 4)
                cost_usd = float(info.get("cost", 0.0) or self._estimate_cost(tokens_in, tokens_out))

                return LLMResponse(
                    text=output,
                    provider=self.name,
                    model=self.model,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    cost_usd=cost_usd,
                    tokens_estimated=(tokens.get("input") is None),
                )
            except Exception as e:
                log.debug(f"opencode HTTP call to {base_url} failed: {e}")
                continue
            finally:
                if session_id:
                    try:
                        requests.delete(f"{base_url}/session/{session_id}", timeout=3)
                    except Exception:
                        pass
        return None

    def call(self, prompt: str, timeout: int = None,
             response_format: dict = None, system_prompt: str = None) -> Optional[LLMResponse]:
        if timeout is None:
            timeout = self.default_timeout

        # 1. Fast HTTP path against resident opencode serve
        http_resp = self._call_http(prompt, timeout=timeout, system_prompt=system_prompt)
        if http_resp is not None:
            return http_resp

        # For the CLI path, response_format is not natively supported.
        # If a system_prompt is provided (e.g. date-stamped), prepend it.
        full_prompt = prompt
        if system_prompt:
            full_prompt = f"{system_prompt}\n\n{prompt}"
        try:
            opencode_bin = shutil.which("opencode") or "/home/herbert/.local/bin/opencode"
            if not os.path.exists(opencode_bin):
                log.error(f"opencode binary not found at {opencode_bin}")
                return None

            with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as f:
                f.write(prompt)
                prompt_file = f.name

            try:
                cmd = [
                    opencode_bin, "run",
                    "--dangerously-skip-permissions",
                ]
                # ponytail: opencode v2 CLI removed --variant; fold it into the
                # model spec (provider/model#variant). Passing --variant made the
                # CLI print help text (exit 0) which parsed as a "successful" LLM
                # reply and silently degraded every debate to rule-based fallback.
                model_spec = self.model or ""
                if self.variant and model_spec and "#" not in model_spec:
                    model_spec = f"{model_spec}#{self.variant}"
                if model_spec:
                    cmd.extend(["--model", model_spec])
                cmd.append(full_prompt)

                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    cwd="/tmp",
                    env={**os.environ, "NO_COLOR": "1", "TERM": "dumb"},
                )

                output = result.stdout.strip()
                ansi_escape = re.compile(r'\x1b\[[0-9;]*m')
                output = ansi_escape.sub('', output)
                output = re.sub(r'^>\s*[^.]+·\s*\S+\s*$', '', output, flags=re.MULTILINE).strip()

                if not output:
                    log.warning(f"opencode returned empty output (stderr: {result.stderr[:200]})")
                    return None

                # Token/cost telemetry: opencode's stderr carries a session event
                # with `tokens.input=... tokens.output=...` on completion. Parse the
                # last occurrence; if absent (older CLI) fall back to a char-based
                # estimate so llm_calls / the $/day cap are not blind.
                tokens_in = tokens_out = 0
                tokens_estimated = True
                for m in re.finditer(r'tokens\.input=(\d+)\s+tokens\.output=(\d+)', result.stderr):
                    tokens_in, tokens_out = int(m.group(1)), int(m.group(2))
                if tokens_in or tokens_out:
                    tokens_estimated = False
                else:
                    tokens_in = max(1, len(prompt) // 4)
                    tokens_out = max(1, len(output) // 4)

                return LLMResponse(
                    text=output,
                    provider=self.name,
                    model=self.model,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    cost_usd=self._estimate_cost(tokens_in, tokens_out),
                    tokens_estimated=tokens_estimated,
                )
            finally:
                try:
                    os.unlink(prompt_file)
                except OSError:
                    pass

        except subprocess.TimeoutExpired:
            log.error(f"opencode timed out after {timeout}s")
            return None
        except Exception as e:
            log.error(f"opencode call failed: {e}")
            return None


class OpenAICompatProvider(LLMProvider):
    """Generic OpenAI-compatible chat completions provider.

    Works for: Moonshot/Kimi, SiliconFlow, OpenRouter, Ollama, any
    OpenAI-compatible endpoint. Uses `requests` directly (no openai lib
    dependency) — keeps the dep surface minimal.
    """
    def __init__(self, name: str, base_url: str, api_key: str, model: str,
                 temperature: float = 0.3, max_tokens: int = 300):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.type = "openai-compat"

    def call(self, prompt: str, timeout: int = 60,
             response_format: dict = None, system_prompt: str = None) -> Optional[LLMResponse]:
        if not self.api_key:
            return None
        try:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            sys_content = system_prompt or (
                "You are a financial AI that outputs ONLY valid JSON. No markdown, "
                "no explanation, no preamble — just the JSON object exactly as specified."
            )
            payload = {
                "model": self.model,
                "messages": [
                    {
                        "role": "system",
                        "content": sys_content,
                    },
                    {
                        "role": "user",
                        "content": prompt,
                    },
                ],
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
            }
            if response_format:
                payload["response_format"] = response_format
            resp = requests.post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()

            content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            if not content:
                log.warning(f"{self.name} returned empty content")
                return None

            usage = data.get("usage", {}) or {}
            tokens_in = int(usage.get("prompt_tokens", 0) or 0)
            tokens_out = int(usage.get("completion_tokens", 0) or 0)
            cost = self._estimate_cost(tokens_in, tokens_out)

            return LLMResponse(
                text=content,
                provider=self.name,
                model=self.model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=cost,
            )
        except requests.exceptions.Timeout:
            log.warning(f"{self.name} timed out after {timeout}s")
            return None
        except requests.exceptions.RequestException as e:
            log.warning(f"{self.name} request failed: {e}")
            return None
        except Exception as e:
            log.warning(f"{self.name} unexpected error: {e}")
            return None

    def _estimate_cost(self, tokens_in: int, tokens_out: int) -> float:
        costs = _PROVIDER_COSTS.get(self.name, {"in": 0.5, "out": 1.5})
        return (tokens_in / 1_000_000) * costs["in"] + (tokens_out / 1_000_000) * costs["out"]


# ─────────────────────────────────────────────────────────────────────
# Router
# ─────────────────────────────────────────────────────────────────────


class LLMRouter:
    """Tries providers in priority order, returns the first successful response.

    Each call logs to MongoDB `llm_calls` for cost tracking and post-hoc
    provider health analysis.
    """
    def __init__(self, providers: List[LLMProvider]):
        self.providers = providers

    def call(self, prompt: str, agent: str = "default", timeout: int = 60,
             response_format: dict = None, system_prompt: str = None) -> Optional[LLMResponse]:
        if not self.providers:
            log.warning("LLMRouter has no providers configured")
            return None

        if self._daily_cost_exceeded():
            log.warning(f"LLM daily cost cap (${DAILY_COST_CAP_USD}) exceeded; refusing call")
            return None

        for provider in self.providers:
            log.debug(f"Trying provider {provider.name} for agent={agent}")
            try:
                start = time.time()
                response = provider.call(prompt, timeout=timeout,
                                         response_format=response_format,
                                         system_prompt=system_prompt)
                elapsed_ms = int((time.time() - start) * 1000)

                if response and response.text:
                    response.latency_ms = elapsed_ms
                    log.info(
                        f"LLM call succeeded via {provider.name} "
                        f"(model={provider.model}, latency={elapsed_ms}ms, "
                        f"tokens_in={response.tokens_in}, tokens_out={response.tokens_out})"
                    )
                    self._log_call(agent, response, success=True)
                    return response
                else:
                    self._log_call(agent, None, success=False, error="empty_response",
                                    provider=provider.name, latency_ms=elapsed_ms)
            except Exception as e:
                log.warning(f"Provider {provider.name} raised: {e}")
                self._log_call(agent, None, success=False, error=str(e),
                                provider=provider.name)

        log.error(f"All {len(self.providers)} LLM providers failed for agent={agent}")
        return None

    def _log_call(self, agent: str, response: Optional[LLMResponse],
                  success: bool, error: Optional[str] = None,
                  provider: Optional[str] = None, latency_ms: int = 0) -> None:
        try:
            doc = {
                "agent": agent,
                "success": success,
                "ts": time.time(),
                "ts_iso": datetime.now(timezone.utc).isoformat(),
            }
            if response:
                doc.update(response.to_dict())
            elif provider:
                doc["provider"] = provider
                doc["latency_ms"] = latency_ms
            if error:
                doc["error"] = error
            get_collection(LLM_CALLS_COLLECTION).insert_one(doc)
        except Exception as e:
            log.debug(f"llm_calls log failed: {e}")

    def _daily_cost_exceeded(self) -> bool:
        """Sum last 24h cost from llm_calls; refuse if >= cap."""
        if DAILY_COST_CAP_USD <= 0:
            return False
        try:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
            pipeline = [
                {"$match": {"ts": {"$gte": cutoff.timestamp()}, "success": True}},
                {"$group": {"_id": None, "total": {"$sum": "$cost_usd"}}},
            ]
            cursor = get_collection(LLM_CALLS_COLLECTION).aggregate(pipeline)
            for row in cursor:
                total = row.get("total", 0.0) or 0.0
                if total >= DAILY_COST_CAP_USD:
                    return True
            return False
        except Exception as e:
            log.debug(f"daily cost check failed: {e}")
            return False


# ─────────────────────────────────────────────────────────────────────
# Default singleton — built from env vars
# ─────────────────────────────────────────────────────────────────────


_default_router: Optional[LLMRouter] = None


def _build_default_router() -> LLMRouter:
    """Build the default provider chain. Providers with no credentials are skipped.

    Order:
      1. opencode CLI (always added — it's the primary path)
      2. DEBATE_LLM_API_KEY provider (if set)
      3. SILICONFLOW_API_KEY provider (if set)
      4. OPENROUTER_API_KEY provider (if set)
    """
    providers: List[LLMProvider] = []

    # 1. opencode CLI — always present
    providers.append(OpenCodeProvider())

    # 2. Generic OpenAI-compatible (Moonshot/Kimi, etc.) — if key set
    debate_key = os.getenv("DEBATE_LLM_API_KEY", "").strip()
    if debate_key:
        providers.append(OpenAICompatProvider(
            name=os.getenv("DEBATE_LLM_PROVIDER_NAME", "debate_api"),
            base_url=os.getenv("DEBATE_LLM_BASE_URL", "https://api.moonshot.cn/v1"),
            api_key=debate_key,
            model=os.getenv("DEBATE_LLM_MODEL", "kimi-k2-turbo-preview"),
            temperature=float(os.getenv("DEBATE_LLM_TEMPERATURE", "0.3")),
            max_tokens=int(os.getenv("DEBATE_LLM_MAX_TOKENS", "300")),
        ))

    # 3. SiliconFlow (cheap Qwen, used for embeddings too)
    sf_key = os.getenv("SILICONFLOW_API_KEY", "").strip()
    if sf_key:
        providers.append(OpenAICompatProvider(
            name="siliconflow",
            base_url=os.getenv("SILICONFLOW_BASE_URL", "https://api.siliconflow.cn/v1"),
            api_key=sf_key,
            model=os.getenv("SILICONFLOW_DEBATE_MODEL", "Qwen/Qwen3-235B-A22B-Thinking-2507"),
            temperature=0.3,
            max_tokens=300,
        ))

    # 4. OpenRouter (Gemini 2.5 Flash, used as last-resort paid fallback)
    or_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if or_key:
        providers.append(OpenAICompatProvider(
            name="openrouter",
            base_url="https://openrouter.ai/api/v1",
            api_key=or_key,
            model=os.getenv("OPENROUTER_DEBATE_MODEL", "google/gemini-2.5-flash"),
            temperature=0.3,
            max_tokens=300,
        ))

    return LLMRouter(providers)


def get_router() -> LLMRouter:
    """Return the default singleton router (lazy-init on first call)."""
    global _default_router
    if _default_router is None:
        _default_router = _build_default_router()
        log.info(
            f"LLM router initialized with {len(_default_router.providers)} provider(s): "
            f"{[p.name for p in _default_router.providers]}"
        )
    return _default_router


def reset_router() -> None:
    """Force re-init on next call. Useful for tests."""
    global _default_router
    _default_router = None


def call_llm(prompt: str, agent: str = "default", timeout: int = 60,
             response_format: dict = None, system_prompt: str = None) -> Optional[str]:
    """Public API: try providers in order, return text or None.

    Args:
        prompt: the prompt to send
        agent: identifier for cost/log tracking (e.g. "debate", "fundamentals")
        timeout: per-provider timeout in seconds
        response_format: optional dict for structured output (e.g.
                         {"type": "json_schema", "json_schema": {...}} or
                         {"type": "json_object"})
        system_prompt: optional system prompt (e.g. date-stamped prompt from llm_io)

    Returns:
        Response text, or None if all providers failed / cost cap exceeded.
    """
    response = get_router().call(prompt, agent=agent, timeout=timeout,
                                 response_format=response_format,
                                 system_prompt=system_prompt)
    return response.text if response else None


# ─────────────────────────────────────────────────────────────────────
# Jev shadow provider (SystemOne via LLM Zen) — 2026-11-05
# Shadow-only: JEV_ENABLED=0 default → call_jev no-ops (zero network).
# SystemOne takes state + typed questions (noul/choice/score), not messages.
# Models: jev-1.13-free (free, limited time) with paid fallback jev-1.13
# ($0.042/M input, output free). Evals log to `jev_calls` Mongo collection.
# ─────────────────────────────────────────────────────────────────────

JEV_VALID_TYPES = ("noul", "choice", "score")


def validate_jev_questions(questions) -> Optional[str]:
    """Return None when valid, else an error string. No network."""
    if not isinstance(questions, dict) or not questions:
        return "questions must be a non-empty dict"
    for key, q in questions.items():
        if not isinstance(q, dict):
            return f"question {key!r} must be a dict"
        qtype = q.get("type")
        if qtype not in JEV_VALID_TYPES:
            return f"question {key!r} has unknown type {qtype!r}"
        if not isinstance(q.get("instructions"), str) or not q["instructions"].strip():
            return f"question {key!r} needs non-empty instructions"
        if qtype == "choice":
            crit = q.get("criteria")
            if not isinstance(crit, dict) or not crit:
                return f"choice question {key!r} needs a criteria dict"
        elif qtype == "score":
            crit = q.get("criteria")
            if not isinstance(crit, list) or not crit:
                return f"score question {key!r} needs a criteria list"
    return None


@dataclass
class JevResponse:
    answers: dict
    provider: str = "jev"
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


def _jev_env():
    return {
        "endpoint": os.getenv("JEV_ENDPOINT",
                              "https://chassis-endpoint/inference/systemone/v1/systemone").strip(),
        "free": os.getenv("JEV_MODEL_FREE", "jev-1.13-free").strip(),
        "paid": os.getenv("JEV_MODEL_PAID", "jev-1.13").strip(),
        "timeout": int(os.getenv("JEV_TIMEOUT", "30")),
        "fallback": os.getenv("JEV_FALLBACK_PAID", "1").lower() in ("1", "true", "yes", "on"),
    }


class JevProvider:
    """SystemOne Jev client. `call()` returns JevResponse or None. No raises."""

    name = "jev"

    def _post(self, state: str, questions: dict, model: str, endpoint: str,
              timeout: int) -> Optional[JevResponse]:
        try:
            resp = requests.post(endpoint,
                                 json={"model": model, "state": state,
                                       "questions": questions},
                                 timeout=timeout)
        except Exception:
            return None
        if getattr(resp, "status_code", 0) != 200:
            return None
        try:
            payload = resp.json() or {}
        except Exception:
            return None
        answers = payload.get("answers")
        if not isinstance(answers, dict) or not answers:
            return None
        usage = payload.get("usage") or {}
        try:
            tokens_in = int(usage.get("input_tokens", 0) or 0)
        except (TypeError, ValueError):
            tokens_in = 0
        try:
            tokens_out = int(usage.get("output_tokens", 0) or 0)
        except (TypeError, ValueError):
            tokens_out = 0
        model_used = str(payload.get("model", model))
        cost = 0.0
        if "free" not in model_used:
            cost = round(tokens_in / 1_000_000 * 0.042, 6)
        return JevResponse(answers=answers, model=model_used,
                           tokens_in=tokens_in, tokens_out=tokens_out,
                           cost_usd=cost)

    def call(self, state: str, questions: dict,
             timeout: int = None) -> Optional[JevResponse]:
        cfg = _jev_env()
        start = time.time()
        res = self._post(state, questions, cfg["free"], cfg["endpoint"],
                         timeout or cfg["timeout"])
        if res is None and cfg["fallback"] and cfg["paid"] != cfg["free"]:
            res = self._post(state, questions, cfg["paid"], cfg["endpoint"],
                             timeout or cfg["timeout"])
        if res is not None:
            res.latency_ms = int((time.time() - start) * 1000)
        return res


_jev_provider: Optional[JevProvider] = None


def reset_jev_provider() -> None:
    """Drop the cached Jev singleton (tests / env changes)."""
    global _jev_provider
    _jev_provider = None


def call_jev(state: str, questions: dict, agent: str = "jev",
             timeout: int = None) -> Optional[dict]:
    """Shadow Jev call. Returns answers dict or None (abstain). Never raises."""
    if os.getenv("JEV_ENABLED", "0").lower() not in ("1", "true", "yes", "on"):
        return None
    if validate_jev_questions(questions) is not None:
        return None
    global _jev_provider
    if _jev_provider is None:
        _jev_provider = JevProvider()
    start = time.time()
    try:
        res = _jev_provider.call(state, questions, timeout=timeout)
    except Exception:
        res = None
    latency_ms = int((time.time() - start) * 1000)
    try:
        get_collection("jev_calls").insert_one({
            "agent": agent,
            "success": res is not None,
            "provider": "jev",
            "model": res.model if res else None,
            "tokens_in": res.tokens_in if res else 0,
            "tokens_out": res.tokens_out if res else 0,
            "cost_usd": res.cost_usd if res else 0.0,
            "latency_ms": latency_ms,
            "ts": time.time(),
            "ts_iso": datetime.now(timezone.utc).isoformat(),
        })
    except Exception as e:
        log.debug(f"jev_calls log failed: {e}")
    return res.answers if res else None


# ─────────────────────────────────────────────────────────────────────
# CLI for debugging
# ─────────────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="LLM router debug CLI")
    parser.add_argument("--prompt", required=True, help="Prompt to send")
    parser.add_argument("--agent", default="cli_test", help="Agent identifier for logging")
    parser.add_argument("--timeout", type=int, default=60, help="Per-provider timeout (s)")
    args = parser.parse_args()

    router = get_router()
    print(f"Configured providers: {[p.name for p in router.providers]}")
    response = router.call(args.prompt, agent=args.agent, timeout=args.timeout)
    if response:
        print(f"\n=== Response from {response.provider} ({response.model}) ===")
        print(f"Latency: {response.latency_ms}ms | Tokens in/out: {response.tokens_in}/{response.tokens_out}")
        print(f"Cost: ${response.cost_usd:.4f}")
        print()
        print(response.text[:2000])
    else:
        print("All providers failed.")
        sys.exit(1)
