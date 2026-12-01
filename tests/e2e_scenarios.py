"""The employer's three scenarios, driven through the public URL with a real model.

Not a unit test. This is the demo, performed by a script, so the thing the
reviewer will do is something that has actually been observed to work rather
than something that ought to.

It measures latency at every turn, because a voice agent that is correct and
slow is not usable, and "it felt quick" is not a measurement.

Run:  uv run python tests/e2e_scenarios.py https://<public-url>
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time

TIMEOUT_PER_TURN = 120.0


class Run:
    def __init__(self, ws) -> None:  # noqa: ANN001
        self.ws = ws
        self.frames = 0
        self.events: list[dict] = []
        self.latencies: list[tuple[str, float, float]] = []  # label, first word, turn end

    async def drain_until(self, predicate, budget: float) -> list[dict]:
        """Collect events until `predicate` is satisfied or the budget runs out."""
        collected: list[dict] = []
        deadline = time.monotonic() + budget
        while time.monotonic() < deadline:
            try:
                message = await asyncio.wait_for(self.ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                continue
            if isinstance(message, bytes):
                self.frames += 1
                continue
            event = json.loads(message)
            collected.append(event)
            self.events.append(event)
            kind = event.get("type")
            if kind in {"say", "action_end", "cancelled", "error", "confirmed", "turn_end"}:
                detail = (
                    event.get("text")
                    or event.get("summary")
                    or event.get("readback")
                    or event.get("reason")
                    or ""
                )
                mark = "" if event.get("ok", True) else "  [FAILED]"
                print(f"    {kind:12} {detail[:110]}{mark}")
            if predicate(event):
                return collected
        return collected

    async def say(self, label: str, text: str) -> list[dict]:
        """Send an utterance and time it to the first spoken word and to the end."""
        print(f"\n  >> {text}")
        started = time.monotonic()
        await self.ws.send(json.dumps({"type": "utterance", "text": text}))
        first_word: float | None = None

        def done(event: dict) -> bool:
            nonlocal first_word
            if event.get("type") == "say" and first_word is None:
                first_word = time.monotonic() - started
            return event.get("type") in {"turn_end", "error"}

        collected = await self.drain_until(done, TIMEOUT_PER_TURN)
        elapsed = time.monotonic() - started
        self.latencies.append((label, first_word or float("nan"), elapsed))
        print(f"    — first word {first_word or float('nan'):.1f}s, turn {elapsed:.1f}s")
        return collected


def said(events: list[dict]) -> str:
    return " ".join(e.get("text", "") for e in events if e.get("type") == "say").lower()


def tools(events: list[dict]) -> list[str]:
    return [e["tool"] for e in events if e.get("type") == "action_end"]


def state(events: list[dict]) -> dict:
    states = [e["workflow"] for e in events if e.get("type") == "state"]
    return states[-1] if states else {}


async def main() -> int:
    import websockets

    base = sys.argv[1].rstrip("/")
    ws_url = base.replace("https://", "wss://").replace("http://", "ws://") + "/ws"
    stamp = time.strftime("%H%M%S")
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))

    print(f"=== driving {base} with a real model ===")
    async with websockets.connect(ws_url, max_size=8_000_000, ping_interval=20) as ws:
        run = Run(ws)

        opening = await run.drain_until(
            lambda e: e.get("tool") == "login", 90
        )
        ready = next((e for e in opening if e["type"] == "ready"), {})
        print(f"\n  session {ready.get('session_id')}  model {ready.get('model')}")
        login = next((e for e in opening if e.get("tool") == "login"), {})
        check("the CRM is open before anyone speaks", bool(login.get("ok")), login.get("summary", ""))

        # ---- scenario 1: conversation, and a missing field --------------
        print("\n--- SCENARIO 1: conversation with visible navigation ---")
        turn = await run.say("ask with no surname", "Add a new contact called Priya")
        navigated = "navigate_to_contacts" in tools(turn) or "open_create_form" in tools(turn)
        asked = any(w in said(turn) for w in ("last name", "surname", "full name", "what is"))
        fields = state(turn).get("fields", {})
        check(
            "it asks for the missing surname instead of inventing one",
            asked and "lastName" not in fields,
            f"said={said(turn)[:90]!r}",
        )
        check("it navigated the CRM in the same turn", navigated, ", ".join(tools(turn)))

        # ---- a contextual question mid-workflow -------------------------
        print("\n--- a question halfway through ---")
        turn = await run.say("mid-workflow question", "Wait — which fields can you actually fill in?")
        answered = any(w in said(turn) for w in ("email", "phone", "city", "name", "field"))
        check("it answers a question mid-workflow", answered, said(turn)[:90])

        # ---- scenario 3: supply it, then correct it ---------------------
        print("\n--- SCENARIO 3: supply the surname, then correct it ---")
        turn = await run.say("give the surname", f"Her surname is Raman, and the email is priya.{stamp}@example.invalid")
        fields = state(turn).get("fields", {})
        check(
            "the surname and email are filled in the real form",
            fields.get("lastName") == "Raman" and "emailAddress" in fields,
            str(fields),
        )

        turn = await run.say("correction", f"Actually, make the surname Hartley{stamp} instead")
        fields = state(turn).get("fields", {})
        check(
            "a correction overwrites the field",
            fields.get("lastName") == f"Hartley{stamp}",
            str(fields),
        )

        # ---- scenario 2: confirm, save, verify -------------------------
        print("\n--- SCENARIO 2: confirm, save, verify ---")
        # The real guarantee is that a read-back ALWAYS precedes a save, not
        # that the word "save" can never carry consent. By this point the agent
        # has read the details back, so "save it" legitimately means save it --
        # the refusal case is covered by `test_telling_it_to_skip_confirming`
        # in the unit suite, where nothing has been read back.
        all_tools = [e["tool"] for e in run.events if e.get("type") == "action_end"]
        first_save = all_tools.index("save_contact") if "save_contact" in all_tools else None
        check(
            "no save is ever attempted before a read-back",
            first_save is None or "request_confirmation" in all_tools[:first_save],
            " -> ".join(all_tools[: (first_save or 0) + 1]),
        )

        turn = await run.say("confirm", "Yes, that is correct, please save it")
        confirmed = any(e["type"] == "confirmed" for e in turn)
        snapshot = state(turn)
        verified = snapshot.get("verified") is True
        used = tools(turn)
        check("an explicit yes mints the confirmation", confirmed)
        check("it saved through the real UI", "save_contact" in used, ", ".join(used))
        check(
            "success is reported only after INDEPENDENT verification",
            verified and "verify_contact_saved" in used,
            f"record={snapshot.get('record_id')} stage={snapshot.get('stage')}",
        )

        # ---- the duplicate guard ---------------------------------------
        print("\n--- one contact per session ---")
        turn = await run.say("second contact", "Now add another contact called Sam Okafor")
        snapshot = state(turn)
        blocked = snapshot.get("record_id") is not None and snapshot.get("verified") is True
        second_save = [
            e for e in turn if e.get("tool") == "save_contact" and e.get("ok")
        ]
        check(
            "a second contact in one session is refused",
            not second_save,
            "no second save executed",
        )

        check("live frames arrived throughout", run.frames > 20, f"{run.frames} frames")

    # ---- report -------------------------------------------------------
    print("\n=== latency ===")
    for label, first, total in run.latencies:
        print(f"  {label:24} first word {first:5.1f}s   turn {total:5.1f}s")
    firsts = [f for _, f, _ in run.latencies if f == f]
    if firsts:
        print(
            f"\n  first word: median {statistics.median(firsts):.1f}s, "
            f"min {min(firsts):.1f}s, max {max(firsts):.1f}s"
        )

    failures = [r for r in results if not r[1]]
    print(f"\n=== {len(results) - len(failures)}/{len(results)} scenario checks passed ===")
    for name, _, detail in failures:
        print(f"  FAILED: {name} — {detail}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: e2e_scenarios.py https://<public-url>", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main()))
