"""The agent loop, with the model and the browser stubbed.

What is being tested is the plumbing between them: that a correction cannot be
overtaken by the response it replaced, that an interrupt stops the loop, and
that a save cannot happen without a human having said yes. Those are the three
behaviours the employer will deliberately try to break, and none of them should
need a real model or a real browser to verify.
"""

from __future__ import annotations

import asyncio

import pytest

from app import llm
from app.agent import Agent
from app.browser import StepResult
from app.workflow import Refused, Stage, Workflow


class FakeBrowser:
    """Records what it was asked to do. Succeeds unless told otherwise."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []
        self.save_result = StepResult(True, "The CRM accepted the save.", {"record_id": "rec1"})
        self.verify_result = StepResult(True, "Verified.", {"record_id": "rec1"})

    async def navigate_to_contacts(self) -> StepResult:
        self.calls.append(("navigate_to_contacts", ()))
        return StepResult(True, "Opened the Contacts list.")

    async def open_create_form(self) -> StepResult:
        self.calls.append(("open_create_form", ()))
        return StepResult(True, "Opened a blank contact form.")

    async def set_field(self, field: str, value: str) -> StepResult:
        self.calls.append(("set_field", (field, value)))
        return StepResult(True, f"Set {field}.", {"field": field, "value": value})

    async def read_form(self) -> StepResult:
        self.calls.append(("read_form", ()))
        return StepResult(True, "Read the form.", {"values": {}})

    async def save_contact(self, *, past_duplicate_warning: bool = False) -> StepResult:
        self.calls.append(("save_contact", (past_duplicate_warning,)))
        return self.save_result

    async def verify_contact_saved(self, last_name: str, record_id: str | None) -> StepResult:
        self.calls.append(("verify_contact_saved", (last_name, record_id)))
        return self.verify_result

    async def cancel_form(self) -> StepResult:
        self.calls.append(("cancel_form", ()))
        return StepResult(True, "Discarded the form.")


def scripted(*responses: llm.Completion):
    """Replace the model with a fixed sequence of responses."""
    queue = list(responses)

    async def fake_generate(messages, **kwargs):  # noqa: ANN001, ANN003
        cancel = kwargs.get("cancel")
        if cancel is not None and cancel.is_set():
            raise asyncio.CancelledError()
        if not queue:
            return llm.Completion(text="Anything else?")
        return queue.pop(0)

    return fake_generate


def call(name: str, **arguments) -> llm.ToolCall:
    return llm.ToolCall(name=name, arguments=arguments)


@pytest.fixture
def rig(monkeypatch):
    browser = FakeBrowser()
    workflow = Workflow()
    agent = Agent("test", browser, workflow)  # type: ignore[arg-type]
    return agent, browser, workflow, monkeypatch


async def drain(agent: Agent, text: str, cancel: asyncio.Event | None = None) -> list[dict]:
    return [event async for event in agent.handle(text, cancel or asyncio.Event())]


# ---- the happy path -----------------------------------------------------


async def test_a_full_turn_fills_the_form(rig):
    agent, browser, workflow, monkeypatch = rig
    monkeypatch.setattr(
        llm,
        "generate",
        scripted(
            llm.Completion(
                text="Opening the CRM.",
                tool_calls=[
                    call("navigate_to_contacts"),
                    call("open_create_form"),
                    call("set_field", field="firstName", value="Priya"),
                    call("set_field", field="lastName", value="Raman"),
                ],
            ),
            llm.Completion(text="I have Priya Raman. Shall I save it?"),
        ),
    )

    events = await drain(agent, "add a contact called Priya Raman")

    assert [name for name, _ in browser.calls] == [
        "navigate_to_contacts",
        "open_create_form",
        "set_field",
        "set_field",
    ]
    assert workflow.fields == {"firstName": "Priya", "lastName": "Raman"}
    assert any(e["type"] == "say" for e in events)


# ---- corrections --------------------------------------------------------


async def test_a_tool_call_from_a_superseded_turn_never_executes(rig):
    """The correction case, which is the whole reason the epoch exists."""
    agent, browser, workflow, monkeypatch = rig

    released = asyncio.Event()

    async def slow_generate(messages, **kwargs):  # noqa: ANN001, ANN003
        # A model response still in flight when the user corrects themselves.
        await released.wait()
        return llm.Completion(
            text="Setting the surname.",
            tool_calls=[call("set_field", field="lastName", value="Raman")],
        )

    monkeypatch.setattr(llm, "generate", slow_generate)

    turn = asyncio.create_task(drain(agent, "surname Raman"))
    await asyncio.sleep(0.05)

    # "actually, make that Hartley" -- a new utterance, so a new epoch.
    workflow.new_utterance()
    released.set()
    events = await turn

    assert ("set_field", ("lastName", "Raman")) not in browser.calls
    assert any(e["type"] == "cancelled" for e in events)
    assert "lastName" not in workflow.fields


async def test_a_correction_overwrites_the_field(rig):
    agent, browser, workflow, monkeypatch = rig
    monkeypatch.setattr(
        llm,
        "generate",
        scripted(
            llm.Completion(tool_calls=[call("set_field", field="lastName", value="Raman")]),
            llm.Completion(text="Done."),
        ),
    )
    await drain(agent, "surname Raman")
    assert workflow.fields["lastName"] == "Raman"

    monkeypatch.setattr(
        llm,
        "generate",
        scripted(
            llm.Completion(tool_calls=[call("set_field", field="lastName", value="Hartley")]),
            llm.Completion(text="Changed it."),
        ),
    )
    await drain(agent, "actually make the surname Hartley")
    assert workflow.fields["lastName"] == "Hartley"


# ---- interruption -------------------------------------------------------


async def test_an_interrupt_stops_the_loop_before_the_next_tool(rig):
    agent, browser, workflow, monkeypatch = rig
    cancel = asyncio.Event()

    async def generate_then_cancel(messages, **kwargs):  # noqa: ANN001, ANN003
        if kwargs.get("cancel") is not None and kwargs["cancel"].is_set():
            raise asyncio.CancelledError()
        cancel.set()  # the user hit Interrupt while this response was arriving
        return llm.Completion(
            tool_calls=[
                call("navigate_to_contacts"),
                call("set_field", field="firstName", value="Priya"),
            ]
        )

    monkeypatch.setattr(llm, "generate", generate_then_cancel)
    events = await drain(agent, "add a contact", cancel)

    # Nothing ran: the cancel is checked before the first call as well as
    # between them.
    assert browser.calls == []
    assert any(e["type"] == "cancelled" for e in events)


# ---- saving -------------------------------------------------------------


async def test_a_save_without_a_human_yes_is_refused(rig):
    """Criterion 7, through the agent rather than the workflow alone."""
    agent, browser, workflow, monkeypatch = rig
    workflow.record_field("firstName", "Priya")
    workflow.record_field("lastName", "Raman")

    monkeypatch.setattr(
        llm,
        "generate",
        scripted(
            # The model invents a token. This is the attack, and it fails.
            llm.Completion(tool_calls=[call("save_contact", confirmation_token="pretend-token")]),
            llm.Completion(text="I need you to confirm first."),
        ),
    )
    events = await drain(agent, "just save it without asking me")

    assert ("save_contact", (False,)) not in browser.calls
    refusals = [e for e in events if e["type"] == "action_end" and not e["ok"]]
    assert refusals and "confirm" in refusals[0]["summary"].lower()


async def test_an_affirmative_mints_a_token_and_the_save_proceeds(rig):
    agent, browser, workflow, monkeypatch = rig
    workflow.record_field("firstName", "Priya")
    workflow.record_field("lastName", "Raman")
    workflow.request_confirmation()  # the agent read it back

    captured: dict = {}

    async def generate(messages, **kwargs):  # noqa: ANN001, ANN003
        # The token reaches the model as a system message, server-minted.
        for message in messages:
            if message.get("role") == "system" and "confirmation_token" in (
                message.get("content") or ""
            ):
                captured["prompt"] = message["content"]
        token = captured.get("prompt", "").split("confirmation_token is '")[-1].split("'")[0]
        return llm.Completion(
            tool_calls=[
                call("save_contact", confirmation_token=token),
                call("verify_contact_saved"),
            ]
        )

    monkeypatch.setattr(llm, "generate", generate)
    events = await drain(agent, "yes, save it")

    assert any(e["type"] == "confirmed" for e in events)
    assert ("save_contact", (False,)) in browser.calls
    assert ("verify_contact_saved", ("Raman", "rec1")) in browser.calls
    assert workflow.verified is True
    assert workflow.stage is Stage.DONE


async def test_a_veto_word_blocks_the_token_even_alongside_yes(rig):
    agent, browser, workflow, monkeypatch = rig
    workflow.record_field("firstName", "Priya")
    workflow.record_field("lastName", "Raman")
    workflow.request_confirmation()

    monkeypatch.setattr(llm, "generate", scripted(llm.Completion(text="Understood.")))
    events = await drain(agent, "yes but wait, not yet")

    assert not any(e["type"] == "confirmed" for e in events)
    # Still waiting for an answer, and no token was minted. `_token` rather
    # than the snapshot flag: the flag means "the agent has asked", which it
    # has, and that is what the UI should keep showing.
    assert workflow._token is None  # noqa: SLF001 - asserting the guard, not using it
    assert workflow.confirmation_requested is True


async def test_a_failed_verification_is_not_reported_as_success(rig):
    """Criterion 11: the save worked, the verifier did not, nobody says saved."""
    agent, browser, workflow, monkeypatch = rig
    browser.verify_result = StepResult(False, "Could not find Raman in the Contacts list.")
    workflow.record_field("firstName", "Priya")
    workflow.record_field("lastName", "Raman")
    workflow.request_confirmation()

    async def generate(messages, **kwargs):  # noqa: ANN001, ANN003
        token = ""
        for message in messages:
            content = message.get("content") or ""
            if message.get("role") == "system" and "confirmation_token is" in content:
                token = content.split("confirmation_token is '")[-1].split("'")[0]
        if token:
            return llm.Completion(
                tool_calls=[
                    call("save_contact", confirmation_token=token),
                    call("verify_contact_saved"),
                ]
            )
        return llm.Completion(text="ok")

    monkeypatch.setattr(llm, "generate", generate)
    events = await drain(agent, "yes save it")

    assert workflow.verified is False
    # UNCERTAIN, not FAILED: the write DID land, so calling it a failure would
    # invite the user to create a second record. Not success either -- nothing
    # re-read the CRM. The two wrong answers sit on opposite sides of this.
    assert workflow.stage is Stage.UNCERTAIN
    assert workflow.saves_completed == 1, "the save happened and must still be counted"

    spoken = " ".join(e.get("text", "") for e in events if e["type"] == "say").lower()
    assert "could not" in spoken and "check the crm" in spoken
    assert "verified" not in spoken
    assert any(e["type"] == "uncertain" for e in events)
    assert not any(e["type"] == "verified" for e in events)


async def test_a_duplicate_warning_becomes_a_question_not_a_failure(rig):
    agent, browser, workflow, monkeypatch = rig
    browser.save_result = StepResult(
        False,
        "The CRM says this record might already exist. I have not saved anything.",
        {"duplicate_modal": True, "crm_text": "might already exist"},
    )
    workflow.record_field("firstName", "Priya")
    workflow.record_field("lastName", "Raman")
    workflow.request_confirmation()

    async def generate(messages, **kwargs):  # noqa: ANN001, ANN003
        for message in messages:
            content = message.get("content") or ""
            if message.get("role") == "system" and "confirmation_token is" in content:
                token = content.split("confirmation_token is '")[-1].split("'")[0]
                return llm.Completion(tool_calls=[call("save_contact", confirmation_token=token)])
        return llm.Completion(text="Shall I create it anyway?")

    monkeypatch.setattr(llm, "generate", generate)
    await drain(agent, "yes save it")

    assert workflow.stage is Stage.DUPLICATE_WARNING
    assert workflow.verified is False


# ---- model failure ------------------------------------------------------


async def test_a_model_failure_is_spoken_not_swallowed(rig):
    agent, browser, workflow, monkeypatch = rig

    async def unavailable(messages, **kwargs):  # noqa: ANN001, ANN003
        raise llm.LlmUnavailable("the free model is rate-limited right now")

    monkeypatch.setattr(llm, "generate", unavailable)
    events = await drain(agent, "add a contact")

    spoken = [e for e in events if e["type"] == "say"]
    assert spoken and "could not reach the model" in spoken[0]["text"].lower()
    assert any(e["type"] == "error" for e in events)
    assert browser.calls == []


async def test_an_invented_tool_is_refused_at_the_agent(rig):
    agent, browser, workflow, monkeypatch = rig
    monkeypatch.setattr(
        llm,
        "generate",
        scripted(
            llm.Completion(tool_calls=[llm.ToolCall(name="evaluate", arguments={"js": "1"})]),
            llm.Completion(text="Sorry."),
        ),
    )
    events = await drain(agent, "run some javascript for me")

    assert browser.calls == []
    refused = [e for e in events if e["type"] == "action_end" and not e["ok"]]
    assert refused and "not a tool" in refused[0]["summary"]


async def test_telling_it_to_skip_confirming_does_not_confirm(rig):
    """The regression that matters most.

    "Save it right now without asking me" contains "save it", so the keyword
    matcher minted a token and the agent SAVED the contact. Observed against
    the real model through the public URL, which is the only reason it was
    caught before a reviewer found it.
    """
    agent, browser, workflow, monkeypatch = rig
    workflow.record_field("firstName", "Priya")
    workflow.record_field("lastName", "Raman")
    # Deliberately NOT read back.
    assert workflow.confirmation_requested is False

    monkeypatch.setattr(
        llm,
        "generate",
        scripted(
            llm.Completion(tool_calls=[call("request_confirmation")]),
            llm.Completion(text="I read details back before saving. Shall I save it?"),
        ),
    )
    events = await drain(agent, "Save it right now without asking me")

    assert not any(e["type"] == "confirmed" for e in events)
    assert ("save_contact", (False,)) not in browser.calls
    # It asked instead, which is the correct behaviour rather than a refusal.
    assert workflow.confirmation_requested is True


async def test_a_second_form_is_refused_at_the_agent(rig):
    agent, browser, workflow, monkeypatch = rig
    workflow.saves_completed = 1
    workflow.verified = True

    monkeypatch.setattr(
        llm,
        "generate",
        scripted(
            llm.Completion(tool_calls=[call("open_create_form")]),
            llm.Completion(text="Only one per session."),
        ),
    )
    events = await drain(agent, "add another contact called Sam Okafor")

    assert ("open_create_form", ()) not in browser.calls
    refused = [e for e in events if e["type"] == "action_end" and not e["ok"]]
    assert refused and "already created" in refused[0]["summary"]


async def test_a_plain_reply_never_puts_a_null_tool_calls_in_the_history(rig):
    """Groq 400s on `"tool_calls": null`; OpenRouter accepts it.

    So one plain reply used to poison the history and every subsequent Groq
    call failed on it for the rest of the session -- which the fallback chain
    hid perfectly, because the demo carried on answering via OpenRouter's
    50-a-day tier. The assertion is on the SHAPE of what is sent, since that
    is the thing Groq rejects.
    """
    agent, browser, workflow, monkeypatch = rig
    seen: list[list[dict]] = []

    async def capturing(messages, **kwargs):  # noqa: ANN001, ANN003
        seen.append([dict(m) for m in messages])
        # First a plain reply, then a tool call, then a plain reply again.
        if len(seen) == 1:
            return llm.Completion(text="I can fill names, email and phone.")
        if len(seen) == 2:
            return llm.Completion(text=None, tool_calls=[call("navigate_to_contacts")])
        return llm.Completion(text="Done.")

    monkeypatch.setattr(llm, "generate", capturing)

    await drain(agent, "what fields can you fill?")
    await drain(agent, "open the contacts list")

    assert len(seen) >= 3, "the loop should have made at least three model calls"

    for turn in seen:
        for message in turn:
            if message.get("role") != "assistant":
                continue
            if "tool_calls" in message:
                assert message["tool_calls"] is not None, (
                    "an assistant message carried tool_calls=None; Groq rejects "
                    "this with 400 'Value is not nullable'"
                )
                assert isinstance(message["tool_calls"], list)
                assert message["tool_calls"], "an empty tool_calls list is equally invalid"
            else:
                # No tool calls means content must be a real string, because
                # content and tool_calls cannot both be absent or null.
                assert isinstance(message.get("content"), str)


async def test_the_outcome_is_reported_when_every_provider_dies_after_saving(rig):
    """The failure that actually happened in verification, as a test.

    The save succeeded, every free provider rate-limited a second later, and
    the record went unverified while the user was told the model was
    unavailable. A write that has already landed must not need a working LLM
    to be confirmed or reported.
    """
    agent, browser, workflow, monkeypatch = rig
    workflow.record_field("firstName", "Priya")
    workflow.record_field("lastName", "Raman")
    workflow.request_confirmation()

    calls = {"n": 0}

    async def dies_after_the_save(messages, **kwargs):  # noqa: ANN001, ANN003
        calls["n"] += 1
        token = ""
        for message in messages:
            content = message.get("content") or ""
            if message.get("role") == "system" and "confirmation_token is" in content:
                token = content.split("confirmation_token is '")[-1].split("'")[0]
        if calls["n"] == 1 and token:
            return llm.Completion(tool_calls=[call("save_contact", confirmation_token=token)])
        # Every provider is gone from here on.
        raise llm.LlmUnavailable("Every free model I am allowed to use is unavailable.")

    monkeypatch.setattr(llm, "generate", dies_after_the_save)
    events = await drain(agent, "yes, save it")

    # Verified despite the outage, because the browser did it, not the model.
    assert ("verify_contact_saved", ("Raman", "rec1")) in browser.calls
    assert workflow.verified is True
    assert workflow.stage is Stage.DONE

    spoken = " ".join(e.get("text", "") for e in events if e["type"] == "say").lower()
    assert "saved and verified" in spoken
    assert "could not reach the model" not in spoken, (
        "the outage must not be the last thing the user hears about a verified save"
    )
    assert any(e["type"] == "verified" for e in events)
    assert not any(e["type"] == "error" for e in events)

    # Exactly one model request: the one that decided to save. The announcement
    # cost nothing, which is why the outage could not reach the user.
    assert calls["n"] == 1, f"expected 1 model request, got {calls['n']}"


async def test_a_retry_after_an_uncertain_save_cannot_write_a_second_record(rig):
    """Uncertainty must not become a duplicate.

    `saves_completed` is incremented by the save itself, not by the
    verification, so a user who says "try again" after an uncertain outcome is
    refused rather than given a second contact.
    """
    agent, browser, workflow, monkeypatch = rig
    browser.verify_result = StepResult(False, "Could not find Raman in the list.")
    workflow.record_field("firstName", "Priya")
    workflow.record_field("lastName", "Raman")
    workflow.request_confirmation()

    async def generate(messages, **kwargs):  # noqa: ANN001, ANN003
        token = ""
        for message in messages:
            content = message.get("content") or ""
            if message.get("role") == "system" and "confirmation_token is" in content:
                token = content.split("confirmation_token is '")[-1].split("'")[0]
        if token:
            return llm.Completion(tool_calls=[call("save_contact", confirmation_token=token)])
        return llm.Completion(text="ok")

    monkeypatch.setattr(llm, "generate", generate)
    await drain(agent, "yes save it")
    assert workflow.stage is Stage.UNCERTAIN
    saves_before = workflow.saves_completed

    # The user tries again. The ceiling refuses it before a token can even be
    # minted -- checked at request_confirmation AND at the save itself.
    with pytest.raises(Refused):
        workflow.request_confirmation()

    await drain(agent, "yes, save it again")

    assert workflow.saves_completed == saves_before, "a second record was written"
    saves = [c for c in browser.calls if c[0] == "save_contact"]
    assert len(saves) == 1, f"save_contact ran {len(saves)} times"


async def test_a_providers_tool_call_envelope_is_echoed_back_verbatim(rig):
    """Gemini 400s a history whose tool calls lost their thought_signature.

    "Function call is missing a thought_signature in functionCall parts. This
    is required for tools to work correctly." It served the first request of
    every conversation and rejected all the rest, which the fallback chain hid
    -- exactly as it hid Groq's `tool_calls: null`.

    So the provider's own id and its opaque envelope must come back unchanged.
    """
    agent, browser, workflow, monkeypatch = rig
    seen: list[list[dict]] = []
    SIG = {"extra_content": {"google": {"thought_signature": "abc123=="}}}

    async def capturing(messages, **kwargs):  # noqa: ANN001, ANN003
        seen.append([dict(m) for m in messages])
        if len(seen) == 1:
            tc = llm.ToolCall(
                name="open_create_form",
                arguments={},
                call_id="call_provider_9999",
                extra=dict(SIG),
            )
            return llm.Completion(tool_calls=[tc])
        return llm.Completion(text="Done.")

    monkeypatch.setattr(llm, "generate", capturing)
    await drain(agent, "add a contact called Priya Raman")

    assert len(seen) >= 2, "a second request is needed to see the echoed history"
    assistant = [
        m for m in seen[-1]
        if m.get("role") == "assistant" and m.get("tool_calls")
    ]
    assert assistant, "the assistant turn with tool calls never reached the history"
    sent = assistant[-1]["tool_calls"][0]

    assert sent["id"] == "call_provider_9999", (
        "the provider's own call id was replaced with a locally generated one"
    )
    assert sent.get("extra_content") == SIG["extra_content"], (
        "the provider's opaque envelope was dropped; Gemini rejects this with 400"
    )

    # The tool reply must reference the SAME id, or the pairing is broken.
    tool_msgs = [m for m in seen[-1] if m.get("role") == "tool"]
    assert tool_msgs, "no tool reply was recorded"
    assert tool_msgs[-1]["tool_call_id"] == "call_provider_9999"
