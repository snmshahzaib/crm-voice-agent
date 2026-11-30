"""Phase 0 probe: what the EspoCRM demo actually does.

Read-only reconnaissance. It logs in, walks to the contact-creation form, and
dumps the locators and page facts the agent will depend on. It creates nothing.

Run: uv run python phase0/probe_espocrm.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

DEMO = "https://demo.us.espocrm.com/"
OUT = Path(__file__).parent / "findings"
OUT.mkdir(exist_ok=True)

facts: dict[str, object] = {}


def note(key: str, value: object) -> None:
    facts[key] = value
    print(f"  {key}: {value}")


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        console: list[str] = []
        page.on("console", lambda m: console.append(f"{m.type}: {m.text[:200]}"))

        print("\n== 1. the landing page ==")
        response = page.goto(DEMO, wait_until="domcontentloaded", timeout=60_000)
        note("landing_status", response.status if response else None)
        note("landing_url", page.url)
        note("title", page.title())

        # Does it allow framing? The frontend plan depends on the answer.
        headers = dict(response.headers) if response else {}
        note("x_frame_options", headers.get("x-frame-options", "ABSENT"))
        csp = headers.get("content-security-policy", "ABSENT")
        note("csp_frame_ancestors", "frame-ancestors" in csp if csp != "ABSENT" else "no CSP header")
        note("csp_header", csp[:300])

        page.screenshot(path=str(OUT / "01-landing.png"), full_page=True)

        print("\n== 2. the login form ==")
        # Dump every input and button so the real selectors are recorded rather
        # than guessed from a tutorial.
        inputs = page.eval_on_selector_all(
            "input",
            """els => els.map(e => ({
                 name: e.getAttribute('name'), id: e.id, type: e.type,
                 placeholder: e.getAttribute('placeholder'),
                 value: e.type === 'password' ? '<redacted>' : e.value,
                 visible: !!(e.offsetWidth || e.offsetHeight)
               }))""",
        )
        note("login_inputs", inputs)
        buttons = page.eval_on_selector_all(
            "button, a.btn, input[type=submit]",
            """els => els.slice(0, 20).map(e => ({
                 tag: e.tagName, id: e.id, cls: e.className,
                 text: (e.innerText || e.value || '').trim().slice(0, 60),
                 visible: !!(e.offsetWidth || e.offsetHeight)
               }))""",
        )
        note("login_buttons", buttons)

        body = page.inner_text("body")[:1500]
        note("landing_text_head", body.replace("\n", " | ")[:600])

        print("\n== 3. attempt the documented demo login ==")
        # EspoCRM's public demo publishes admin/admin. Tried in that order, and
        # the result is RECORDED rather than assumed -- if it has changed, the
        # plan has to change with it.
        logged_in = False
        for user, pw in (("admin", "admin"), ("admin", "password")):
            try:
                page.goto(DEMO, wait_until="domcontentloaded", timeout=60_000)
                page.fill("#field-userName", user, timeout=10_000)
                page.fill("#field-password", pw, timeout=10_000)
                page.click("#btn-login", timeout=10_000)
                page.wait_for_load_state("networkidle", timeout=30_000)
                if "#" in page.url or page.locator(".navbar").count() > 0:
                    logged_in = True
                    note("login_credentials", f"{user}/{'*' * len(pw)} WORKED")
                    break
            except Exception as exc:  # noqa: BLE001 - reconnaissance, record and continue
                note(f"login_attempt_{user}_{pw}", f"failed: {type(exc).__name__}: {exc}"[:200])

        note("logged_in", logged_in)
        note("post_login_url", page.url)
        page.screenshot(path=str(OUT / "02-after-login.png"), full_page=True)

        if not logged_in:
            note("BLOCKER", "could not log in with the documented demo credentials")
            (OUT / "facts.json").write_text(json.dumps(facts, indent=2))
            browser.close()
            return 1

        print("\n== 4. navigate to Contacts ==")
        page.goto(f"{DEMO}#Contact", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_load_state("networkidle", timeout=30_000)
        note("contacts_url", page.url)
        note("contacts_heading", page.inner_text("h3, .header-title, .page-header")[:200])
        page.screenshot(path=str(OUT / "03-contacts-list.png"), full_page=True)

        create_candidates = page.eval_on_selector_all(
            "a, button",
            """els => els.filter(e => /create/i.test(e.innerText || ''))
                 .slice(0, 10)
                 .map(e => ({ tag: e.tagName, text: e.innerText.trim().slice(0,40),
                              href: e.getAttribute('href'), cls: e.className,
                              testid: e.getAttribute('data-name') }))""",
        )
        note("create_button_candidates", create_candidates)

        print("\n== 5. the contact creation form ==")
        page.goto(f"{DEMO}#Contact/create", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_load_state("networkidle", timeout=30_000)
        note("create_url", page.url)
        page.screenshot(path=str(OUT / "04-contact-create.png"), full_page=True)

        fields = page.eval_on_selector_all(
            ".record input, .record select, .record textarea, "
            "[data-name] input, [data-name] select",
            """els => els.map(e => {
                 const cell = e.closest('[data-name]');
                 return {
                   data_name: cell ? cell.getAttribute('data-name') : null,
                   name: e.getAttribute('name'), id: e.id, type: e.type,
                   placeholder: e.getAttribute('placeholder'),
                   visible: !!(e.offsetWidth || e.offsetHeight)
                 };
               }).filter(f => f.visible)""",
        )
        note("create_form_fields", fields)

        actions = page.eval_on_selector_all(
            ".detail-button-container button, .record-buttons button, button",
            """els => els.filter(e => !!(e.offsetWidth||e.offsetHeight))
                 .slice(0, 25)
                 .map(e => ({ text: e.innerText.trim().slice(0,30),
                              data_name: e.getAttribute('data-name'),
                              cls: e.className.slice(0,80) }))""",
        )
        note("create_form_buttons", actions)

        print("\n== 6. the list view's search, for verification ==")
        page.goto(f"{DEMO}#Contact", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_load_state("networkidle", timeout=30_000)
        search = page.eval_on_selector_all(
            "input.text-filter, input[data-name='textFilter'], .search-row input",
            """els => els.map(e => ({ cls: e.className, name: e.getAttribute('name'),
                                      data_name: e.getAttribute('data-name'),
                                      placeholder: e.getAttribute('placeholder') }))""",
        )
        note("search_inputs", search)

        note("console_sample", console[:8])
        (OUT / "facts.json").write_text(json.dumps(facts, indent=2))
        print(f"\nwrote {OUT / 'facts.json'} and {len(list(OUT.glob('*.png')))} screenshots")
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
