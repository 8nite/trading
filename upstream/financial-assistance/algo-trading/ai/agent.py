"""
Dual-Mode AI Agent (React + PlanExecute)

Adapted from go-stock's agent.go architecture:
- React mode: Simple iterative tool-calling for straightforward queries
- PlanExecute mode: Plan → Execute → Replan → Respond for complex analysis
- Automatic mode selection based on question complexity classification
- Tool group filtering for context efficiency
- Token-aware message compression

LLM Provider: Any OpenAI-compatible API (DeepSeek, Kimi, Ollama, etc.)
Configured via environment variables (same as debate agent).

Usage:
    from ai.agent import TradingAgent
    agent = TradingAgent()
    result = agent.run("Analyze AAPL and recommend entry price")

    # Streaming with tool calls visible:
    for msg in agent.stream("Screen for healthcare stocks with strong fundamentals"):
        print(msg)
"""

import json
import os
import sys
import re
import time
import logging
from datetime import datetime, timezone
from typing import Optional, Generator

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger
from ai.tools.stock_tools import (
    ALL_TOOLS, filter_tools_by_groups, classify_question,
    execute_tool,
)

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# LLM Configuration
# ---------------------------------------------------------------------------

LLM_API_KEY = os.getenv("DEBATE_LLM_API_KEY", os.getenv("KIMI_API_KEY", ""))
LLM_BASE_URL = os.getenv("DEBATE_LLM_BASE_URL", "https://api.moonshot.cn/v1")
LLM_MODEL = os.getenv("DEBATE_LLM_MODEL", "kimi-k2-turbo-preview")
LLM_TIMEOUT = int(os.getenv("DEBATE_LLM_TIMEOUT", "60"))
LLM_MAX_TOKENS = int(os.getenv("DEBATE_LLM_MAX_TOKENS", "2000"))
LLM_TEMPERATURE = float(os.getenv("DEBATE_LLM_TEMPERATURE", "0.3"))

# For longer/complex analysis, use a higher max token model
COMPLEX_LLM_MODEL = os.getenv("AI_AGENT_COMPLEX_MODEL", LLM_MODEL)
COMPLEX_LLM_MAX_TOKENS = int(os.getenv("AI_AGENT_COMPLEX_MAX_TOKENS", "4000"))

# System prompt
SYSTEM_PROMPT = """You are a professional stock trading AI assistant with access to real market data, technical analysis, and portfolio management tools.

**Your capabilities:**
- Technical analysis (EMA, RSI, MACD, volume, regime detection)
- Fundamental analysis (PE, ROE, revenue growth, margins)
- Multi-agent debate consensus (Buffett, Graham, Dalio, Griffin, Simons)
- Portfolio risk assessment (Sharpe, VaR, circuit breakers)
- Paper trade execution via Alpaca
- News scraping from Yahoo Finance
- Stock screening from candidate database

**Rules:**
1. Always use tools to get data — never fabricate prices, scores, or recommendations.
2. When asked to analyze a stock, call get_stock_technicals AND get_stock_fundamentals.
3. When making a trade recommendation, include: ticker, rating, entry price range, stop loss, take profit, and risk remarks.
4. Before executing a trade, check position_size and portfolio_risk.
5. Keep responses concise but data-backed. Use bullet points for structured output.
6. If a tool fails, report the error and suggest alternatives.
7. For news or market sentiment questions, use scrape_news and get_market_sentiment.
8. Run the debate for high-conviction BUY signals to get institutional perspective.

**Output format for trade recommendations:**
```
Ticker: AAPL
Rating: BUY
Entry Range: $195.00 - $200.00
Stop Loss: $188.00 (-4%)
Take Profit: $225.00 (+15%)
Position Size: 4.5% of equity
Risk Remarks: Earnings in 3 weeks; reduce if VIX > 25
```"""

# ---------------------------------------------------------------------------
# Complexity Classification (mirrors go-stock's classifyComplexity)
# ---------------------------------------------------------------------------

SIMPLE_PATTERNS = [
    "time", "date", "what", "list", "show", "status", "positions",
    "account", "how many", "current", "price of", "score for",
    "technicals for", "fundamentals for",
]

COMPLEX_PATTERNS = [
    "analyze", "analysis", "comprehensive", "deep dive", "detailed",
    "recommend", "recommendation", "should i buy", "should i sell",
    "investment", "portfolio", "strategy", "compare", "versus",
    "screen for", "find", "search for", "filter",
    "risk assessment", "evaluate", "which stocks",
    "debate", "committee", "multi-angle",
]


def classify_complexity(question: str) -> str:
    """Classify question as 'react' (simple) or 'planexecute' (complex)."""
    lower = question.lower()
    word_count = len(question.split())

    # Complex if matches complex patterns
    for p in COMPLEX_PATTERNS:
        if p in lower:
            return "planexecute"

    # Complex if very long
    if word_count > 30:
        return "planexecute"

    # Complex if needs 3+ tool groups
    groups = classify_question(question)
    if len(groups) >= 4:
        return "planexecute"

    # Simple if matches simple patterns
    for p in SIMPLE_PATTERNS:
        if p in lower and word_count < 20:
            return "react"

    return "react"


# ---------------------------------------------------------------------------
# Agent Core
# ---------------------------------------------------------------------------

class TradingAgent:
    """Dual-mode AI trading assistant with function calling."""

    def __init__(self, model: str = None, api_key: str = None, base_url: str = None):
        self.model = model or LLM_MODEL
        self.api_key = api_key or LLM_API_KEY
        self.base_url = base_url or LLM_BASE_URL
        self.conversation: list[dict] = []
        self._reset_conversation()

    def _reset_conversation(self):
        self.conversation = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]

    def _call_llm(self, messages: list[dict], tools: list[dict] = None,
                  max_tokens: int = None, temperature: float = None,
                  stream: bool = False) -> dict | Generator:
        """Call the LLM API with optional function calling."""
        url = f"{self.base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens or LLM_MAX_TOKENS,
            "temperature": temperature or LLM_TEMPERATURE,
            "stream": stream,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"

        if stream:
            return self._stream_llm(url, headers, body)

        try:
            resp = requests.post(url, headers=headers, json=body, timeout=LLM_TIMEOUT)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            log.error(f"LLM call failed: {e}")
            return {"error": str(e)}

    def _stream_llm(self, url: str, headers: dict, body: dict) -> Generator:
        """Stream LLM response chunks."""
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=LLM_TIMEOUT, stream=True)
            resp.raise_for_status()
            for line in resp.iter_lines():
                if line and line.startswith(b"data: "):
                    data = line[6:]
                    if data == b"[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                        yield chunk
                    except json.JSONDecodeError:
                        continue
        except requests.RequestException as e:
            log.error(f"Stream failed: {e}")
            yield {"error": str(e)}

    # ── React Mode ────────────────────────────────────────────

    def _run_react(self, question: str, stream: bool = False,
                   max_rounds: int = 8) -> str | Generator:
        """React (iterative tool-calling) mode for simple queries."""
        messages = self.conversation.copy()
        messages.append({"role": "user", "content": question})

        # Get relevant tools
        groups = classify_question(question)
        tools = filter_tools_by_groups(groups)
        log.info(f"React mode: question={question[:60]!r} groups={groups} tools={len(tools)}")

        round_count = 0
        final_response = ""

        while round_count < max_rounds:
            resp = self._call_llm(messages, tools=tools, stream=False)
            if "error" in resp:
                yield f"[ERROR] {resp['error']}"
                break

            choice = resp["choices"][0]
            msg = choice["message"]

            # If text response (no tool call), we're done
            if msg.get("content") and not msg.get("tool_calls"):
                final_response = msg["content"]
                if stream:
                    yield {"type": "text", "content": final_response}
                messages.append({"role": "assistant", "content": final_response})
                break

            # Handle tool calls
            if msg.get("tool_calls"):
                messages.append({
                    "role": "assistant",
                    "content": msg.get("content") or "",
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["function"]["name"],
                                "arguments": tc["function"]["arguments"],
                            }
                        }
                        for tc in msg["tool_calls"]
                    ]
                })

                for tc in msg["tool_calls"]:
                    tool_name = tc["function"]["name"]
                    try:
                        tool_args = json.loads(tc["function"]["arguments"])
                    except json.JSONDecodeError:
                        tool_args = {}

                    if stream:
                        yield {"type": "tool_call", "name": tool_name, "args": tool_args}

                    # Execute tool
                    result = execute_tool(tool_name, tool_args)
                    log.info(f"Tool {tool_name} → {len(result)} chars")

                    if stream:
                        try:
                            result_preview = json.loads(result)
                            yield {"type": "tool_result", "name": tool_name, "result": result_preview}
                        except Exception:
                            yield {"type": "tool_result", "name": tool_name, "result": result[:200]}

                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": result,
                    })

            round_count += 1

        if not final_response and round_count >= max_rounds:
            final_response = "Analysis reached the maximum number of steps. Here's what I found from the tools so far."
            if stream:
                yield {"type": "text", "content": final_response}

        # Update conversation history (keep last 10 messages)
        self.conversation = self.conversation[:2] + messages[-8:]

        if not stream:
            return final_response

    # ── PlanExecute Mode ──────────────────────────────────────

    def _run_planexecute(self, question: str, stream: bool = False,
                         max_plan_steps: int = 5, max_iterations: int = 3) -> str | Generator:
        """PlanExecute mode for complex multi-step analysis.

        Phase 1 - Plan: LLM creates a step-by-step execution plan
        Phase 2 - Execute: Execute each step, collecting results
        Phase 3 - Replan: If needed, adjust remaining steps
        Phase 4 - Respond: Synthesize final answer from all step results
        """
        groups = classify_question(question)
        tools = filter_tools_by_groups(groups)
        log.info(f"PlanExecute mode: question={question[:80]!r}")

        # ── Phase 1: Plan ──
        plan_prompt = f"""Create a step-by-step plan to answer this trading question. Output as JSON array of strings.

Question: {question}

Available tool groups: {groups}

Rules:
- Each step should be a specific tool call or analysis action
- Max {max_plan_steps} steps
- Order: data gathering → analysis → recommendation
- Final step should synthesize everything

Output format: ["step 1 description", "step 2 description", ...]"""

        plan_messages = [
            {"role": "system", "content": "You are a trading analysis planner. Output ONLY a JSON array of step strings."},
            {"role": "user", "content": plan_prompt},
        ]

        plan_resp = self._call_llm(plan_messages, max_tokens=500, temperature=0.1)
        if "error" in plan_resp:
            yield {"type": "text", "content": f"[ERROR] Plan creation failed: {plan_resp['error']}"}
            return ""

        plan_text = plan_resp["choices"][0]["message"]["content"]
        # Extract JSON array
        json_match = re.search(r'\[.*\]', plan_text, re.DOTALL)
        if not json_match:
            # Fall back to React mode
            if stream:
                yield {"type": "phase", "content": "⚠️ Plan parse failed, switching to direct analysis..."}
                yield from self._run_react(question, stream=True)
                return
            return self._run_react(question)

        try:
            plan_steps = json.loads(json_match.group())
        except json.JSONDecodeError:
            if stream:
                yield from self._run_react(question, stream=True)
                return
            return self._run_react(question)

        if stream:
            yield {"type": "phase", "content": f"📋 Plan: {' → '.join(plan_steps[:5])}"}

        # ── Phase 2 & 3: Execute + Replan ──
        step_results = []
        remaining = list(plan_steps)
        iteration = 0

        while remaining and iteration < max_iterations:
            iteration += 1
            current_step = remaining.pop(0)

            if stream:
                yield {"type": "phase", "content": f"⚡ Step ({iteration}): {current_step[:80]}"}

            # Execute one step via React-style tool calling
            step_question = f"For this step: '{current_step}', use the appropriate tools to gather information. Be concise."
            step_messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Original question: {question}\n\nCurrent step: {current_step}\n\nExecute this step using the available tools. Return only the data/findings, no commentary."},
            ]

            step_result = ""
            for _ in range(3):  # max tool calls per step
                resp = self._call_llm(step_messages, tools=tools, max_tokens=800)
                if "error" in resp:
                    break
                msg = resp["choices"][0]["message"]
                if msg.get("content") and not msg.get("tool_calls"):
                    step_result = msg["content"]
                    break
                if msg.get("tool_calls"):
                    step_messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": msg["tool_calls"]})
                    for tc in msg["tool_calls"]:
                        tool_args = json.loads(tc["function"]["arguments"])
                        result = execute_tool(tc["function"]["name"], tool_args)
                        step_messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
                        if stream:
                            yield {"type": "tool_call", "name": tc["function"]["name"]}
                else:
                    break

            step_results.append({
                "step": current_step,
                "result": step_result[:1000] if step_result else "No data returned",
            })

            # Simple replan: if step_result is empty, maybe re-add the step
            if not step_result and remaining:
                remaining.insert(0, f"Retry: {current_step}")

        # ── Phase 4: Synthesize ──
        if stream:
            yield {"type": "phase", "content": "🔍 Synthesizing results..."}

        synthesis_prompt = f"""Synthesize the following step-by-step analysis into a comprehensive answer.

Original Question: {question}

Step Results:
"""
        for sr in step_results:
            synthesis_prompt += f"- [{sr['step']}]: {sr['result'][:500]}\n"

        synthesis_prompt += "\nProvide a complete, well-structured answer. Use bullet points. Include specific numbers, scores, and recommendations where available."

        synth_messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": synthesis_prompt},
        ]

        synth_resp = self._call_llm(synth_messages, max_tokens=COMPLEX_LLM_MAX_TOKENS, stream=stream)

        if stream:
            if isinstance(synth_resp, Generator):
                for chunk in synth_resp:
                    if "error" in chunk:
                        yield {"type": "text", "content": f"[ERROR] {chunk['error']}"}
                    else:
                        delta = chunk.get("choices", [{}])[0].get("delta", {})
                        if delta.get("content"):
                            yield {"type": "text", "content": delta["content"]}
            else:
                yield {"type": "text", "content": synth_resp.get("choices", [{}])[0].get("message", {}).get("content", "No synthesis generated.")}
            return

        content = synth_resp.get("choices", [{}])[0].get("message", {}).get("content", "")
        return content

    # ── Public API ────────────────────────────────────────────

    def run(self, question: str, stream: bool = False, force_mode: str = None) -> str | Generator:
        """Run the agent on a question. Auto-selects mode unless forced.

        Args:
            question: The user's trading question.
            stream: If True, yields dict messages for real-time output.
            force_mode: 'react' or 'planexecute' to override auto-selection.

        Returns:
            String for non-streaming, Generator for streaming.
        """
        mode = force_mode or classify_complexity(question)
        log.info(f"Agent mode={mode} for: {question[:80]!r}")

        if mode == "planexecute":
            return self._run_planexecute(question, stream=stream)
        return self._run_react(question, stream=stream)

    def chat(self, question: str, force_mode: str = None) -> str:
        """Simple non-streaming chat interface. Returns text response."""
        result = self.run(question, force_mode=force_mode)
        if isinstance(result, Generator):
            parts = []
            for chunk in result:
                if isinstance(chunk, dict) and chunk.get("type") == "text":
                    parts.append(chunk["content"])
                elif isinstance(chunk, str):
                    parts.append(chunk)
            return "".join(parts)
        return result or "No response generated."

    def clear_history(self):
        """Reset conversation history."""
        self._reset_conversation()


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

_agent: Optional[TradingAgent] = None


def get_agent() -> TradingAgent:
    global _agent
    if _agent is None:
        _agent = TradingAgent()
    return _agent


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="AI Trading Agent")
    parser.add_argument("question", nargs="?", help="Question to ask the agent")
    parser.add_argument("--mode", choices=["react", "planexecute"], help="Force agent mode")
    parser.add_argument("--stream", action="store_true", help="Stream output")
    args = parser.parse_args()

    if not args.question:
        print("Entering interactive mode. Type 'quit' to exit, 'clear' to reset history.")
        agent = get_agent()
        while True:
            try:
                q = input("\n> ").strip()
                if q.lower() == "quit":
                    break
                if q.lower() == "clear":
                    agent.clear_history()
                    print("History cleared.")
                    continue
                if not q:
                    continue
                if args.stream:
                    for chunk in agent.run(q, stream=True):
                        if isinstance(chunk, dict):
                            if chunk.get("type") == "text":
                                print(chunk["content"], end="", flush=True)
                            elif chunk.get("type") == "phase":
                                print(f"\n{chunk['content']}")
                            elif chunk.get("type") == "tool_call":
                                print(f"\n  🔧 {chunk['name']}")
                        else:
                            print(chunk, end="", flush=True)
                    print()
                else:
                    print(agent.chat(q, force_mode=args.mode))
            except (KeyboardInterrupt, EOFError):
                break
        print("\nGoodbye.")
    else:
        agent = get_agent()
        if args.stream:
            for chunk in agent.run(args.question, stream=True, force_mode=args.mode):
                if isinstance(chunk, dict):
                    if chunk.get("type") == "text":
                        print(chunk["content"], end="", flush=True)
                    elif chunk.get("type") == "phase":
                        print(f"\n{chunk['content']}")
                    elif chunk.get("type") == "tool_call":
                        print(f"\n  🔧 {chunk['name']}")
                else:
                    print(chunk, end="", flush=True)
            print()
        else:
            print(agent.chat(args.question, force_mode=args.mode))
