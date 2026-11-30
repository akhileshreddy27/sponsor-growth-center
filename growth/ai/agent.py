"""Provider-neutral tool-calling loop for the AI analyst.

Providers
- gemini        : Google Gemini through its OpenAI-compatible endpoint (free tier
                  in Google AI Studio). Model auto-discovered if not set.
- anthropic     : Claude through the official Anthropic Python SDK.
- openai_compat : any OpenAI-compatible chat-completions endpoint.

Conversation memory is kept as plain user/assistant text turns (plus a short
note of which tools were used), so follow-up questions work across providers.
Within a turn the model can call up to MAX_TOOL_ROUNDS rounds of tools.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

import requests

from .. import config
from .prompts import SYSTEM_PROMPT
from .tools import TOOLS, ToolContext, json_schema, run_tool, to_json

MAX_TOOL_ROUNDS = 8
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
_model_cache: dict[str, list[str]] = {}


@dataclass
class AgentReply:
    text: str
    tool_trace: list[dict] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    error: str | None = None


class ProviderError(Exception):
    pass


# --------------------------------------------------------------- gemini
_exhausted: dict[tuple[str, str], float] = {}   # (key, model) -> unix time it may be retried


def _is_available(api_key: str, model: str) -> bool:
    return _exhausted.get((api_key, model), 0) <= time.time()


def _mark_exhausted(api_key: str, model: str, err: str) -> None:
    """Remember quota/timeout failures so later questions skip that model fast."""
    if "PerDay" in err or "per day" in err:
        _exhausted[(api_key, model)] = time.time() + 6 * 3600
    elif err.startswith("404"):
        _exhausted[(api_key, model)] = time.time() + 24 * 3600
    elif err.startswith("network"):
        _exhausted[(api_key, model)] = time.time() + 20 * 60
    elif err.startswith("429"):
        _exhausted[(api_key, model)] = time.time() + 60


def gemini_models(api_key: str, preferred: str = "") -> list[str]:
    """Candidate models, best first: configured model, then stable
    'gemini-X.Y-flash' models (newest first), then 'flash-lite' models.
    The free tier gives each model its own daily quota, so a longer list
    means more headroom. Cached per key; no test calls (they cost quota)."""
    if preferred:
        return [preferred]
    if api_key in _model_cache:
        return _model_cache[api_key]
    names: list[str] = []
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 300},
                         headers={"x-goog-api-key": api_key}, timeout=20)
        if r.ok:
            names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
                     if "generateContent" in m.get("supportedGenerationMethods", [])]
    except requests.RequestException:
        names = []
    flash, lite = [], []
    for n in names:
        m = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-flash", n)
        if m:
            flash.append((float(m.group(1)), n))
        m = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-flash-lite", n)
        if m:
            lite.append((float(m.group(1)), n))
    ordered = [n for _, n in sorted(flash, reverse=True)][:5]
    ordered += [a for a in ("gemini-flash-latest",) if a in names]
    ordered += [n for _, n in sorted(lite, reverse=True)][:3]
    ordered += [a for a in ("gemini-flash-lite-latest",) if a in names]
    if not ordered:
        ordered = ["gemini-flash-latest", "gemini-flash-lite-latest"]
    _model_cache[api_key] = ordered
    return ordered


def _remember_working(api_key: str, model: str) -> None:
    """Move a model that just worked to the front so later turns skip failures."""
    lst = _model_cache.get(api_key)
    if lst and model in lst and lst[0] != model:
        lst.remove(model)
        lst.insert(0, model)


def _openai_tools() -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": json_schema(t)}} for t in TOOLS]


_good: set[tuple[str, str]] = set()   # (key, model) pairs that have answered before


def _chat_openai(base_url: str, api_key: str, model: str, messages: list[dict]) -> dict:
    r = requests.post(f"{base_url.rstrip('/')}/chat/completions",
                      headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                      json={"model": model, "messages": messages, "tools": _openai_tools(), "tool_choice": "auto",
                            "temperature": 0.2},
                      timeout=60 if (api_key, model) in _good else 25)  # unknown/overloaded models fail fast
    if r.status_code >= 400:
        raise ProviderError(f"{r.status_code}: {r.text[:1500]}")
    return r.json()


def _run_openai_loop(base_url: str, api_key: str, models: list[str], history: list[dict], user_text: str,
                     context: str, ctx: ToolContext) -> tuple[str, str]:
    messages = [{"role": "system", "content": SYSTEM_PROMPT + "\n\n" + context}] + history + \
               [{"role": "user", "content": user_text}]
    last_err = None
    n_pending = len(ctx.pending)
    tried = 0
    for model in models:
        if not _is_available(api_key, model):
            continue
        tried += 1
        msgs = list(messages)
        del ctx.pending[n_pending:]  # a restarted attempt must not leave duplicate proposals
        try:
            for _ in range(MAX_TOOL_ROUNDS + 1):
                data = _retry(lambda: _chat_openai(base_url, api_key, model, msgs))
                msg = data["choices"][0]["message"]
                calls = msg.get("tool_calls") or []
                _good.add((api_key, model))
                if not calls:
                    _remember_working(api_key, model)
                    return (msg.get("content") or "").strip(), model
                msgs.append({k: v for k, v in msg.items() if v is not None})
                for c in calls:
                    try:
                        args = json.loads(c["function"].get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    result = run_tool(ctx, c["function"]["name"], args)
                    msgs.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": to_json(result)})
            return ("I stopped after several rounds of analysis without a final answer. "
                    "Please narrow the question (e.g. one campaign or one date)."), model
        except ProviderError as e:
            last_err = e
            _mark_exhausted(api_key, model, str(e))
            # try the next model on model-not-found / quota / overload / timeout errors
            if re.match(r"^(404|429|403|500|503|network)", str(e)):
                continue
            raise
    if not tried:
        raise ProviderError("quota: every model on this key is out of quota right now")
    raise ProviderError(f"All candidate models failed. Last error: {str(last_err)[:300]}")


def _retry(fn, tries: int = 2):
    for i in range(tries):
        try:
            return fn()
        except ProviderError as e:
            msg = str(e)
            if i < tries - 1 and msg.startswith("429"):
                # Daily quota -> fail over to the next model immediately (no point waiting).
                # Per-minute quota -> honour a short server retry hint, otherwise fail over.
                if "PerDay" in msg or "per day" in msg.lower():
                    raise
                m = re.search(r"retry in ([\d.]+)s(?![\dhm])", msg, re.I) or re.search(r'"retryDelay":\s*"(\d+)s"', msg)
                wait = float(m.group(1)) if m else None
                if wait is not None and wait <= 30:
                    time.sleep(wait + 1)
                    continue
                raise
            if i < tries - 1 and msg.startswith(("500", "503")):
                time.sleep(2 * (i + 1))
                continue
            raise
        except requests.Timeout as e:
            raise ProviderError(f"network: timeout ({e})") from e  # move on to next model, don't retry
        except requests.RequestException as e:
            if i < tries - 1:
                time.sleep(2)
                continue
            raise ProviderError(f"network: {e}") from e


# ------------------------------------------------------------ anthropic
def _run_anthropic(api_key: str, model: str, history: list[dict], user_text: str, context: str,
                   ctx: ToolContext) -> str:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    tools = [{"name": t["name"], "description": t["description"], "input_schema": json_schema(t)} for t in TOOLS]
    messages = [{"role": m["role"], "content": m["content"]} for m in history] + \
               [{"role": "user", "content": user_text}]
    system = SYSTEM_PROMPT + "\n\n" + context
    try:
        for _ in range(MAX_TOOL_ROUNDS + 1):
            resp = client.beta.messages.create(
                model=model, max_tokens=16000, system=system, tools=tools, messages=messages,
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
            if resp.stop_reason == "refusal":
                return "The model declined this request. Please rephrase the question."
            if resp.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": resp.content})
                continue
            uses = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason != "tool_use" or not uses:
                text = "".join(b.text for b in resp.content if b.type == "text").strip()
                if resp.stop_reason == "max_tokens":
                    text += "\n\n(Answer truncated - ask for a shorter summary.)"
                return text
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for b in uses:
                out = run_tool(ctx, b.name, dict(b.input or {}))
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": to_json(out),
                                **({"is_error": True} if "error" in out else {})})
            messages.append({"role": "user", "content": results})
        return "I stopped after several rounds of analysis. Please narrow the question."
    except anthropic.AuthenticationError as e:
        raise ProviderError("Invalid ANTHROPIC_API_KEY") from e
    except anthropic.RateLimitError as e:
        raise ProviderError("Anthropic rate limit hit - wait a minute and retry") from e
    except anthropic.APIStatusError as e:
        raise ProviderError(f"Anthropic API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise ProviderError("Network error reaching Anthropic") from e


# ----------------------------------------------------------------- entry
def _attempts(s: dict) -> list[tuple[str, callable]]:
    """Ordered provider attempts: every Gemini key, then other configured providers."""
    out = []
    keys = [k.strip() for k in (s.get("gemini_key") or "").split(",") if k.strip()]
    order = [s["provider"]] + [p for p in ("gemini", "openai_compat", "anthropic") if p != s["provider"]]
    for p in order:
        if p == "gemini":
            for k in keys:
                out.append(("gemini", lambda u, h, c, ctx, k=k: _run_openai_loop(
                    GEMINI_BASE, k, gemini_models(k, s.get("gemini_model", "")), h, u, c, ctx)))
        elif p == "openai_compat" and s.get("compat_key") and s.get("compat_base_url") and s.get("compat_model"):
            out.append(("openai_compat", lambda u, h, c, ctx: _run_openai_loop(
                s["compat_base_url"], s["compat_key"], [s["compat_model"]], h, u, c, ctx)))
        elif p == "anthropic" and s.get("anthropic_key"):
            out.append(("anthropic", lambda u, h, c, ctx: (
                _run_anthropic(s["anthropic_key"], s["anthropic_model"], h, u, c, ctx), s["anthropic_model"])))
    return out


def ask(user_text: str, history: list[dict], ctx: ToolContext, context: str,
        settings: dict | None = None) -> AgentReply:
    s = settings or config.ai_settings()
    attempts = _attempts(s)
    if not attempts:
        return AgentReply(text="", provider="none", error="No AI provider configured. Add GEMINI_API_KEY to .env "
                          "(free at https://aistudio.google.com/apikey) or to Streamlit secrets.")
    errors = []
    for provider, run in attempts:
        try:
            text, model = run(user_text, history, context, ctx)
        except ProviderError as e:
            errors.append(f"{provider}: {e}")
            continue
        if not text:
            text = "I could not produce an answer from the data. Try rephrasing or narrowing the question."
        return AgentReply(text=text, tool_trace=ctx.trace, provider=provider, model=model)
    hint = (" The free Gemini tier allows ~20 requests/day per model per project; add a second key "
            "(comma-separated in GEMINI_API_KEY) or another provider.") if any("quota" in e or "429" in e for e in errors) else ""
    return AgentReply(text="", tool_trace=ctx.trace, provider=s["provider"], error=" | ".join(e[:300] for e in errors) + hint)


def history_entry(user_text: str, reply: AgentReply) -> list[dict]:
    """Plain-text memory for follow-ups, including which tools grounded the answer."""
    tools_used = ", ".join(sorted({f"{t['tool']}({', '.join(f'{k}={v}' for k, v in t['args'].items() if k != 'sql')})"
                                   for t in reply.tool_trace}))
    note = f"\n\n[tools used: {tools_used}]" if tools_used else ""
    return [{"role": "user", "content": user_text}, {"role": "assistant", "content": reply.text + note}]
