"""One reviewer, one session. Plus the limits a public demo needs.

A session owns a browser context, a workflow and an agent, and is the unit that
gets torn down. The caps exist because this is a link an unknown number of
people may open: a leaked context is a few hundred megabytes, and an
unthrottled agent is somebody's free-tier allowance.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass, field

from .agent import Agent
from .browser import CrmBrowser
from .config import settings
from .workflow import Workflow

log = logging.getLogger("session")


class SessionLimit(Exception):
    """Too many sessions. The reviewer is told to wait, not dropped silently."""


@dataclass
class Session:
    id: str
    browser: CrmBrowser
    workflow: Workflow
    agent: Agent
    created_at: float = field(default_factory=time.monotonic)
    # Set to interrupt whatever the agent is doing: a new utterance, a stop
    # button, or a disconnect.
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    turn: asyncio.Task | None = None

    @property
    def age(self) -> float:
        return time.monotonic() - self.created_at

    @property
    def expired(self) -> bool:
        return self.age > settings().session_ttl_seconds

    @property
    def seconds_left(self) -> int:
        return max(0, int(settings().session_ttl_seconds - self.age))

    async def interrupt(self) -> None:
        """Stop the current turn. Safe to call when nothing is running."""
        self.cancel.set()
        task = self.turn
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self.turn = None
        # A fresh event, so the next turn does not start pre-cancelled.
        self.cancel = asyncio.Event()


class SessionManager:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = asyncio.Lock()

    def count(self) -> int:
        return len(self._sessions)

    async def create(self) -> Session:
        async with self._lock:
            await self._reap_locked()
            if len(self._sessions) >= settings().max_sessions:
                raise SessionLimit(
                    f"The demo allows {settings().max_sessions} people at once and is "
                    "currently full. Please try again in a few minutes."
                )
            session_id = secrets.token_urlsafe(9)
            browser = CrmBrowser(session_id)
            workflow = Workflow(max_saves=settings().max_contacts_per_session)
            session = Session(
                id=session_id,
                browser=browser,
                workflow=workflow,
                agent=Agent(session_id, browser, workflow),
            )
            self._sessions[session_id] = session
        # Outside the lock: launching Chromium's context takes a moment and
        # must not block another reviewer's request.
        await browser.start()
        log.info("session=%s created (%d active)", session_id, len(self._sessions))
        return session

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    async def destroy(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return
        await session.interrupt()
        await session.browser.close()
        log.info("session=%s destroyed (%d active)", session_id, len(self._sessions))

    async def _reap_locked(self) -> None:
        for session_id, session in list(self._sessions.items()):
            if session.expired:
                log.info("session=%s expired after %.0fs", session_id, session.age)
                self._sessions.pop(session_id, None)
                await session.interrupt()
                await session.browser.close()

    async def reaper(self) -> None:
        """Belt and braces for the disconnect path.

        Contexts are released on disconnect, but a reviewer whose network drops
        never sends one -- so an expiry sweep is the thing that actually
        guarantees the memory comes back.
        """
        while True:
            try:
                await asyncio.sleep(30)
                async with self._lock:
                    await self._reap_locked()
            except asyncio.CancelledError:
                return
            except Exception:  # noqa: BLE001
                log.exception("reaper iteration failed")


manager = SessionManager()
