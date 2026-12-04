"""The only module that touches Playwright.

It decides nothing. It receives an already-validated tool call, performs it
against the real EspoCRM demo, and reports what happened — including, honestly,
when it did not work.

Two things Phase 0 measured shape everything here:

1. `wait_until="networkidle"` resolves BEFORE the SPA renders a view. So every
   step waits for a specific locator, never for a duration, and
   `open_create_form` retries with a navigation fallback because one
   click-and-wait sequence failed three times at 30 s each and then worked
   moments later via the hash route.

2. The demo has no password. The username is a `<select>` with one option and
   the submit is `#btn-login`.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Route,
    TimeoutError as PlaywrightTimeout,
    async_playwright,
)

from .config import settings
from .tools import FIELDS

log = logging.getLogger("browser")


@dataclass
class StepResult:
    ok: bool
    summary: str
    data: dict = field(default_factory=dict)


class DomainRefused(Exception):
    """Navigation to something other than the CRM. Refused and logged."""


_playwright: Playwright | None = None
_browser: Browser | None = None
_lock = asyncio.Lock()


async def shared_browser() -> Browser:
    """One Chromium for the process; one CONTEXT per reviewer.

    A browser per session would be the obvious thing and would exhaust a
    512 MB-class box with two reviewers. Contexts give the isolation that
    matters -- separate cookies, storage and cache -- for a fraction of the
    memory.
    """
    global _playwright, _browser
    async with _lock:
        if _browser is None or not _browser.is_connected():
            if _playwright is None:
                _playwright = await async_playwright().start()
            _browser = await _playwright.chromium.launch(
                headless=settings().headless,
                args=[
                    "--disable-dev-shm-usage",  # /dev/shm is tiny in containers
                    "--no-sandbox",
                    "--disable-gpu",
                ],
            )
        return _browser


async def close_shared_browser() -> None:
    global _playwright, _browser
    async with _lock:
        if _browser is not None:
            await _browser.close()
            _browser = None
        if _playwright is not None:
            await _playwright.stop()
            _playwright = None


class CrmBrowser:
    """One reviewer's browser context, locked to the CRM origin."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self.logged_in = False
        self.blocked_requests: list[str] = []

    # ---- lifecycle ------------------------------------------------------

    async def start(self) -> None:
        cfg = settings()
        browser = await shared_browser()
        self.context = await browser.new_context(
            viewport={"width": cfg.viewport_width, "height": cfg.viewport_height},
            locale="en-US",
        )
        self.context.set_default_timeout(cfg.step_timeout_ms)
        self.page = await self.context.new_page()
        await self.page.route("**/*", self._gate)

    async def _gate(self, route: Route) -> None:
        """Network allowlist.

        The CRM origin and the Google Maps script it loads for its address
        widget. Everything else is aborted and recorded -- so a stored CRM
        record cannot make this browser fetch an attacker's host, and the
        refusals are visible rather than silent.
        """
        host = (route.request.url.split("/")[2] if "//" in route.request.url else "").lower()
        allowed = (
            host == settings().crm_host
            or host.endswith(".espocrm.com")
            or host in {"maps.googleapis.com", "fonts.googleapis.com", "fonts.gstatic.com"}
        )
        if allowed:
            await route.continue_()
            return
        if len(self.blocked_requests) < 50:
            self.blocked_requests.append(route.request.url[:200])
        log.info("session=%s blocked off-domain request host=%s", self.session_id, host)
        await route.abort()

    async def close(self) -> None:
        # Best effort: a reviewer closing a laptop lid must not leave a context
        # holding memory until the process restarts.
        try:
            if self.context is not None:
                await self.context.close()
        except Exception as exc:  # noqa: BLE001
            log.warning("session=%s context close failed: %s", self.session_id, exc)
        finally:
            self.context = None
            self.page = None

    # ---- helpers --------------------------------------------------------

    def _require_page(self) -> Page:
        if self.page is None:
            raise RuntimeError("browser session is not started")
        return self.page

    async def screenshot(self) -> bytes | None:
        page = self.page
        if page is None:
            return None
        try:
            return await page.screenshot(type="jpeg", quality=settings().frame_quality)
        except Exception:  # a navigation mid-screenshot is normal, not an error
            return None

    async def current_url(self) -> str:
        page = self.page
        return page.url if page else ""

    # ---- the seven tools ------------------------------------------------

    async def login(self) -> StepResult:
        """Open the demo and sign in. No password: Phase 0 §2.

        The click is retried, and that is not defensive padding. The first
        version used `wait_until="domcontentloaded"` and clicked as soon as
        `#btn-login` existed -- which it does before the application has
        attached its submit handler, so the click did nothing at all and every
        live test failed on a page that looked perfectly healthy. Waiting for
        the network to settle first, and re-clicking if the nav never appears,
        is what makes it reliable.
        """
        page = self._require_page()
        cfg = settings()
        for attempt in (1, 2):
            try:
                if attempt == 1:
                    await page.goto(cfg.crm_base_url, wait_until="networkidle")
                else:
                    await page.reload(wait_until="networkidle")

                if await page.locator("a[href='#Contact']").count():
                    self.logged_in = True  # a previous session is still valid
                    return StepResult(True, "Already signed in.", {"url": page.url})

                button = page.locator("#btn-login")
                await button.wait_for(state="visible", timeout=20_000)
                await button.click()
                await page.wait_for_selector("a[href='#Contact']", timeout=25_000)
                self.logged_in = True
                return StepResult(True, "Signed in to the CRM demo.", {"url": page.url})
            except PlaywrightTimeout:
                log.info("session=%s login attempt %s timed out", self.session_id, attempt)
        return StepResult(
            False,
            "The CRM demo did not finish loading the sign-in. It is a shared "
            "public demo and is sometimes slow.",
        )

    async def navigate_to_contacts(self) -> StepResult:
        page = self._require_page()
        if not self.logged_in:
            result = await self.login()
            if not result.ok:
                return result
        if await self._open_contacts_list():
            return StepResult(True, "Opened the Contacts list.", {"url": page.url})
        return StepResult(False, "The Contacts list did not load in time.")

    async def open_create_form(self) -> StepResult:
        """Open the blank create form, with the fallback Phase 0 showed is needed.

        Gets to the Contacts list first if it is not already there, so the
        caller needs ONE step rather than two. That is a saving in model
        requests, not just in code: every extra tool call is another full
        request carrying the system prompt and all eight schemas, and getting
        from the list to the create button needs no reasoning at all.

        It deliberately still goes list -> click Create rather than jumping
        straight to the route, because driving the real UI is the point and a
        reviewer watching the browser should see it happen.
        """
        page = self._require_page()
        cfg = settings()
        # Gate on being ON the Contacts list, NOT on a create link existing.
        # Measured: immediately after login the dashboard already carries TWO
        # `a[data-name='create']` links of its own, so a presence check passed,
        # the navigation was skipped, and the click then waited out its full
        # 10 s on a dashboard element that never became actionable -- 11.2 s to
        # do what takes 0.5 s from the list. `input.text-filter` is the list's
        # own search box and is exactly what _open_contacts_list waits for.
        if not await page.locator("input.text-filter").count():
            await self._open_contacts_list()
        for attempt in (1, 2, 3):
            try:
                if attempt == 1:
                    await page.click("a[data-name='create']", timeout=10_000)
                else:
                    # The route directly. Phase 0: clicking failed three times
                    # in a row and this worked moments later.
                    await page.goto(
                        f"{cfg.crm_base_url}/?l=en_US#Contact/create",
                        wait_until="domcontentloaded",
                    )
                await page.wait_for_selector("input[data-name='firstName']", timeout=20_000)
                await page.wait_for_timeout(400)  # let the remaining cells paint
                return StepResult(
                    True, "Opened a blank contact form.", {"attempts": attempt, "url": page.url}
                )
            except PlaywrightTimeout:
                log.info("session=%s create form attempt %s timed out", self.session_id, attempt)
        return StepResult(
            False,
            "The contact form did not open after three attempts. The shared demo "
            "is not responding.",
        )

    async def set_field(self, field_name: str, value: str) -> StepResult:
        page = self._require_page()
        spec = FIELDS[field_name]
        try:
            locator = page.locator(spec["locator"]).first
            await locator.wait_for(state="visible", timeout=10_000)
            await locator.fill("")
            await locator.fill(value)
            # Read back rather than assume. `fill` can succeed against an input
            # the application then reformats or rejects.
            actual = await locator.input_value()
            if actual.strip() != value.strip():
                return StepResult(
                    False,
                    f"The {spec['label']} field shows {actual!r} rather than {value!r}.",
                    {"field": field_name, "expected": value, "actual": actual},
                )
            return StepResult(
                True, f"Set {spec['label']} to {value}.", {"field": field_name, "value": actual}
            )
        except PlaywrightTimeout:
            return StepResult(False, f"The {spec['label']} field was not available.")

    async def read_form(self) -> StepResult:
        """A whitelisted snapshot. The model never sees page HTML."""
        page = self._require_page()
        values: dict[str, str] = {}
        for name, spec in FIELDS.items():
            try:
                locator = page.locator(spec["locator"])
                if await locator.count():
                    v = await locator.input_value()
                    if v.strip():
                        values[name] = v.strip()
            except Exception:  # noqa: BLE001 - a missing field is just absent
                continue
        return StepResult(True, "Read the form.", {"values": values})

    async def _duplicate_modal(self) -> str | None:
        """EspoCRM's duplicate check, if it is currently blocking the save.

        Found the hard way: the save simply stalled, the URL never changed, and
        the generic "did not complete" message was technically true and
        useless. EspoCRM opens a modal saying "The record you are creating
        might already exist" with Create and Cancel.

        Clicking Create automatically would be the easy fix and the wrong one:
        the brief asks for duplicate contacts to be PREVENTED, so this is a
        question for the user, not a dialog to dismiss.
        """
        page = self._require_page()
        try:
            modal = page.locator(".modal:visible").first
            if not await modal.count():
                return None
            text = (await modal.inner_text()).replace("\n", " ").strip()
            if "might already exist" not in text:
                return None
            return " ".join(text.split())[:300]
        except Exception:  # noqa: BLE001
            return None

    async def save_contact(self, *, past_duplicate_warning: bool = False) -> StepResult:
        """Press Save, and report what the CRM did. Does NOT claim success."""
        page = self._require_page()

        if past_duplicate_warning and await self._duplicate_modal() is not None:
            # The user has been told and said create it anyway.
            try:
                await page.locator(".modal:visible button[data-name='save']").first.click(
                    timeout=10_000
                )
            except PlaywrightTimeout:
                return StepResult(False, "The duplicate warning's Create button did not respond.")
        else:
            try:
                await page.click("button[data-name='save']", timeout=10_000)
            except PlaywrightTimeout:
                return StepResult(False, "The Save button did not respond.")

        # Polled rather than `wait_for_url("**view/**")`. The success signal is
        # in the URL FRAGMENT (`#Contact/view/<id>`), and relying on how a glob
        # matcher treats fragments is relying on something that is not written
        # down. Reading `page.url` is unambiguous, and it also yields how long
        # the save actually took.
        url = ""
        duplicate: str | None = None
        for _ in range(50):  # 25s, in 500ms steps
            url = page.url
            if "/view/" in url:
                break
            duplicate = await self._duplicate_modal()
            if duplicate is not None:
                break
            await page.wait_for_timeout(500)

        if duplicate is not None:
            return StepResult(
                False,
                "The CRM says this record might already exist. I have not saved "
                "anything. Shall I create it anyway, or would you like to change "
                "the details?",
                {"duplicate_modal": True, "crm_text": duplicate},
            )

        if "/view/" not in url:
            errors = await self._validation_messages()
            if errors:
                return StepResult(
                    False, "The CRM rejected the form: " + "; ".join(errors), {"errors": errors}
                )
            return StepResult(
                False,
                "Save did not complete — the CRM did not open the saved record.",
            )

        record_id = url.split("/view/")[-1] if "/view/" in url else None
        if not record_id:
            return StepResult(False, "Save appeared to work but no record id was returned.")
        # Deliberately NOT "saved". Only the verifier gets to say that.
        return StepResult(
            True,
            "The CRM accepted the save and opened the record.",
            {"record_id": record_id, "url": url},
        )

    async def _validation_messages(self) -> list[str]:
        page = self._require_page()
        try:
            return [
                t.strip()
                for t in await page.locator(".field.has-error, .validation-message").all_inner_texts()
                if t.strip()
            ][:5]
        except Exception:  # noqa: BLE001
            return []

    async def verify_contact_saved(self, last_name: str, record_id: str | None) -> StepResult:
        """Re-read the CRM. The only thing allowed to conclude 'saved'.

        It goes back to the list and searches, rather than reloading the detail
        view: a detail view can render from the client-side model that the save
        populated, which would be the save telling us about itself.
        """
        page = self._require_page()
        cfg = settings()
        try:
            if not await self._open_contacts_list():
                return StepResult(
                    False,
                    "The Contacts list did not load, so I could not verify. The save "
                    "may have worked -- I am not going to claim it did.",
                )
            await page.fill("input.text-filter", last_name)
            await page.press("input.text-filter", "Enter")
            # Poll for the row rather than sleeping on a guess.
            for _ in range(20):
                await page.wait_for_timeout(500)
                rows = await page.eval_on_selector_all(
                    "tr[data-id]",
                    "els => els.map(e => ({id: e.getAttribute('data-id'),"
                    " text: e.innerText.replace(/\\s+/g, ' ').trim()}))",
                )
                for row in rows:
                    matches_id = record_id is not None and row["id"] == record_id
                    matches_name = last_name.lower() in (row["text"] or "").lower()
                    if matches_id or matches_name:
                        return StepResult(
                            True,
                            f"Verified: the contact is in the CRM (record {row['id']}).",
                            {"record_id": row["id"], "row": row["text"][:160]},
                        )
            return StepResult(
                False,
                f"Could not find {last_name} in the Contacts list, so I cannot "
                "confirm the contact was saved.",
            )
        except PlaywrightTimeout:
            return StepResult(False, "The Contacts list did not load, so I could not verify.")

    async def _open_contacts_list(self) -> bool:
        """Get to the Contacts list, whichever way works.

        Clicking the nav link FIRST, because `goto` to `.../#Contact` from
        `.../#Contact/view/<id>` is a same-document hash change and EspoCRM's
        router does not always re-render on it -- so `input.text-filter` never
        appeared and verification timed out twice at 30 s each. The save had
        worked; the agent correctly refused to say so, which is the honest
        behaviour and also a 63-second turn.
        
        Phase 0 found the same trap on `#Contact/create`. A full reload is the
        fallback, because that genuinely re-routes.
        """
        page = self._require_page()
        cfg = settings()
        for attempt in (1, 2, 3):
            try:
                if attempt == 1 and await page.locator("a[href='#Contact']").count():
                    await page.click("a[href='#Contact']", timeout=8_000)
                elif attempt == 2:
                    await page.goto(
                        f"{cfg.crm_base_url}/?l=en_US#Contact", wait_until="domcontentloaded"
                    )
                else:
                    await page.reload(wait_until="networkidle")
                # Short: a fallback that costs 30 s is a fallback nobody waits
                # for, and this runs while someone is listening.
                await page.wait_for_selector("input.text-filter", timeout=10_000)
                return True
            except PlaywrightTimeout:
                log.info(
                    "session=%s contacts list attempt %s timed out", self.session_id, attempt
                )
        return False

    async def cancel_form(self) -> StepResult:
        page = self._require_page()
        try:
            # A duplicate warning sits on top of the form, so its Cancel is the
            # one a click would land on first. Dismiss it, then the form.
            if await self._duplicate_modal() is not None:
                await page.locator(".modal:visible button[data-name='cancel']").first.click(
                    timeout=10_000
                )
                await page.wait_for_timeout(500)
            await page.click("button[data-name='cancel']", timeout=10_000)
            return StepResult(True, "Discarded the form without saving.")
        except PlaywrightTimeout:
            return StepResult(False, "The Cancel button did not respond.")
