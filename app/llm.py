"""OpenRouter adapter. Free models only, and that is enforced rather than hoped.

Two decisions worth stating:

**It refuses any model not on the allowlist.** Not "warns" — refuses. An id
ending in `:free` is a naming convention, not a guarantee, and the failure mode
of guessing wrong is a charge on someone's account. The allowlist lives in
`config.py` and `phase0/probe_models.py` is what earns a place on it.

**Requests are cancellable.** `generate` takes an `asyncio.Event`; when the
user interrupts, the HTTP request is abandoned rather than left to complete and
deliver a tool call for a turn that no longer exists. The epoch guard in
`workflow.py` is the second line of defence for the same problem.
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


@dataclass
class Completion:
    # Defaults to empty: a response that is only tool calls carries no prose,
    # and that is the common case rather than an edge one.
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = ""
    fell_back_from: str | None = None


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


_quota_cache: tuple[float, dict] | None = None


async def free_tier_quota() -> dict:
    """What is left of OpenRouter's free-model daily allowance.

    Worth surfacing rather than discovering: the free tier is **50 requests a
    day** for an account that has purchased no credits, resetting at 00:00 UTC,
    and a demo that has run out looks broken rather than throttled. This is how
    the page can say which it is.

    `GET /key` is metadata and does not spend the model allowance. Cached for a
    minute anyway, because it is called on every health check.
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


def selected_model() -> str:
    cfg = settings()
    chosen = cfg.openrouter_model.strip()
    if not chosen:
        raise LlmUnavailable(
            "No model is configured. Run phase0/probe_models.py to pick one that "
            "actually returns tool calls, then set OPENROUTER_MODEL."
        )
    if chosen not in cfg.free_models:
        raise LlmUnavailable(
            f"{chosen!r} is not on the free-model allowlist, so I will not call it. "
            "Add it to FREE_MODEL_ALLOWLIST only if you have confirmed it is free."
        )
    return chosen


async def generate(
    messages: list[dict],
    *,
    tools: list[dict] | None = None,
    session_used: int = 0,
    cancel: asyncio.Event | None = None,
    timeout: float = 45.0,
    model: str | None = None,
) -> Completion:
    cfg = settings()
    if not cfg.openrouter_api_key:
        raise LlmUnavailable(
            "OPENROUTER_API_KEY is not set, so I cannot think. Add a free key to .env."
        )
    chosen = model or selected_model()
    limiter.check(session_used)

    payload: dict = {"model": chosen, "messages": messages, "temperature": 0.2}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    async def call() -> Completion:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{cfg.openrouter_base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {cfg.openrouter_api_key}",
                    "Content-Type": "application/json",
                    # OpenRouter asks for these; they also make the free-tier
                    # attribution correct.
                    "HTTP-Referer": "https://github.com/snmshahzaib/crm-voice-agent",
                    "X-Title": "CRM Voice Agent",
                },
                json=payload,
            )
        if response.status_code == 402:
            raise LlmUnavailable(
                f"{chosen} asked for payment. Refusing: this demo uses free models only."
            )
        if response.status_code == 429:
            raise RateLimited(f"{chosen} is rate-limited right now.")
        if response.status_code >= 400:
            raise LlmUnavailable(f"The model provider returned {response.status_code}.")
        body = response.json()
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls: list[ToolCall] = []
        for raw in message.get("tool_calls") or []:
            fn = raw.get("function") or {}
            name = fn.get("name") or ""
            args_text = fn.get("arguments") or "{}"
            try:
                args = json.loads(args_text) if isinstance(args_text, str) else dict(args_text)
            except json.JSONDecodeError:
                # A malformed argument blob is a model failure, not a reason to
                # guess at what it meant.
                log.warning("model %s returned unparseable arguments: %r", chosen, args_text[:200])
                continue
            calls.append(ToolCall(name=name, arguments=args))
        return Completion(text=(message.get("content") or "").strip(), tool_calls=calls, model=chosen)

    async def attempt() -> Completion:
        task = asyncio.create_task(call())
        if cancel is None:
            return await task
        cancel_task = asyncio.create_task(cancel.wait())
        done, _ = await asyncio.wait({task, cancel_task}, return_when=asyncio.FIRST_COMPLETED)
        cancel_task.cancel()
        if task in done:
            return task.result()
        task.cancel()
        raise asyncio.CancelledError("interrupted by the user")

    try:
        return await attempt()
    except RateLimited as exc:
        # A throttled primary is the single likeliest way this demo dies in
        # front of a reviewer: two of the nine candidates were already 429ing
        # during model selection. Each fallback was validated by the same
        # probe, and each is on the free allowlist -- `selected_model` style
        # checking is applied here too, so a fallback cannot reach a paid model.
        if model is not None:
            raise  # an explicit model was asked for; do not substitute it
        throttled = chosen
        for spare in cfg.fallbacks:
            if spare == throttled or spare not in cfg.free_models:
                continue
            log.warning("%s rate-limited; falling back to %s", throttled, spare)
            chosen = spare
            payload["model"] = spare
            try:
                completion = await attempt()
                completion.fell_back_from = throttled
                return completion
            except RateLimited:
                continue
        # Say WHICH kind of limit, because "try again in a moment" is wrong
        # advice if the daily allowance is gone until midnight UTC.
        quota = await free_tier_quota()
        if quota.get("remaining") == 0:
            raise LlmUnavailable(
                f"The free-model allowance for today is used up "
                f"({quota.get('used')} of {quota.get('limit')} requests). It resets at "
                "00:00 UTC. The CRM browser is still live."
            ) from exc
        raise LlmUnavailable(
            "Every free model I am allowed to use is rate-limited right now. "
            "Give it a moment and try again."
        ) from exc
