"""Live provider for OpenAI-compatible chat APIs (Google Gemini by default).

Opt-in only: used when TG_AGENT_PROVIDER=gemini (or openai_compat) and the key env var is set.
It speaks the same ModelProvider protocol as AnthropicProvider, so the Harness, budget,
permissions and audit are identical; only the model behind the loop changes. Reports
label the run with this provider's name and model, never as Claude.

Stdlib only (urllib): no new dependency. The API key is sent in a header and never logged.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

from app.agents.providers.base import ModelTurn, ProviderError, ToolCall

PRESETS: dict[str, dict[str, str]] = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
        "model_env": "TG_GEMINI_MODEL",
        "default_model": "gemini-3.8-flash",
        "reasoning_env": "TG_GEMINI_REASONING",  # low keeps each call short; empty string disables
        "default_reasoning": "low",
    },
    "openai_compat": {
        "base_url": "",  # TG_OPENAI_BASE_URL
        "key_env": "TG_OPENAI_API_KEY",
        "model_env": "TG_OPENAI_MODEL",
        "default_model": "",
    },
}

Transport = Callable[[str, dict, dict, float], dict]
RETRY_STATUSES = ("HTTP 429", "HTTP 503")  # rate limit / overloaded: transient on free tiers
RETRY_BACKOFF_S = (10.0, 30.0, 60.0)


def selected_preset() -> str | None:
    name = (os.environ.get("TG_AGENT_PROVIDER") or "").strip().lower()
    return name if name in PRESETS else None


def available() -> bool:
    name = selected_preset()
    if not name:
        return False
    p = PRESETS[name]
    base = p["base_url"] or (os.environ.get("TG_OPENAI_BASE_URL") or "").strip()
    model = (os.environ.get(p["model_env"]) or p["default_model"]).strip()
    return bool((os.environ.get(p["key_env"]) or "").strip() and base and model)


def _http_post(url: str, headers: dict, body: dict, timeout_s: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            err = json.loads(e.read().decode()).get("error", {}) or {}
            detail = f"{err.get('status', '')} {str(err.get('message', ''))[:160]}"
        except Exception:  # noqa: BLE001 - error body is optional detail only
            detail = ""
        raise ProviderError(f"HTTP {e.code} {detail}".strip()) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ProviderError(type(e).__name__) from None


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    """Anthropic-style blocks (text / tool_use / tool_result) -> OpenAI chat messages."""
    out: list[dict] = [{"role": "system", "content": system}]
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        blocks = [b if isinstance(b, dict) else {"type": getattr(b, "type", "")} for b in content]
        if m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            calls = []
            for b in blocks:
                if b.get("type") != "tool_use":
                    continue
                call = {"id": b["id"], "type": "function",
                        "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}}
                if b.get("extra_content"):  # Gemini 3 thought signature: must be replayed unchanged
                    call["extra_content"] = b["extra_content"]
                calls.append(call)
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            texts = []
            for b in blocks:
                if b.get("type") == "tool_result":
                    c = b.get("content")
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                "content": c if isinstance(c, str) else json.dumps(c, default=str)})
                elif b.get("type") == "text":
                    texts.append(b.get("text", ""))
            if texts:
                out.append({"role": "user", "content": "\n".join(texts)})
    return out


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t.get("input_schema") or {"type": "object"}}}
            for t in tools]


class OpenAICompatProvider:
    def __init__(self, preset: str | None = None, model: str | None = None, max_tokens: int = 4000,
                 timeout_s: float = 120, transport: Transport | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.preset = preset or selected_preset() or "gemini"
        p = PRESETS[self.preset]
        self.name = self.preset
        self.base_url = (p["base_url"] or os.environ.get("TG_OPENAI_BASE_URL", "")).strip().rstrip("/")
        self.model = (model or os.environ.get(p["model_env"]) or p["default_model"]).strip()
        self._key = (os.environ.get(p["key_env"]) or "").strip()
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        env_r = p.get("reasoning_env")
        self.reasoning = (os.environ.get(env_r, p.get("default_reasoning", "")) if env_r else "").strip()
        self._transport = transport or _http_post
        self._sleep, self._clock = sleep, clock
        self.retries = 0
        if transport is None and not self._key:
            raise ProviderError(f"{p['key_env']} is not set")
        if not self.base_url or not self.model:
            raise ProviderError("base URL or model not configured")

    def _post_with_retry(self, url: str, headers: dict, body: dict, t: float) -> dict:
        """Retry 429/503 with backoff, never past this call's deadline (the Harness wall-time budget)."""
        deadline = self._clock() + t
        for wait in (*RETRY_BACKOFF_S, None):
            try:
                return self._transport(url, headers, body, max(0.1, deadline - self._clock()))
            except ProviderError as e:
                transient = str(e).startswith(RETRY_STATUSES)
                if not transient or wait is None or self._clock() + wait + 1.0 >= deadline:
                    raise
                self.retries += 1
                self._sleep(wait)
        raise ProviderError("retry_exhausted")  # unreachable

    def complete(self, system: str, messages: list[dict], tools: list[dict], *,
                 max_tokens: int | None = None, timeout_s: float | None = None) -> ModelTurn:
        eff = self.max_tokens if max_tokens is None else max_tokens
        if eff <= 0:
            raise ProviderError("non_positive_max_tokens")
        body: dict[str, Any] = {"model": self.model, "max_tokens": eff,
                                "messages": to_openai_messages(system, messages)}
        if tools:
            body["tools"] = to_openai_tools(tools)
        if self.reasoning:
            body["reasoning_effort"] = self.reasoning
        if not self._key.isascii():
            raise ProviderError("api key contains non-ASCII characters")
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"}
        t = self.timeout_s if timeout_s is None else min(self.timeout_s, max(0.1, float(timeout_s)))
        r = self._post_with_retry(f"{self.base_url}/chat/completions", headers, body, t)
        try:
            choice = r["choices"][0]
            msg = choice.get("message") or {}
        except (KeyError, IndexError, TypeError):
            raise ProviderError("malformed_response") from None
        usage = r.get("usage") or {}
        turn = ModelTurn(tokens_in=int(usage.get("prompt_tokens") or 0),
                         tokens_out=int(usage.get("completion_tokens") or 0),
                         stop={"tool_calls": "tool_use", "length": "max_tokens"}.get(choice.get("finish_reason"),
                                                                                     "end_turn"))
        turn.text = msg.get("content") or ""
        blocks: list[dict] = [{"type": "text", "text": turn.text}] if turn.text else []
        for c in msg.get("tool_calls") or []:
            fn = c.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"_unparsed_arguments": True}  # the tool schema check refuses it; never guessed
            if not isinstance(args, dict):
                args = {}
            call = ToolCall(id=c.get("id") or f"call_{uuid.uuid4().hex[:12]}", name=fn.get("name", ""), input=args)
            turn.tool_calls.append(call)
            block = {"type": "tool_use", "id": call.id, "name": call.name, "input": call.input}
            if c.get("extra_content"):
                block["extra_content"] = c["extra_content"]
            blocks.append(block)
        turn.raw_blocks = blocks  # replayed next turn with any provider signature kept
        return turn
