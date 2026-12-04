"""The model adapter. Free tiers only, across up to three providers.

## Why three

OpenRouter's free tier is **50 requests a day** without purchased credits.
Selecting a model cost 9 of those and four scenario runs spent the rest, which
left the demo unable to think until 00:00 UTC. For a link a recruiter opens at
an unknown hour, that is the whole problem.

| Provider | Free limits | Card needed |
|---|---|---|
| **Groq** | 1,000 req/day but **8,000 tokens/MINUTE** -- the real ceiling | no |
| Gemini | 10/min, 250/day | no |
| OpenRouter | 20/min, **50/day** | no |

All three speak the OpenAI chat-completions shape, so this file reaches them
with a base URL and a key rather than three SDKs.

## Two rules that are enforced, not hoped

**Free models only.** Every provider has an allowlist and a model outside it is
refused, not warned about. A `402` is reported rather than paid.

**No fallback is selected without being validated.** A provider enters the
chain only when its `*_MODEL` is set, and that is set by
`phase0/probe_models.py` after watching the model emit a well-formed tool call
against this project's real schema. An unvalidated provider is skipped, because
a model that advertises tool support and returns prose is worse than no model:
it fails silently, mid-demo.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

import httpx

from .config import settings

log = logging.getLogger("llm")


class LlmUnavailable(Exception):
    """No key, a refused model, or the provider failed. Reported, never faked."""


class RateLimited(LlmUnavailable):
    """This model is throttled. A different free model may still answer."""


@dataclass
class ToolCall:
    name: str
    arguments: dict
    # The provider's own id and any provider-specific envelope, kept so the
    # assistant turn can be echoed back EXACTLY as it was received.
    #
    # Gemini rejects a history whose tool calls have lost their
    # `extra_content.google.thought_signature`: "Function call is missing a
    # thought_signature in functionCall parts. This is required for tools to
    # work correctly." Dropping it meant Gemini served the first request of a
    # conversation and 400'd on every one after it -- the same shape of bug as
    # Groq's `tool_calls: null`, and invisible for the same reason: the
    # fallback chain absorbed it.
    call_id: str = ""
    extra: dict = field(default_factory=dict)


@dataclass
class Completion:
    # Defaults to empty: a response that is only tool calls carries no prose,
    # and that is the common case rather than an edge one.
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = ""
    provider: str = ""
    fell_back_from: str | None = None
    # Token usage, as the provider reported it. Carried so consumption can be
    # MEASURED rather than estimated -- the first estimate of this project's
    # cost was out by 5x because it was reasoned about instead of read.
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class RateLimiter:
    """Per-session and global request ceilings for a public demo."""

    def __init__(self) -> None:
        self._global: list[float] = []

    def check(self, session_used: int) -> None:
        cfg = settings()
        if session_used >= cfg.llm_requests_per_session:
            raise LlmUnavailable(
                "This session has used its request allowance. Reload the page to start a new one."
            )
        now = time.monotonic()
        self._global = [t for t in self._global if now - t < 3600]
        if len(self._global) >= cfg.llm_requests_global_per_hour:
            raise LlmUnavailable(
                "The demo has hit its hourly model-request limit. Please try again shortly."
            )
        self._global.append(now)


limiter = RateLimiter()


# ---------------------------------------------------------------------------
# The free-tier quota, for the one provider that reports it
# ---------------------------------------------------------------------------

_quota_cache: tuple[float, dict] | None = None


async def free_tier_quota() -> dict:
    """What is left of OpenRouter's free-model daily allowance.

    Worth surfacing rather than discovering: 50 requests a day for an account
    that has purchased no credits, resetting at 00:00 UTC, and a demo that has
    run out looks broken rather than throttled.

    `GET /key` is metadata and does not spend the allowance. Cached for a
    minute anyway, because the health check calls it.

    Groq and Gemini expose no equivalent endpoint, so when the chain is led by
    one of them this figure is informational rather than the binding limit.
    """
    global _quota_cache
    cfg = settings()
    if not cfg.openrouter_api_key:
        return {"configured": False}
    now = time.monotonic()
    if _quota_cache is not None and now - _quota_cache[0] < 60:
        return _quota_cache[1]
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"{cfg.openrouter_base_url}/key",
                headers={"Authorization": f"Bearer {cfg.openrouter_api_key}"},
            )
        data = (response.json() or {}).get("data") or {}
        free = data.get("free_model_daily_requests") or {}
        quota = {
            "configured": True,
            "provider": "openrouter",
            "free_tier": bool(data.get("is_free_tier")),
            "used": free.get("used"),
            "limit": free.get("limit"),
            "remaining": free.get("remaining"),
            # Spend, so "no paid services" is observable rather than asserted.
            "spend_usd": data.get("usage"),
        }
    except Exception as exc:  # noqa: BLE001 - never fail a health check on this
        log.warning("could not read the key quota: %s", exc)
        quota = {"configured": True, "error": "quota unavailable"}
    _quota_cache = (now, quota)
    return quota


# ---------------------------------------------------------------------------
# One request to one provider
# ---------------------------------------------------------------------------


def _check_allowed(name: str, model: str, allowlist: list[str]) -> None:
    if model not in allowlist:
        raise LlmUnavailable(
            f"{model!r} is not on {name}'s free-model allowlist, so I will not call it."
        )


async def _call(
    provider: str,
    model: str,
    messages: list[dict],
    tools: list[dict] | None,
    timeout: float,
) -> Completion:
    cfg = settings()
    spec = cfg.provider(provider)
    payload: dict = {"model": model, "messages": messages, "temperature": 0.2}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {spec['key']}",
        "Content-Type": "application/json",
    }
    if provider == "openrouter":
        # OpenRouter asks for these, and they make the free-tier attribution
        # correct.
        headers["HTTP-Referer"] = "https://github.com/snmshahzaib/crm-voice-agent"
        headers["X-Title"] = "CRM Voice Agent"

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{spec['base_url']}/chat/completions", headers=headers, json=payload
        )

    if response.status_code == 402:
        raise LlmUnavailable(
            f"{provider}/{model} asked for payment. Refusing: this demo uses free tiers only."
        )
    if response.status_code == 429:
        raise RateLimited(f"{provider}/{model} is rate-limited right now.")
    if response.status_code >= 400:
        # 160 characters truncated a Gemini 400 to "[{" and nothing else,
        # which cost a diagnosis. Providers put the actionable part at the end
        # of a pretty-printed JSON error, so collapse the whitespace and keep
        # enough of it to read.
        detail = " ".join(response.text.split())[:400]
        raise LlmUnavailable(
            f"{provider} returned {response.status_code} for {model}: {detail}"
        )

    body = response.json()
    choice = (body.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    calls: list[ToolCall] = []
    for raw in message.get("tool_calls") or []:
        fn = raw.get("function") or {}
        args_text = fn.get("arguments") or "{}"
        try:
            args = json.loads(args_text) if isinstance(args_text, str) else dict(args_text)
        except json.JSONDecodeError:
            # A malformed argument blob is a model failure, not a reason to
            # guess at what it meant.
            log.warning("%s/%s returned unparseable arguments: %r", provider, model, args_text[:200])
            continue
        extra = {k: v for k, v in raw.items() if k not in ("id", "type", "function")}
        calls.append(
            ToolCall(
                name=fn.get("name") or "",
                arguments=args,
                call_id=raw.get("id") or "",
                extra=extra,
            )
        )
    usage = body.get("usage") or {}
    prompt_t = int(usage.get("prompt_tokens") or 0)
    completion_t = int(usage.get("completion_tokens") or 0)
    total_t = int(usage.get("total_tokens") or (prompt_t + completion_t))
    log.info(
        "llm_usage provider=%s model=%s prompt=%d completion=%d total=%d tools=%d",
        provider, model, prompt_t, completion_t, total_t, len(calls),
    )
    return Completion(
        text=(message.get("content") or "").strip(),
        tool_calls=calls,
        model=model,
        provider=provider,
        prompt_tokens=prompt_t,
        completion_tokens=completion_t,
        total_tokens=total_t,
    )


# ---------------------------------------------------------------------------
# The chain
# ---------------------------------------------------------------------------


def _attempt_order() -> list[tuple[str, str]]:
    """(provider, model) pairs to try, in order. Validated entries only."""
    cfg = settings()
    out: list[tuple[str, str]] = []
    for name in cfg.providers:
        spec = cfg.provider(name)
        _check_allowed(name, spec["model"], spec["allowlist"])
        out.append((name, spec["model"]))
        for spare in spec.get("fallbacks") or []:
            if spare in spec["allowlist"] and spare != spec["model"]:
                out.append((name, spare))
    return out


async def generate(
    messages: list[dict],
    *,
    tools: list[dict] | None = None,
    session_used: int = 0,
    cancel: asyncio.Event | None = None,
    timeout: float = 45.0,
    model: str | None = None,
    provider: str | None = None,
) -> Completion:
    """Ask the first provider that will answer.

    `model`/`provider` pin a single target and disable the chain — that is for
    `probe_models.py`, which is testing one specific model and must not have a
    fallback quietly answer on its behalf.
    """
    cfg = settings()
    limiter.check(session_used)

    if model is not None:
        chain = [(provider or cfg.providers[0] if cfg.providers else "openrouter", model)]
    else:
        chain = _attempt_order()

    if not chain:
        raise LlmUnavailable(
            "No model provider is configured. Set a key and run "
            "phase0/probe_models.py to pick a model that actually returns tool calls."
        )

    async def attempt(name: str, chosen: str) -> Completion:
        task = asyncio.create_task(_call(name, chosen, messages, tools, timeout))
        if cancel is None:
            return await task
        cancel_task = asyncio.create_task(cancel.wait())
        done, _ = await asyncio.wait({task, cancel_task}, return_when=asyncio.FIRST_COMPLETED)
        cancel_task.cancel()
        if task in done:
            return task.result()
        task.cancel()
        raise asyncio.CancelledError("interrupted by the user")

    first = chain[0]
    last_error: Exception | None = None
    for index, (name, chosen) in enumerate(chain):
        try:
            completion = await attempt(name, chosen)
            if index > 0:
                completion.fell_back_from = f"{first[0]}/{first[1]}"
            return completion
        except RateLimited as exc:
            last_error = exc
            log.warning("%s/%s rate-limited; %s", name, chosen, "trying the next" if index + 1 < len(chain) else "nothing left")
            continue
        except LlmUnavailable as exc:
            # A refused or broken provider should not stop a working one from
            # being tried, but it is worth distinguishing in the log.
            last_error = exc
            log.warning("%s/%s unavailable: %s", name, chosen, exc)
            continue

    # Say WHICH kind of limit, because "try again in a moment" is wrong advice
    # if a daily allowance is gone until midnight.
    quota = await free_tier_quota()
    if quota.get("remaining") == 0 and len(cfg.providers) == 1 and cfg.providers[0] == "openrouter":
        raise LlmUnavailable(
            f"The free-model allowance for today is used up "
            f"({quota.get('used')} of {quota.get('limit')} requests). It resets at "
            "00:00 UTC. The CRM browser is still live."
        ) from last_error
    raise LlmUnavailable(
        "Every free model I am allowed to use is unavailable right now. "
        "Give it a moment and try again."
    ) from last_error
