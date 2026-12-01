"""The guards, tested without a model or a browser.

These are the criteria that protect the demo from itself: a stale response
after a correction, a save without consent, a second save, a tool the model
invented.
"""

from __future__ import annotations

import pytest

from app.tools import FIELDS, ToolCallError, openai_tool_schemas, validate
from app.workflow import Refused, Stage, Workflow


# ---- the tool vocabulary ------------------------------------------------


def test_only_the_eight_tools_exist():
    names = {t["function"]["name"] for t in openai_tool_schemas()}
    assert names == {
        "navigate_to_contacts",
        "open_create_form",
        "set_field",
        "read_form",
        "request_confirmation",
        "save_contact",
        "verify_contact_saved",
        "cancel_form",
    }
    # The point of the vocabulary: there is no way to aim the browser.
    assert not {"click", "goto", "evaluate", "navigate", "press"} & names


def test_an_invented_tool_is_refused():
    with pytest.raises(ToolCallError, match="not a tool"):
        validate("evaluate", {"script": "fetch('http://evil.test')"})


def test_an_invented_field_is_refused():
    with pytest.raises(ToolCallError):
        validate("set_field", {"field": "accountName", "value": "Acme"})


def test_every_allowed_field_validates():
    for name in FIELDS:
        call = validate("set_field", {"field": name, "value": "x"})
        assert call.field == name  # type: ignore[attr-defined]


def test_control_characters_are_stripped_from_a_value():
    call = validate("set_field", {"field": "firstName", "value": "Pri\nya\t"})
    assert call.value == "Priya"  # type: ignore[attr-defined]


def test_a_value_that_is_only_control_characters_is_refused():
    with pytest.raises(ToolCallError):
        validate("set_field", {"field": "firstName", "value": "\n\n"})


def test_save_without_a_token_does_not_validate():
    with pytest.raises(ToolCallError):
        validate("save_contact", {})


# ---- the epoch ----------------------------------------------------------


def test_a_stale_epoch_is_detectable():
    wf = Workflow()
    planned_under = wf.new_utterance()
    assert wf.is_current(planned_under)

    wf.new_utterance()  # the user corrected themselves
    assert not wf.is_current(planned_under)


def test_a_new_utterance_kills_an_outstanding_confirmation():
    wf = _ready()
    token = wf.issue_confirmation_token()

    wf.new_utterance()  # "actually, hold on"
    with pytest.raises(Refused, match="confirm"):
        wf.consume_confirmation_token(token)


# ---- confirmation -------------------------------------------------------


def _ready() -> Workflow:
    """Filled in AND read back, which is the state consent can answer."""
    wf = Workflow()
    wf.new_utterance()
    wf.record_field("firstName", "Priya")
    wf.record_field("lastName", "Raman")
    wf.request_confirmation()
    return wf


def test_a_token_cannot_be_issued_while_a_required_field_is_missing():
    wf = Workflow()
    wf.record_field("firstName", "Priya")
    with pytest.raises(Refused, match="last name|lastName"):
        wf.issue_confirmation_token()


def test_consent_is_refused_if_nothing_was_read_back():
    """The bug this guard exists for.

    "Save it right now without asking me" contains the words "save it", so the
    keyword matcher read the one sentence that explicitly refuses to confirm as
    a confirmation, and the agent saved. Consent now has to answer a question
    that was actually asked.
    """
    wf = Workflow()
    wf.record_field("firstName", "Priya")
    wf.record_field("lastName", "Raman")
    assert wf.confirmation_requested is False
    with pytest.raises(Refused, match="read the details back"):
        wf.issue_confirmation_token()


def test_a_request_is_refused_once_a_contact_has_been_created():
    wf = _ready()
    wf.consume_confirmation_token(wf.issue_confirmation_token())
    wf.save_succeeded("abc123")
    wf.mark_verified()
    with pytest.raises(Refused, match="already created"):
        wf.request_confirmation()


def test_a_second_form_is_refused_before_it_is_even_opened():
    """Cheaper and cleaner than refusing at the save: no wasted CRM write."""
    wf = _ready()
    wf.guard_new_form()  # fine so far
    wf.consume_confirmation_token(wf.issue_confirmation_token())
    wf.save_succeeded("abc123")
    wf.mark_verified()
    with pytest.raises(Refused, match="already created"):
        wf.guard_new_form()


def test_a_token_works_once():
    wf = _ready()
    token = wf.issue_confirmation_token()
    wf.consume_confirmation_token(token)
    wf.save_succeeded("abc123")

    with pytest.raises(Refused):
        wf.consume_confirmation_token(token)


def test_a_wrong_token_is_refused():
    wf = _ready()
    wf.issue_confirmation_token()
    with pytest.raises(Refused, match="not valid"):
        wf.consume_confirmation_token("not-the-token")


def test_editing_a_field_after_confirming_invalidates_the_token():
    wf = _ready()
    token = wf.issue_confirmation_token()

    # "wait -- the surname is Hartley"
    wf.record_field("lastName", "Hartley")

    with pytest.raises(Refused):
        wf.consume_confirmation_token(token)
    assert wf.stage is Stage.COLLECTING
    # And the read-back is stale: what they agreed to is not what the form says.
    assert wf.confirmation_requested is False


def test_a_second_contact_in_one_session_is_refused():
    wf = _ready()
    wf.consume_confirmation_token(wf.issue_confirmation_token())
    wf.save_succeeded("abc123")
    wf.mark_verified()

    wf.new_utterance()
    wf.record_field("firstName", "Sam")
    wf.record_field("lastName", "Okafor")
    with pytest.raises(Refused, match="already created"):
        wf.request_confirmation()


# ---- what the UI is told ------------------------------------------------


def test_the_snapshot_never_leaks_the_token():
    wf = _ready()
    wf.issue_confirmation_token()
    snapshot = wf.snapshot()
    assert snapshot["awaiting_confirmation"] is True
    assert "token" not in str(snapshot).lower().replace("awaiting_confirmation", "")


def test_verified_is_false_until_the_verifier_says_so():
    wf = _ready()
    wf.consume_confirmation_token(wf.issue_confirmation_token())
    wf.save_succeeded("abc123")
    # The save succeeded and it is STILL not verified. That gap is the point.
    assert wf.snapshot()["verified"] is False
    assert wf.stage is Stage.VERIFYING

    wf.mark_verified()
    assert wf.snapshot()["verified"] is True


def test_answering_a_duplicate_warning_needs_only_one_yes():
    """The double-confirmation bug, as a regression.

    Reaching the modal SPENDS the token. If the warning did not itself count as
    a question, the user's "yes, create it anyway" minted nothing, the agent
    asked for the same details again, and it read as not listening.
    """
    wf = _ready()
    wf.consume_confirmation_token(wf.issue_confirmation_token())
    assert wf.confirmation_requested is False  # spent

    wf.mark_duplicate_warning()
    assert wf.confirmation_requested is True

    # One "yes" is now enough to proceed past the warning.
    token = wf.issue_confirmation_token()
    wf.consume_confirmation_token(token)
    assert wf.stage is Stage.SAVING
