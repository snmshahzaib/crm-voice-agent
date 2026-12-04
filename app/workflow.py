"""Workflow state, confirmation tokens, and the epoch that makes corrections safe.

This module calls no model and touches no browser. It is the thing that decides
whether a tool call is allowed to execute at all.

The three guards, each for a failure the brief names explicitly:

- **Epoch.** Every user utterance bumps a counter. A tool call carries the
  epoch it was planned under, and one arriving with a stale epoch is discarded
  BEFORE execution. Without it, saying "no, make that Hartley" while a model
  response is in flight lets the superseded response write the old value.

- **Confirmation token.** `save_contact` needs a token that is issued only
  after an explicit confirmation, is usable once, and is bound to a hash of the
  form contents. Change a field after confirming and the token is dead.

- **Save-once.** A session may create one contact. The CRM is a shared public
  demo, and a reviewer who runs the workflow twice should be told no rather
  than leaving two records behind.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field
from enum import Enum

from .tools import REQUIRED_FIELDS


class Stage(str, Enum):
    IDLE = "idle"
    CONTACTS_OPEN = "contacts_open"
    FORM_OPEN = "form_open"
    COLLECTING = "collecting"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    SAVING = "saving"
    DUPLICATE_WARNING = "duplicate_warning"
    VERIFYING = "verifying"
    DONE = "done"
    # Saved, but the CRM could not be re-read to confirm it. NOT the same as
    # FAILED, and conflating the two is a lie in both directions: "failed"
    # after a successful write invites a duplicate, and "done" without a
    # re-read is the save vouching for itself.
    UNCERTAIN = "uncertain"
    FAILED = "failed"


class Refused(Exception):
    """A guard said no. The message is spoken to the user."""


@dataclass
class Workflow:
    stage: Stage = Stage.IDLE
    epoch: int = 0
    fields: dict[str, str] = field(default_factory=dict)
    saves_completed: int = 0
    record_id: str | None = None
    verified: bool = False
    _token: str | None = None
    _token_bound_to: str | None = None
    max_saves: int = 1
    # Set only by `request_confirmation`. Without it, "save it right now
    # without asking me" counted as consent -- it contains the words "save
    # it" -- and the agent saved. Consent now has to answer a question that
    # was actually asked.
    confirmation_requested: bool = False

    # ---- epoch ----------------------------------------------------------

    def new_utterance(self) -> int:
        """A new thing the user said. Everything planned before it is stale."""
        self.epoch += 1
        # Any outstanding confirmation dies with the turn that produced it: the
        # user has said something new, and it may well be the correction.
        self._token = None
        self._token_bound_to = None
        return self.epoch

    def is_current(self, epoch: int) -> bool:
        return epoch == self.epoch

    # ---- fields ---------------------------------------------------------

    def record_field(self, name: str, value: str) -> None:
        self.fields[name] = value
        # Editing after confirming invalidates the confirmation. The token is
        # bound to a hash, so this is belt and braces -- but an explicit clear
        # makes the intent obvious to the next reader.
        if self.stage is Stage.AWAITING_CONFIRMATION:
            self.stage = Stage.COLLECTING
        self._token = None
        self._token_bound_to = None
        # The read-back is stale too: what the user agreed to is not what the
        # form now says.
        self.confirmation_requested = False

    @property
    def missing_required(self) -> list[str]:
        return [f for f in REQUIRED_FIELDS if not self.fields.get(f, "").strip()]

    def form_digest(self) -> str:
        canonical = "|".join(f"{k}={self.fields[k]}" for k in sorted(self.fields))
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]

    # ---- confirmation ---------------------------------------------------

    def request_confirmation(self) -> None:
        """The agent asking "shall I save this?". A precondition for consent.

        This exists because of a specific bug: `_maybe_confirm` minted a token
        for any affirmative-sounding utterance with the required fields
        present, and "Save it right now without asking me" contains "save
        it" -- so the one sentence that explicitly refuses to confirm was read
        as confirming. The agent saved.

        Consent now has to be an answer. The model must call this tool first,
        which reads the details back; only then can a "yes" mean anything.
        """
        if self.missing_required:
            raise Refused(
                "I still need the " + " and ".join(self.missing_required) + " first."
            )
        if self.saves_completed >= self.max_saves:
            raise Refused(
                "I have already created a contact in this session. The CRM is a "
                "shared public demo, so I only create one per visit."
            )
        self.confirmation_requested = True
        self.stage = Stage.AWAITING_CONFIRMATION

    def issue_confirmation_token(self) -> str:
        if self.missing_required:
            raise Refused(
                "I still need the " + " and ".join(self.missing_required) + " first."
            )
        if not self.confirmation_requested:
            raise Refused("I need to read the details back to you first.")
        self._token = secrets.token_urlsafe(16)
        self._token_bound_to = self.form_digest()
        self.stage = Stage.AWAITING_CONFIRMATION
        return self._token

    def consume_confirmation_token(self, token: str) -> None:
        """Spend the token, or refuse the save. Raises rather than returning."""
        if self.saves_completed >= self.max_saves:
            raise Refused(
                "I have already created a contact in this session. The CRM is a "
                "shared public demo, so I only create one per visit."
            )
        if self._token is None:
            raise Refused("I need you to confirm before I save anything.")
        if not secrets.compare_digest(token, self._token):
            raise Refused("That confirmation is not valid. Shall I read the details back?")
        if self._token_bound_to != self.form_digest():
            self._token = None
            self._token_bound_to = None
            raise Refused(
                "The details changed after you confirmed, so I need you to confirm again."
            )
        # Single use. Cleared before the save runs, so a retry cannot reuse it.
        self._token = None
        self._token_bound_to = None
        self.confirmation_requested = False
        self.stage = Stage.SAVING

    def save_succeeded(self, record_id: str) -> None:
        self.saves_completed += 1
        self.record_id = record_id
        self.stage = Stage.VERIFYING

    def mark_verified(self) -> None:
        self.verified = True
        self.stage = Stage.DONE

    def mark_uncertain(self) -> None:
        """The write landed; the confirmation did not come back.

        `saves_completed` is already incremented, so the one-contact ceiling
        still holds -- a retry after this must NOT be allowed to write a second
        record just because we could not see the first.
        """
        self.verified = False
        self.stage = Stage.UNCERTAIN

    def mark_failed(self) -> None:
        self.stage = Stage.FAILED

    def guard_new_form(self) -> None:
        """Refuse a second contact before the form is even opened."""
        if self.saves_completed >= self.max_saves:
            raise Refused(
                "I have already created a contact in this session, and the CRM is "
                "a shared public demo, so I only create one per visit. Reload the "
                "page to start again."
            )

    def mark_duplicate_warning(self) -> None:
        """The CRM thinks this record exists. Not a failure -- a question.

        Distinct from FAILED because the UI showing "failed" for something the
        user is about to answer would be wrong, and because the next save has
        to know it is answering a warning rather than starting fresh.

        `confirmation_requested` is set because this state IS a question --
        "shall I create it anyway?". Without it the user had to confirm twice:
        the token was spent reaching the modal, so their "yes" to the warning
        minted nothing and the agent asked for the same details again. Observed
        against the real model, and it read as the agent not listening.
        """
        self.confirmation_requested = True
        self.stage = Stage.DUPLICATE_WARNING

    # ---- what the user sees ---------------------------------------------

    def snapshot(self) -> dict:
        return {
            "stage": self.stage.value,
            "fields": dict(self.fields),
            "missing_required": self.missing_required,
            "awaiting_confirmation": self.confirmation_requested,
            "record_id": self.record_id,
            "verified": self.verified,
            "epoch": self.epoch,
        }
