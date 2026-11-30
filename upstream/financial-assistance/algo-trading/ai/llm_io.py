"""Shared structured-output ladder for LLM calls — architecture C2.

2-rung fallback:
  Rung 1 — json_schema response_format (provider-native strict mode)
  Rung 2 — json_object + schema-in-prompt + local validation + nullish coercion

Defensive parser:
  - invisible-rune removal (zero-width, BOM, C1 control chars)
  - Chinese full-width punctuation normalization
  - fenced-JSON stripping (```json ... ```)

Date stamping:
  - current trading date (America/New_York) injected into system prompts

Clean-room from research/03 quant-mind Q1 + AutoHedge patterns.
No code copied from any external repo.
"""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from datetime import datetime, timezone, timedelta
from typing import Any, Optional

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

NULLISH_STRINGS = frozenset({"n/a", "na", "none", "null", "-", "--", ""})

# Chinese full-width punctuation → ASCII equivalents
_PUNCT_MAP = {
    "\u3001": ",",   # 、
    "\u3002": ".",   # 。
    "\uff0c": ",",   # ，
    "\uff1a": ":",   # ：
    "\uff1b": ";",   # ；
    "\uff08": "(",   # （
    "\uff09": ")",   # ）
    "\u201c": '"',   # "
    "\u201d": '"',   # "
    "\u2018": "'",   # '
    "\u2019": "'",   # '
    "\u3010": "[",   # 【
    "\u3011": "]",   # 】
    "\u300a": "<",   # 《
    "\u300b": ">",   # 》
    "\uff0e": ".",   # ．
}

# Invisible / control characters to strip
# Zero-width: U+200B..U+200F, U+2060, U+FEFF (BOM)
# C1 control: U+0080..U+009F
_INVISIBLE_RE = re.compile(
    "[\u200b-\u200f\u2028\u2029\u2060\ufeff]"
    "|[\x80-\x9f]"
)

_ET_TZ = timezone(timedelta(hours=-5))  # America/New_York (EST; sufficient for date stamping)

DEFAULT_SYSTEM_PROMPT = (
    "You are a financial AI assistant that outputs ONLY valid JSON. "
    "No markdown, no explanation, no preamble — just the JSON object "
    "exactly as specified."
)

# ---------------------------------------------------------------------------
# Defensive parser
# ---------------------------------------------------------------------------

def strip_invisible_runes(text: str) -> str:
    """Remove invisible Unicode characters: zero-width, BOM, C1 controls."""
    return _INVISIBLE_RE.sub("", text)


def normalize_punctuation(text: str) -> str:
    """Normalize Chinese full-width punctuation to ASCII equivalents."""
    for wide, narrow in _PUNCT_MAP.items():
        text = text.replace(wide, narrow)
    return text


def strip_fenced_json(text: str) -> str:
    """Strip markdown JSON code fences (```json ... ``` or ``` ... ```).

    If the text contains fenced JSON, extract just the JSON content.
    Otherwise return the text unchanged.
    """
    if not text:
        return text
    text = text.strip()
    # Match ```json\n...\n``` or ```\n...\n```
    match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    # Also handle case where text starts with ``` but has no closing fence
    if text.startswith("```"):
        lines = text.split("\n")
        if lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().endswith("```"):
            lines[-1] = lines[-1].strip()[:-3]
        return "\n".join(lines).strip()
    return text


def defensive_parse(text: str) -> Optional[str]:
    """Full defensive parse pipeline: runes → punctuation → fences → extract JSON.

    Returns the cleaned JSON string if parseable, None if not.
    """
    if not text:
        return None
    text = strip_invisible_runes(text)
    text = normalize_punctuation(text)
    text = strip_fenced_json(text)
    text = text.strip()

    # Strategy 1: direct parse
    if text.startswith("{") and text.endswith("}"):
        try:
            json.loads(text)
            return text
        except json.JSONDecodeError:
            pass

    # Strategy 2: find first { and last }
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidate = text[start:end + 1]
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    return None


# ---------------------------------------------------------------------------
# Nullish coercion
# ---------------------------------------------------------------------------

def is_nullish(value: Any) -> bool:
    """Check if a value is nullish: None, 'N/A', 'None', '-', '', etc."""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in NULLISH_STRINGS
    return False


def nullish_coerce(value: Any, default: Any = None) -> Any:
    """Coerce nullish values to the default.

    'N/A', 'None', '-', null, '' → default
    Everything else → returned as-is.
    """
    if is_nullish(value):
        return default
    return value


def coerce_object(obj: dict, schema: dict) -> dict:
    """Recursively apply nullish coercion to an object based on a schema.

    Schema format (simplified JSON-schema-like):
    {
        "type": "object",
        "properties": {
            "field": {"type": "string|number|boolean|array|object", "optional": bool, "enum": [...]}
        },
        "required": ["field1", ...]  # optional
    }

    For each property:
    - If the value is nullish and the field is optional → set to None
    - If the value is nullish and the field is required → keep as-is (validation will catch it)
    - If the field is a number type and value is a numeric string → convert
    - Recurse into nested objects
    """
    if not isinstance(obj, dict):
        return obj
    if not isinstance(schema, dict):
        return obj

    properties = schema.get("properties", {})
    coerced = dict(obj)

    for field, field_schema in properties.items():
        if field not in coerced:
            continue
        value = coerced[field]
        field_type = field_schema.get("type", "string")
        optional = field_schema.get("optional", False)

        # Nullish coercion
        if is_nullish(value):
            coerced[field] = None if optional else value
            continue

        # Type coercion for numbers
        if field_type == "number" and isinstance(value, str):
            try:
                coerced[field] = float(value)
            except (ValueError, TypeError):
                pass  # validation will catch it
        elif field_type == "integer" and isinstance(value, str):
            try:
                coerced[field] = int(value)
            except (ValueError, TypeError):
                pass

        # Recurse into nested objects
        if field_type == "object" and isinstance(coerced[field], dict):
            coerced[field] = coerce_object(coerced[field], field_schema)

        # Recurse into arrays of objects
        if field_type == "array" and isinstance(coerced[field], list):
            item_schema = field_schema.get("items", {})
            if item_schema.get("type") == "object":
                coerced[field] = [
                    coerce_object(item, item_schema) if isinstance(item, dict) else item
                    for item in coerced[field]
                ]

    return coerced


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

def validate_object(obj: dict, schema: dict) -> tuple[bool, list[str]]:
    """Validate a parsed object against a simplified JSON-schema.

    Returns (is_valid, errors).
    """
    errors: list[str] = []

    if not isinstance(obj, dict):
        return False, ["root is not an object"]

    if schema.get("type") != "object":
        return True, []  # no validation if schema doesn't declare object type

    properties = schema.get("properties", {})
    required = schema.get("required", [])

    # Check required fields
    for field in required:
        if field not in obj or obj[field] is None:
            errors.append(f"missing required field: {field}")

    # Check property types
    for field, value in obj.items():
        if field not in properties:
            # Allow extra fields (don't be overly strict)
            continue
        field_schema = properties[field]
        field_type = field_schema.get("type", "string")
        optional = field_schema.get("optional", False)

        if value is None:
            if not optional and field in required:
                errors.append(f"required field is null: {field}")
            continue

        type_ok = _check_type(value, field_type)
        if not type_ok:
            errors.append(f"field '{field}' expected {field_type}, got {type(value).__name__}")

        # Check enum
        if "enum" in field_schema and value is not None:
            if value not in field_schema["enum"]:
                errors.append(f"field '{field}' value '{value}' not in enum {field_schema['enum']}")

        # Recurse into nested objects
        if field_type == "object" and isinstance(value, dict):
            sub_valid, sub_errors = validate_object(value, field_schema)
            if not sub_valid:
                errors.extend([f"{field}.{e}" for e in sub_errors])

    return len(errors) == 0, errors


def _check_type(value: Any, expected_type: str) -> bool:
    """Check if a value matches the expected type."""
    if expected_type == "string":
        return isinstance(value, str)
    elif expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    elif expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    elif expected_type == "boolean":
        return isinstance(value, bool)
    elif expected_type == "array":
        return isinstance(value, list)
    elif expected_type == "object":
        return isinstance(value, dict)
    elif expected_type == "null":
        return value is None
    return True  # unknown type, allow


# ---------------------------------------------------------------------------
# Date stamping
# ---------------------------------------------------------------------------

def trading_date_et(now: datetime = None) -> str:
    """Get the current trading date in America/New_York timezone.

    Returns a YYYY-MM-DD string. Uses fixed UTC-5 offset (sufficient for
    date stamping; the exact DST shift does not change the date except
    at midnight boundaries which are already edge cases).
    """
    if now is None:
        now = datetime.now(timezone.utc)
    et_time = now.astimezone(_ET_TZ)
    return et_time.strftime("%Y-%m-%d")


def stamp_system_prompt(prompt: str, date: str = None) -> str:
    """Inject the current trading date into a system prompt.

    Prepends a date stamp line so the model cannot conflate 'today'
    with its training cutoff.
    """
    if date is None:
        date = trading_date_et()
    stamp = f"[CURRENT DATE: {date} (America/New_York trading date)]"
    # If prompt already has a date stamp, replace it
    if "[CURRENT DATE:" in prompt:
        prompt = re.sub(r"\[CURRENT DATE:[^\]]*\]", stamp, prompt)
        return prompt
    return f"{stamp}\n{prompt}"


# ---------------------------------------------------------------------------
# Schema-in-prompt injection
# ---------------------------------------------------------------------------

def inject_schema_in_prompt(prompt: str, schema: dict) -> str:
    """Inject a schema description into the prompt for rung 2.

    Adds a clear instruction about the expected JSON structure.
    """
    schema_json = json.dumps(schema, indent=2, ensure_ascii=False)
    schema_block = (
        "\n\n=== REQUIRED JSON SCHEMA ===\n"
        "Respond with ONLY a valid JSON object matching this schema. "
        "No markdown, no explanation, no code fences — just the JSON.\n"
        f"{schema_json}\n"
        "=== END SCHEMA ===\n"
    )
    return prompt + schema_block


# ---------------------------------------------------------------------------
# The 2-rung structured output ladder
# ---------------------------------------------------------------------------

def parse_and_validate(text: str, schema: dict, coerce: bool = False) -> Optional[dict]:
    """Defensive parse + validate (optionally coerce nullish values).

    Returns the validated object or None.
    """
    json_str = defensive_parse(text)
    if json_str is None:
        return None
    try:
        obj = json.loads(json_str)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    if coerce:
        obj = coerce_object(obj, schema)
    valid, errors = validate_object(obj, schema)
    if valid:
        return obj
    log.debug(f"Schema validation failed: {errors}")
    return None


def run_structured(
    prompt: str,
    schema: dict,
    system_prompt: str = None,
    agent: str = "default",
    timeout: int = 60,
    _llm_caller=None,
) -> Optional[dict]:
    """Run the 2-rung structured-output ladder.

    Rung 1: json_schema response_format (strict provider-native mode)
    Rung 2: json_object + schema-in-prompt + local validation + nullish coercion

    Args:
        prompt: The user prompt to send to the LLM.
        schema: JSON-schema-like dict describing the expected output.
        system_prompt: Base system prompt (will be date-stamped).
        agent: Identifier for cost/log tracking.
        timeout: Per-provider timeout in seconds.
        _llm_caller: Optional callable(prompt, agent, timeout, response_format, system_prompt)
                     that returns raw LLM text or None. Used for testing (mock injection).
                     If None, uses the default router.

    Returns:
        Validated dict (schema-valid object) or None (fail safe).
    """
    sys_prompt = stamp_system_prompt(system_prompt or DEFAULT_SYSTEM_PROMPT)

    caller = _llm_caller or _default_caller

    # ── Rung 1: json_schema ──
    rf1 = {"type": "json_schema", "json_schema": {"name": "output", "schema": schema, "strict": True}}
    log.info(f"[ladder] rung-1 (json_schema) for agent={agent}")
    text = caller(prompt=prompt, agent=agent, timeout=timeout,
                  response_format=rf1, system_prompt=sys_prompt)
    if text:
        result = parse_and_validate(text, schema, coerce=False)
        if result is not None:
            log.info(f"[ladder] rung-1 SUCCESS for agent={agent}")
            return result
        log.warning(f"[ladder] rung-1 produced unparseable/invalid output, falling to rung-2")
    else:
        log.warning(f"[ladder] rung-1 returned no text, falling to rung-2")

    # ── Rung 2: json_object + schema-in-prompt + local validation + coercion ──
    prompt2 = inject_schema_in_prompt(prompt, schema)
    rf2 = {"type": "json_object"}
    log.info(f"[ladder] rung-2 (json_object + schema-in-prompt) for agent={agent}")
    text = caller(prompt=prompt2, agent=agent, timeout=timeout,
                  response_format=rf2, system_prompt=sys_prompt)
    if text:
        result = parse_and_validate(text, schema, coerce=True)
        if result is not None:
            log.info(f"[ladder] rung-2 SUCCESS for agent={agent}")
            return result
        log.error(f"[ladder] rung-2 also failed to produce valid output for agent={agent}")
    else:
        log.error(f"[ladder] rung-2 returned no text for agent={agent}")

    return None


def _default_caller(prompt: str, agent: str, timeout: int,
                    response_format: dict = None, system_prompt: str = None) -> Optional[str]:
    """Default LLM caller using the existing router with response_format support.

    Falls back to plain call_llm() if the router doesn't support response_format.
    """
    try:
        from signals.agents.llm_router import call_llm
        # Try the extended interface first
        try:
            return call_llm(prompt, agent=agent, timeout=timeout,
                            response_format=response_format, system_prompt=system_prompt)
        except TypeError:
            # Router doesn't support the extended params — use plain call
            return call_llm(prompt, agent=agent, timeout=timeout)
    except ImportError:
        log.error("llm_router not available")
        return None


# ---------------------------------------------------------------------------
# Schemas for known LLM surfaces
# ---------------------------------------------------------------------------

# FM persona debate schema (used by signals/agents/debate.py)
DEBATE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "agents": {
            "type": "object",
            "properties": {
                "Buffett": {
                    "type": "object",
                    "properties": {
                        "vote": {"type": "string", "enum": ["BUY", "HOLD", "SELL"]},
                        "confidence": {"type": "number", "optional": True},
                        "reasoning": {"type": "string", "optional": True},
                    },
                },
                "Graham": {
                    "type": "object",
                    "properties": {
                        "vote": {"type": "string", "enum": ["BUY", "HOLD", "SELL"]},
                        "confidence": {"type": "number", "optional": True},
                        "reasoning": {"type": "string", "optional": True},
                    },
                },
                "Bridgewater": {
                    "type": "object",
                    "properties": {
                        "vote": {"type": "string", "enum": ["BUY", "HOLD", "SELL"]},
                        "confidence": {"type": "number", "optional": True},
                        "reasoning": {"type": "string", "optional": True},
                    },
                },
                "Citadel": {
                    "type": "object",
                    "properties": {
                        "vote": {"type": "string", "enum": ["BUY", "HOLD", "SELL"]},
                        "confidence": {"type": "number", "optional": True},
                        "reasoning": {"type": "string", "optional": True},
                    },
                },
                "Renaissance": {
                    "type": "object",
                    "properties": {
                        "vote": {"type": "string", "enum": ["BUY", "HOLD", "SELL"]},
                        "confidence": {"type": "number", "optional": True},
                        "reasoning": {"type": "string", "optional": True},
                    },
                },
            },
        },
        "overall_risk_flags": {"type": "array", "optional": True},
    },
    "required": ["agents"],
}

# AI-team decision schema (used by scripts/ai-team/decision-rules.md §output)
DECISION_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "system": {"type": "string", "optional": True},
        "date": {"type": "string", "optional": True},
        "generated_at": {"type": "string", "optional": True},
        "model": {"type": "string", "optional": True},
        "memory_path": {"type": "string", "optional": True},
        "market_context": {"type": "string", "optional": True},
        "rules_checked": {"type": "array", "optional": True},
        "decisions": {"type": "array", "optional": True},
        "overall": {"type": "string", "optional": True},
        "summary": {"type": "string", "optional": True},
        "errors": {"type": "array", "optional": True},
    },
    "required": [],
}
