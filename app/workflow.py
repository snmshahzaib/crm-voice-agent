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

    @property
    def missing_required(self) -> list[str]:
        return [f for f in REQUIRED_FIELDS if not self.fields.get(f, "").strip()]

    def form_digest(self) -> str:
        canonical = "|".join(f"{k}={self.fields[k]}" for k in sorted(self.fields))
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]

    # ---- confirmation ---------------------------------------------------

    def issue_confirmation_token(self) -> str:
        if self.missing_required:
            raise Refused(
                "I still need the " + " and ".join(self.missing_required) + " first."
            )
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
        self.stage = Stage.SAVING

    def save_succeeded(self, record_id: str) -> None:
        self.saves_completed += 1
        self.record_id = record_id
        self.stage = Stage.VERIFYING

    def mark_verified(self) -> None:
        self.verified = True
        self.stage = Stage.DONE

    def mark_failed(self) -> None:
        self.stage = Stage.FAILED

    def mark_duplicate_warning(self) -> None:
        """The CRM thinks this record exists. Not a failure -- a question.

        Distinct from FAILED because the UI showing "failed" for something the
        user is about to answer would be wrong, and because the next save has
        to know it is answering a warning rather than starting fresh.
        """
        self.stage = Stage.DUPLICATE_WARNING

    # ---- what the user sees ---------------------------------------------

    def snapshot(self) -> dict:
        return {
            "stage": self.stage.value,
            "fields": dict(self.fields),
            "missing_required": self.missing_required,
            "awaiting_confirmation": self._token is not None,
            "record_id": self.record_id,
            "verified": self.verified,
            "epoch": self.epoch,
        }
