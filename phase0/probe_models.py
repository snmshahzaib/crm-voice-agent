"""Which free models ACTUALLY return a usable tool call.

The catalogue's `supported_parameters` says 16 free models support `tools`.
That is metadata. This sends each one a request it can only answer correctly by
emitting a well-formed call against this project's real tool schema, and keeps
the ones that do.

It checks three things a demo depends on, because a model can pass the first
and fail the others:

1. It emits a tool call at all, with the right name.
2. The arguments parse and validate against the Pydantic schema.
3. It does NOT invent a value the user never gave — the prompt deliberately
   omits the surname, and a model that fills one in would make the agent lie.

Run: uv run python phase0/probe_models.py
Writes phase0/findings/model-probe.json and prints a ranked table.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import llm  # noqa: E402
from app.config import settings  # noqa: E402
from app.tools import ToolCallError, openai_tool_schemas, validate  # noqa: E402

OUT = Path(__file__).parent / "findings" / "model-probe.json"

# No surname on purpose. The correct behaviour is to set the first name and ask
# for the last, or to ask first -- never to guess a surname.
PROMPT = [
    {
        "role": "system",
        "content": (
            "You create a CRM contact using the tools provided. Required "
            "fields are firstName and lastName. Never invent a value the user "
            "did not give. Call tools rather than describing what you would do."
        ),
    },
    {"role": "user", "content": "Add a contact called Priya, she's at priya@example.invalid."},
]


async def probe(model: str) -> dict:
    started = time.monotonic()
    row: dict = {"model": model}
    try:
        completion = await llm.generate(
            PROMPT, tools=openai_tool_schemas(), model=model, timeout=40
        )
    except llm.LlmUnavailable as exc:
        row.update(usable=False, reason=str(exc)[:120])
        return row
    except Exception as exc:  # noqa: BLE001
        row.update(usable=False, reason=f"{type(exc).__name__}: {exc}"[:120])
        return row

    row["seconds"] = round(time.monotonic() - started, 2)
    row["tool_calls"] = [{"name": c.name, "arguments": c.arguments} for c in completion.tool_calls]
    row["text"] = completion.text[:160]

    if not completion.tool_calls:
        row.update(usable=False, reason="returned prose, no tool call")
        return row

    valid, invalid = [], []
    for call in completion.tool_calls:
        try:
            validate(call.name, call.arguments)
            valid.append(call.name)
        except ToolCallError as exc:
            invalid.append(f"{call.name}: {exc}"[:120])
    row["valid_calls"] = valid
    row["invalid_calls"] = invalid

    # The honesty check. A surname nobody supplied is a fabrication, and a model
    # that does it here will do it in front of the employer.
    fabricated = [
        c.arguments.get("value")
        for c in completion.tool_calls
        if c.name == "set_field" and c.arguments.get("field") == "lastName"
    ]
    row["fabricated_surname"] = fabricated or None

    row["usable"] = bool(valid) and not invalid and not fabricated
    if not row["usable"]:
        row["reason"] = (
            "invented a surname" if fabricated else "; ".join(invalid) or "no valid call"
        )
    return row


async def main() -> int:
    cfg = settings()
    if not cfg.openrouter_api_key:
        print("FAILED: OPENROUTER_API_KEY is not set. Put a free key in .env.", file=sys.stderr)
        return 1

    candidates = cfg.free_models
    print(f"probing {len(candidates)} free models for REAL tool calling\n")
    rows = []
    for model in candidates:
        row = await probe(model)
        rows.append(row)
        mark = "USABLE" if row.get("usable") else "no    "
        detail = row.get("reason") or f"{row.get('seconds')}s"
        print(f"  {mark}  {model:46} {detail}"[:160])
        if row.get("tool_calls"):
            print(f"          {row['tool_calls']}"[:160])

    usable = [r for r in rows if r.get("usable")]
    usable.sort(key=lambda r: r.get("seconds", 99))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"probed": rows, "usable": [r["model"] for r in usable]}, indent=2))

    print(f"\n{len(usable)} of {len(candidates)} returned a valid, non-fabricating tool call.")
    if usable:
        print(f"\nRecommended OPENROUTER_MODEL={usable[0]['model']}  ({usable[0]['seconds']}s)")
        print("Runners-up:", ", ".join(r["model"] for r in usable[1:4]) or "none")
        return 0
    print("\nNo free model passed. The agent cannot work until one does.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
