"""Settings. Everything tunable, nothing secret in code."""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ---- LLM -------------------------------------------------------------
    openrouter_api_key: str = ""
    # Chosen by phase0/probe_models.py against ACTUAL tool-calling behaviour,
    # never from the catalogue's `supported_parameters`.
    openrouter_model: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Tried in order when the primary is rate-limited. Free-tier models are
    # rate-limited often enough that a demo resting on one is a demo that dies
    # in front of the reviewer -- two of nine candidates were already 429ing
    # during the selection probe. Every entry must be on the allowlist below,
    # so a fallback cannot quietly reach a paid model.
    openrouter_fallback_models: str = ""

    # Free models only. A paid model must never be reached by accident, so the
    # adapter refuses any id not on this list rather than trusting the id to
    # look free. See llm.py.
    free_model_allowlist: str = (
        "nvidia/nemotron-3.5-lightning:free,"
        "google/gemma-4-31b-it:free,"
        "google/gemma-4-26b-a4b-it:free,"
        "baidu/ernie-5.5-flash-preview:free,"
        "nvidia/nemotron-3.5-super-vl:free,"
        "nvidia/nemotron-3-ultra-550b-a55b:free,"
        "liquid/lfm-3-1.7b:free,"
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
    )
    # `recursive/flint-v1.0:free` was REMOVED on 2026-12-03, the second entry
    # to die this way. OpenRouter answers 404: "no longer available on
    # OpenRouter: no provider serves this model anymore". It had been the only
    # configured fallback, so the chain's last hop was a corpse -- a wasted
    # round trip at the exact moment the primary was already failing.
    #
    # Checked by listing GET /models and diffing the allowlist against it,
    # rather than by waiting for the next 404 in the logs.
    # `particle-ai/particle-1:free` was REMOVED on 2026-12-01. It had been the
    # selected model; OpenRouter now answers 404 with "This model is
    # unavailable for free. The paid version is available now - use this slug
    # instead: particle-ai/particle-1". The adapter refused to follow that
    # advice and fell through to the next free model, which is exactly what the
    # allowlist exists for -- a free model can stop being free overnight.
    #
    # Deliberately NOT on the allowlist: openrouter/auto, auto-code, auto-beta,
    # pareto-code, openrouter/free and typesafe/jev-router. They advertise
    # zero prompt cost and tool support, and they are ROUTERS -- they pick a
    # model for you, and that model can be a paid one. "Free models only"
    # cannot be satisfied by something whose job is to choose on your behalf.

    # ---- Groq (free, no card) -------------------------------------------
    #
    # Investigated because OpenRouter's free tier is 50 requests a DAY without
    # purchased credits, and selecting a model plus four scenario runs spent
    # it. Groq's free tier needs no card and is far roomier on REQUESTS.
    #
    # But requests are not the binding limit, and the figure this comment used
    # to carry ("30 a minute, 14,400 a day") was not the one that bites. Read
    # from Groq's own x-ratelimit headers on this account on 2026-12-03:
    #
    #     x-ratelimit-limit-requests: 1000
    #     x-ratelimit-limit-tokens:   8000   <-- per MINUTE
    #
    # One agent turn costs ~1,000-1,500 total tokens, because every request
    # carries the system prompt plus all eight tool schemas. So roughly FIVE
    # TO EIGHT TURNS A MINUTE before Groq returns 429 and the chain falls
    # through to OpenRouter's 50-a-day tier. That is the real ceiling, and it
    # is why the fallback chain is load-bearing rather than decorative.
    #
    # Its API is OpenAI-compatible, so the existing adapter reaches it with
    # nothing but a base URL and a key.
    groq_api_key: str = ""
    groq_model: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"
    # Models that advertise tool use. NOT selected from this list -- a model
    # only becomes usable once phase0/probe_models.py has watched it emit a
    # valid call, exactly as with OpenRouter.
    # Read from GET /models on the actual account, not from memory of Groq's
    # catalogue. My first list was guessed and three of five ids 404'd --
    # llama-3.3-70b-versatile, llama-3.1-8b-instant and llama-4-scout are not
    # available here. Whisper, Orpheus and prompt-guard are excluded: speech
    # and classification models, not chat.
    groq_model_allowlist: str = (
        "qwen/qwen3.8-27b,"
        "openai/gpt-oss-120b,openai/gpt-oss-20b,openai/gpt-oss-safeguard-20b"
    )

    # ---- Google Gemini (free, no card) ----------------------------------
    #
    # Third rather than second: the free tier is 250 requests a day and 10 a
    # minute, which is far better than OpenRouter and far worse than Groq. Its
    # OpenAI-compatibility endpoint takes the same adapter; a bare GET 404s,
    # but POSTing to /chat/completions answers, which is what matters.
    gemini_api_key: str = ""
    gemini_model: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    # Read from GET /models on this key and then PROBED, on 2026-12-04. Every
    # id in the previous list -- gemini-2.5-flash, gemini-2.5-flash-lite,
    # gemini-2.0-flash -- was DEAD: 404 "This model ... is no longer
    # available". All three. That list had never been exercised, because no
    # Gemini key was configured, so nothing had ever caught it.
    #
    # Flash-lite class only, deliberately. Those are the documented free tier;
    # the pro and preview models are where paid usage would start, and "free
    # models only" is not something to leave to a model id looking harmless.
    # Excluded after probing: gemini-flash-latest and gemini-3.8-flash (503
    # "experiencing high demand" plus read timeouts, 0/3 either way), and
    # gemini-3.5-flash (2/3 valid at a 15.2 s mean -- far too slow to speak to).
    gemini_model_allowlist: str = (
        "gemini-3.1-flash-lite,gemini-3.5-flash-lite,gemini-flash-lite-latest"
    )

    # Tried in this order. A provider with no key, or no VALIDATED model, is
    # skipped rather than guessed at.
    provider_order: str = "groq,openrouter,gemini"

    # ---- The CRM ---------------------------------------------------------
    crm_base_url: str = "https://demo.us.espocrm.com"

    # ---- Public-demo safeguards -----------------------------------------
    max_sessions: int = 3
    session_ttl_seconds: int = 900
    llm_requests_per_session: int = 60
    llm_requests_global_per_hour: int = 400
    # One contact per session. The demo is shared and public; a reviewer who
    # runs the workflow twice gets told no rather than filling the CRM.
    max_contacts_per_session: int = 1

    # ---- Live view -------------------------------------------------------
    frame_interval_ms: int = 350
    frame_quality: int = 55
    viewport_width: int = 1280
    viewport_height: int = 800

    # ---- Browser ---------------------------------------------------------
    headless: bool = True
    step_timeout_ms: int = 30_000

    @property
    def crm_host(self) -> str:
        return urlparse(self.crm_base_url).hostname or ""

    @property
    def free_models(self) -> list[str]:
        return [m.strip() for m in self.free_model_allowlist.split(",") if m.strip()]

    @property
    def fallbacks(self) -> list[str]:
        return [m.strip() for m in self.openrouter_fallback_models.split(",") if m.strip()]

    @property
    def groq_models(self) -> list[str]:
        return [m.strip() for m in self.groq_model_allowlist.split(",") if m.strip()]

    @property
    def gemini_models(self) -> list[str]:
        return [m.strip() for m in self.gemini_model_allowlist.split(",") if m.strip()]

    def provider(self, name: str) -> dict:
        """One provider's settings, or an empty dict if it is not configured."""
        table = {
            "openrouter": {
                "key": self.openrouter_api_key,
                "base_url": self.openrouter_base_url,
                "model": self.openrouter_model,
                "allowlist": self.free_models,
                "fallbacks": self.fallbacks,
                # OpenRouter is the only one with a documented daily counter
                # this app can read, so it is the only one it shows.
                "quota_endpoint": "/key",
            },
            "groq": {
                "key": self.groq_api_key,
                "base_url": self.groq_base_url,
                "model": self.groq_model,
                "allowlist": self.groq_models,
                "fallbacks": [],
                "quota_endpoint": None,
            },
            "gemini": {
                "key": self.gemini_api_key,
                "base_url": self.gemini_base_url,
                "model": self.gemini_model,
                "allowlist": self.gemini_models,
                "fallbacks": [],
                "quota_endpoint": None,
            },
        }
        return table.get(name, {})

    @property
    def providers(self) -> list[str]:
        """Configured providers, in order, each with a validated model.

        A provider with a key but no model is skipped DELIBERATELY: a model
        reaches `*_MODEL` only after `phase0/probe_models.py` has seen it emit
        a valid tool call. Guessing one would be selecting a fallback without
        validating it.
        """
        out = []
        for name in (n.strip() for n in self.provider_order.split(",")):
            spec = self.provider(name)
            if spec.get("key") and spec.get("model"):
                out.append(name)
        return out


@lru_cache
def settings() -> Settings:
    return Settings()
