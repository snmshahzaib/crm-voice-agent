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
        "particle-ai/particle-1:free,"
        "nvidia/nemotron-3.5-super-vl:free,"
        "nvidia/nemotron-3-ultra-550b-a55b:free,"
        "recursive/flint-v1.0:free,"
        "liquid/lfm-3-1.7b:free,"
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
    )
    # Deliberately NOT on the allowlist: openrouter/auto, auto-code, auto-beta,
    # pareto-code, openrouter/free and typesafe/jev-router. They advertise
    # zero prompt cost and tool support, and they are ROUTERS -- they pick a
    # model for you, and that model can be a paid one. "Free models only"
    # cannot be satisfied by something whose job is to choose on your behalf.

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


@lru_cache
def settings() -> Settings:
    return Settings()
