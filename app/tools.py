"""The agent's entire vocabulary for touching a browser.

Eight tools. No `click(selector)`, no `evaluate(js)`, no `goto(url)`. That is
the central security decision of this project: page content is untrusted, and a
tool vocabulary the model can aim anywhere turns a CRM record's description
field into a way to drive the browser. Every argument is validated here before
anything reaches Playwright.

`FIELDS` is the whole set of things that can be written, mapped to the locators
Phase 0 measured against the live demo. A field the model invents is rejected
by name.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# The fields, and the locators Phase 0 proved
# ---------------------------------------------------------------------------
#
# The inputs CARRY `data-name` themselves; the surrounding cells also use it.
# So `[data-name='firstName'] input` matches NOTHING and
# `input[data-name='firstName']` matches. Two probe runs were lost to that.

FIELDS: dict[str, dict[str, str]] = {
    "firstName": {"locator": "input[data-name='firstName']", "label": "first name"},
    "lastName": {"locator": "input[data-name='lastName']", "label": "last name"},
    "emailAddress": {
        "locator": ".cell[data-name='emailAddress'] input[type='email']",
        "label": "email address",
    },
    # The phone cell holds TWO inputs and the first one is not the field.
    # `nth=0` accepted a value and read back empty -- EspoCRM's phone widget
    # keeps a bare input alongside the real one, and the real one is the one
    # carrying `.phone-number`. Targeting the class rather than the position
    # also survives the widget adding another row.
    "phoneNumber": {
        "locator": ".cell[data-name='phoneNumber'] input.phone-number",
        "label": "phone number",
    },
    "addressCity": {"locator": "input[data-name='addressCity']", "label": "city"},
    "addressState": {"locator": "input[data-name='addressState']", "label": "state"},
    "addressCountry": {"locator": "input[data-name='addressCountry']", "label": "country"},
    "description": {"locator": "textarea[data-name='description']", "label": "description"},
}

FieldName = Literal[
    "firstName",
    "lastName",
    "emailAddress",
    "phoneNumber",
    "addressCity",
    "addressState",
    "addressCountry",
    "description",
]

REQUIRED_FIELDS = ("firstName", "lastName")


class SetField(BaseModel):
    """Type a value into one named field."""

    field: FieldName
    value: str = Field(min_length=1, max_length=200)

    @field_validator("value")
    @classmethod
    def no_control_characters(cls, v: str) -> str:
        # A value is typed into a browser. Newlines and control characters in a
        # single-line input are at best confusing and at worst a way to trigger
        # something the UI does on Enter.
        cleaned = "".join(ch for ch in v if ch == " " or ch.isprintable())
        if not cleaned.strip():
            raise ValueError("value is empty after removing control characters")
        return cleaned.strip()


class SaveContact(BaseModel):
    """Press Save. Requires a token issued only after a spoken confirmation."""

    confirmation_token: str = Field(min_length=8, max_length=80)


class NoArgs(BaseModel):
    pass


# name -> (argument model, human description for the model's tool list)
TOOLS: dict[str, tuple[type[BaseModel], str]] = {
    "navigate_to_contacts": (
        NoArgs,
        "Open the Contacts list in the CRM. Do this before creating anything.",
    ),
    "open_create_form": (
        NoArgs,
        "Open the blank 'Create Contact' form. Must be on the Contacts list first.",
    ),
    "set_field": (
        SetField,
        "Type a value into one field of the open create form. "
        f"Allowed fields: {', '.join(FIELDS)}.",
    ),
    "read_form": (
        NoArgs,
        "Read back the current values of the open form, to check what is filled in.",
    ),
    "request_confirmation": (
        NoArgs,
        "Read the collected details back to the user and ask them to confirm. "
        "You MUST call this before save_contact, and you only receive a "
        "confirmation_token after the user then agrees.",
    ),
    "save_contact": (
        SaveContact,
        "Press Save. Only call this after the user has explicitly confirmed, "
        "using the confirmation_token you were given.",
    ),
    "verify_contact_saved": (
        NoArgs,
        "Independently confirm the contact exists by searching the Contacts "
        "list. This is the ONLY way to know a save worked.",
    ),
    "cancel_form": (NoArgs, "Discard the form without saving."),
}


def openai_tool_schemas() -> list[dict]:
    """The tool list in the shape OpenRouter's chat-completions API expects."""
    out = []
    for name, (model, description) in TOOLS.items():
        schema = model.model_json_schema()
        schema.pop("title", None)
        out.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": schema,
                },
            }
        )
    return out


class ToolCallError(Exception):
    """A tool call that must not execute. The message is shown to the user."""


def validate(name: str, raw_args: dict) -> BaseModel:
    """Validate a tool call, or refuse it.

    Refusal is the common case in a hostile or confused situation, so it raises
    a type the caller is forced to handle rather than returning None.
    """
    entry = TOOLS.get(name)
    if entry is None:
        raise ToolCallError(f"{name!r} is not a tool I have. Available: {', '.join(TOOLS)}")
    model, _ = entry
    try:
        return model.model_validate(raw_args or {})
    except Exception as exc:  # pydantic's message is the useful part
        raise ToolCallError(f"{name} was called with invalid arguments: {exc}") from exc
