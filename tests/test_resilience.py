"""Session limits, cleanup and expiry — the things that keep a public link alive.

No model and no network. These are the behaviours a reviewer never sees working
and definitely notices when they are absent: a fourth visitor told to wait
rather than dropped, and a browser context that comes back when someone closes
their laptop.
"""

from __future__ import annotations

import asyncio

import pytest

from app import session as session_module
from app.config import Settings
from app.session import SessionLimit, SessionManager


class FakeContext:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class FakeCrmBrowser:
    """Stands in for Playwright. Records whether it was released."""

    instances: list["FakeCrmBrowser"] = []

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.started = False
        self.closed = False
        FakeCrmBrowser.instances.append(self)

    async def start(self) -> None:
        self.started = True

    async def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def fake_browser(monkeypatch):
    FakeCrmBrowser.instances.clear()
    monkeypatch.setattr(session_module, "CrmBrowser", FakeCrmBrowser)
    yield


def configure(monkeypatch, **overrides):
    base = {"max_sessions": 2, "session_ttl_seconds": 900, "max_contacts_per_session": 1}
    base.update(overrides)
    settings = Settings(**base)
    monkeypatch.setattr(session_module, "settings", lambda: settings)
    return settings


async def test_each_visitor_gets_their_own_browser_context(monkeypatch):
    configure(monkeypatch)
    manager = SessionManager()
    first = await manager.create()
    second = await manager.create()

    assert first.id != second.id
    assert first.browser is not second.browser
    # And separate workflow state, so one visitor's contact is not the other's.
    first.workflow.record_field("firstName", "Priya")
    assert second.workflow.fields == {}


async def test_a_visitor_over_the_limit_is_told_to_wait(monkeypatch):
    configure(monkeypatch, max_sessions=2)
    manager = SessionManager()
    await manager.create()
    await manager.create()

    with pytest.raises(SessionLimit, match="currently full"):
        await manager.create()


async def test_a_disconnect_releases_the_browser(monkeypatch):
    configure(monkeypatch)
    manager = SessionManager()
    created = await manager.create()
    browser = created.browser

    await manager.destroy(created.id)

    assert browser.closed is True  # type: ignore[attr-defined]
    assert manager.count() == 0
    assert manager.get(created.id) is None


async def test_destroying_an_unknown_session_is_harmless(monkeypatch):
    """A double disconnect must not raise: the socket's finally block runs it."""
    configure(monkeypatch)
    manager = SessionManager()
    created = await manager.create()
    await manager.destroy(created.id)
    await manager.destroy(created.id)  # again
    assert manager.count() == 0


async def test_an_expired_session_is_reaped_and_frees_its_slot(monkeypatch):
    """The visitor whose network simply drops never sends a disconnect."""
    configure(monkeypatch, max_sessions=1, session_ttl_seconds=0)
    manager = SessionManager()
    stale = await manager.create()
    browser = stale.browser

    assert stale.expired is True
    # The slot is reclaimed by creating, which reaps first -- so a dead
    # session cannot hold the only slot for the next visitor.
    fresh = await manager.create()

    assert browser.closed is True  # type: ignore[attr-defined]
    assert fresh.id != stale.id
    assert manager.count() == 1


async def test_interrupting_a_session_with_nothing_running_is_safe(monkeypatch):
    configure(monkeypatch)
    manager = SessionManager()
    created = await manager.create()
    await created.interrupt()  # no turn in flight
    assert created.turn is None
    # And the cancel event is fresh, so the next turn does not start cancelled.
    assert created.cancel.is_set() is False


async def test_interrupting_cancels_a_running_turn(monkeypatch):
    configure(monkeypatch)
    manager = SessionManager()
    created = await manager.create()

    started = asyncio.Event()

    async def long_turn() -> None:
        started.set()
        await asyncio.sleep(30)

    created.turn = asyncio.create_task(long_turn())
    await started.wait()

    await created.interrupt()

    assert created.turn is None
    assert created.cancel.is_set() is False


async def test_seconds_left_counts_down_and_floors_at_zero(monkeypatch):
    configure(monkeypatch, session_ttl_seconds=0)
    manager = SessionManager()
    created = await manager.create()
    assert created.seconds_left == 0  # never negative, which would render oddly
