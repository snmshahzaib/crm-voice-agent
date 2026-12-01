"""Which free models ACTUALLY return a usable tool call.

Advertised tool support is metadata. This sends each candidate a request it can
only answer correctly by emitting a well-formed call against this project's
real tool schema, and keeps the ones that do.

Covers every configured provider -- Groq, OpenRouter and Gemini -- because a
fallback that has not been watched working is not a fallback. Pass a provider
name to probe just one:

    uv run python phase0/probe_models.py groq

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


async def probe(provider: str, model: str) -> dict:
    started = time.monotonic()
    row: dict = {"provider": provider, "model": model}
    try:
        # `provider` and `model` pin the target, so the chain cannot let a
        # different model answer on this one's behalf -- which would record a
        # pass for a model that never ran.
        completion = await llm.generate(
            PROMPT, tools=openai_tool_schemas(), model=model, provider=provider, timeout=40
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


ENV_VAR = {"groq": "GROQ_MODEL", "openrouter": "OPENROUTER_MODEL", "gemini": "GEMINI_MODEL"}


async def main() -> int:
    cfg = settings()
    wanted = sys.argv[1:] or [n.strip() for n in cfg.provider_order.split(",")]

    plan: list[tuple[str, str]] = []
    skipped: list[str] = []
    for name in wanted:
        spec = cfg.provider(name)
        if not spec:
            print(f"unknown provider {name!r}", file=sys.stderr)
            return 2
        if not spec["key"]:
            skipped.append(name)
            continue
        plan.extend((name, m) for m in spec["allowlist"])

    for name in skipped:
        print(f"  skipping {name}: no API key set ({name.upper()}_API_KEY)")
    if not plan:
        print(
            "\nFAILED: no provider has a key. Set at least one of GROQ_API_KEY, "
            "OPENROUTER_API_KEY or GEMINI_API_KEY in .env.",
            file=sys.stderr,
        )
        return 1

    print(f"\nprobing {len(plan)} free model(s) for REAL tool calling\n")
    rows = []
    for name, model in plan:
        row = await probe(name, model)
        rows.append(row)
        mark = "USABLE" if row.get("usable") else "no    "
        detail = row.get("reason") or f"{row.get('seconds')}s"
        print(f"  {mark}  {name:11} {model:44} {detail}"[:170])
        if row.get("tool_calls"):
            print(f"              {row['tool_calls']}"[:170])

    usable = [r for r in rows if r.get("usable")]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(
        json.dumps(
            {"probed": rows, "usable": [f"{r['provider']}/{r['model']}" for r in usable]}, indent=2
        )
    )

    print(f"\n{len(usable)} of {len(plan)} returned a valid, non-fabricating tool call.")
    if not usable:
        print("\nNo free model passed. The agent cannot work until one does.", file=sys.stderr)
        return 1

    # Fastest per provider: the chain tries providers in order, so each one
    # wants its own best model rather than a single global winner.
    print("\nSet these in .env:")
    for name in wanted:
        best = sorted(
            (r for r in usable if r["provider"] == name), key=lambda r: r.get("seconds", 99)
        )
        if best:
            print(f"  {ENV_VAR[name]}={best[0]['model']}    # {best[0]['seconds']}s")
            others = ", ".join(r["model"] for r in best[1:3])
            if others:
                print(f"      runners-up: {others}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
