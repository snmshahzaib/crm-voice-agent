"""FastAPI: one WebSocket per reviewer, carrying JSON events and JPEG frames.

The live view is server-side screenshot streaming, because Phase 0 measured
`X-Frame-Options: DENY` and `frame-ancestors 'self'` on the CRM. There is no
iframe option to fall back to.

Frames go out as **binary** messages and everything else as **text**, so the
client tells them apart without wrapping a JPEG in base64 — which would cost a
third more bytes on the one thing that needs to feel live.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import llm
from .browser import close_shared_browser
from .config import settings
from .session import Session, SessionLimit, manager
from .tools import FIELDS

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
log = logging.getLogger("main")

# Docs endpoints OFF. FastAPI serves /docs, /redoc and /openapi.json by
# default, and once Funnel publishes this they are reachable by anyone on the
# internet. The schema only ever described /healthz, so nothing secret leaked
# -- but an interactive API console is not part of the demo, and the smallest
# public surface that still does the job is the right one.
app = FastAPI(title="CRM Voice Agent", docs_url=None, redoc_url=None, openapi_url=None)
_reaper: asyncio.Task | None = None


@app.on_event("startup")
async def _startup() -> None:
    global _reaper
    _reaper = asyncio.create_task(manager.reaper())


@app.on_event("shutdown")
async def _shutdown() -> None:
    if _reaper is not None:
        _reaper.cancel()
    await close_shared_browser()


@app.get("/healthz")
async def healthz() -> JSONResponse:
    cfg = settings()
    # Ready when ANY provider is configured with a validated model.
    model_ready = bool(cfg.providers)
    return JSONResponse(
        {
            "ok": True,
            "providers": cfg.providers,
            "quota": await llm.free_tier_quota(),
            "sessions_active": manager.count(),
            "sessions_max": cfg.max_sessions,
            # Stated plainly so a reviewer opening the page knows whether the
            # agent can think, rather than finding out when it cannot.
            "model_configured": model_ready,
            "model": cfg.provider(cfg.providers[0])["model"] if cfg.providers else None,
            "crm": cfg.crm_base_url,
        }
    )


async def _stream_frames(ws: WebSocket, session: Session) -> None:
    """Push JPEG frames while the socket is open, skipping unchanged ones.

    Measured before this existed: 53 kB a frame at 2.12 fps is 110 kB/s, so a
    fifteen-minute session shipped ~97 MB. That is most of Cloud Run's free
    monthly egress for ten visitors, and my first cost estimate was five times
    too low because I had measured the near-empty login page.

    The CRM is static between actions -- nothing moves while the agent is
    thinking -- so most of those frames were identical. A digest comparison
    drops them. A keepalive still goes out every few seconds so a client that
    reconnects is not left looking at nothing.
    """
    interval = settings().frame_interval_ms / 1000
    last_digest = ""
    last_sent = 0.0
    while True:
        await asyncio.sleep(interval)
        frame = await session.browser.screenshot()
        if not frame:
            continue
        digest = hashlib.blake2b(frame, digest_size=8).hexdigest()
        stale = time.monotonic() - last_sent > 3.0
        if digest == last_digest and not stale:
            continue
        last_digest = digest
        last_sent = time.monotonic()
        await ws.send_bytes(frame)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    try:
        session = await manager.create()
    except SessionLimit as exc:
        await ws.send_text(json.dumps({"type": "rejected", "text": str(exc)}))
        await ws.close()
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("could not start a session")
        await ws.send_text(
            json.dumps({"type": "rejected", "text": f"Could not start a browser: {exc}"})
        )
        await ws.close()
        return

    cfg = settings()
    model_ready = bool(cfg.providers)
    await ws.send_text(
        json.dumps(
            {
                "type": "ready",
                "session_id": session.id,
                "seconds_left": session.seconds_left,
                "model_configured": model_ready,
                "model": cfg.provider(cfg.providers[0])["model"] if cfg.providers else None,
                "provider": cfg.providers[0] if cfg.providers else None,
                "providers": cfg.providers,
                "quota": await llm.free_tier_quota(),
                "fields": list(FIELDS),
                "crm": cfg.crm_base_url,
            }
        )
    )

    frames = asyncio.create_task(_stream_frames(ws, session))

    async def run_turn(text: str) -> None:
        try:
            async for event in session.agent.handle(text, session.cancel):
                await ws.send_text(json.dumps(event))
            await ws.send_text(json.dumps({"type": "turn_end"}))
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await ws.send_text(json.dumps({"type": "cancelled", "reason": "interrupted"}))
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("session=%s turn failed", session.id)
            with contextlib.suppress(Exception):
                await ws.send_text(
                    json.dumps({"type": "error", "text": f"Something broke: {type(exc).__name__}."})
                )

    try:
        # Open the CRM immediately, so the live view shows the real thing
        # before anyone says a word.
        login = await session.browser.login()
        await ws.send_text(
            json.dumps({"type": "action_end", "tool": "login", "ok": login.ok, "summary": login.summary})
        )

        while True:
            raw = await ws.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                continue
            kind = message.get("type")

            if kind == "utterance":
                text = (message.get("text") or "").strip()[:500]
                if not text:
                    continue
                # A new utterance interrupts the old turn. This is the
                # mechanism behind both "correct me halfway" and "talk over
                # the agent": the previous turn is cancelled and its epoch goes
                # stale, so nothing it planned can still execute.
                await session.interrupt()
                await ws.send_text(json.dumps({"type": "heard", "text": text}))
                session.turn = asyncio.create_task(run_turn(text))

            elif kind == "interrupt":
                await session.interrupt()
                await ws.send_text(json.dumps({"type": "interrupted"}))

            elif kind == "ping":
                await ws.send_text(
                    json.dumps({"type": "pong", "seconds_left": session.seconds_left})
                )

            if session.expired:
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "expired",
                            "text": "This demo session has reached its time limit. "
                            "Reload the page to start a new one.",
                        }
                    )
                )
                break

    except WebSocketDisconnect:
        log.info("session=%s disconnected", session.id)
    except Exception:  # noqa: BLE001
        log.exception("session=%s socket error", session.id)
    finally:
        frames.cancel()
        with contextlib.suppress(Exception):
            await manager.destroy(session.id)
        with contextlib.suppress(Exception):
            await ws.close()


# The built frontend, when it exists. Mounted last so it cannot shadow /ws.
_static = Path(__file__).parent.parent / "frontend" / "dist"
if _static.is_dir():
    app.mount("/", StaticFiles(directory=str(_static), html=True), name="ui")
