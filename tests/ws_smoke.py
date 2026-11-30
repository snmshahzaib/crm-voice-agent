"""End-to-end smoke test against the RUNNING container.

Proves the three things only the full stack can show: the socket opens and
reports its state, the live view produces real JPEG frames of the CRM, and a
missing model is reported honestly rather than faked.

Run: uv run python tests/ws_smoke.py            (container must be up)
"""
import asyncio, json, sys
import httpx

async def main() -> int:
    import websockets  # provided by uvicorn[standard]
    base = "http://127.0.0.1:8080"

    async with httpx.AsyncClient() as client:
        health = (await client.get(f"{base}/healthz")).json()
    print("healthz:", health)

    frames, events = 0, []
    first_frame_bytes = b""
    async with websockets.connect("ws://127.0.0.1:8080/ws", max_size=8_000_000) as ws:
        # Collect for long enough to see login finish and frames arrive.
        deadline = asyncio.get_event_loop().time() + 45
        asked = False
        while asyncio.get_event_loop().time() < deadline:
            try:
                message = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                continue
            if isinstance(message, bytes):
                frames += 1
                if not first_frame_bytes:
                    first_frame_bytes = message
                continue
            event = json.loads(message)
            events.append(event)
            print("  <-", json.dumps(event)[:140])
            if event.get("type") == "action_end" and event.get("tool") == "login" and not asked:
                asked = True
                await ws.send(json.dumps({"type": "utterance", "text": "add a contact called Priya Raman"}))
            if event.get("type") in {"turn_end", "error"} and asked:
                break

    kinds = [e["type"] for e in events]
    is_jpeg = first_frame_bytes[:3] == b"\xff\xd8\xff"
    print(f"\nframes: {frames}  first frame: {len(first_frame_bytes)} bytes  jpeg={is_jpeg}")
    print("event kinds:", kinds)

    problems = []
    if "ready" not in kinds:
        problems.append("no ready event")
    login = next((e for e in events if e.get("tool") == "login"), None)
    if not login or not login.get("ok"):
        problems.append(f"login did not succeed: {login}")
    if frames < 3:
        problems.append(f"only {frames} frames arrived")
    if not is_jpeg:
        problems.append("frames are not JPEG")
    # With no key, the agent must SAY so. A silent success would be the lie.
    if not health["model_configured"]:
        said = " ".join(e.get("text", "") for e in events if e["type"] in {"say", "error"})
        if "could not reach the model" not in said.lower() and "openrouter_api_key" not in said.lower():
            problems.append(f"no honest model failure reported; said: {said[:200]!r}")

    if problems:
        print("\nFAILED:")
        for p in problems:
            print("  -", p)
        return 1
    print("\nPASSED: socket, live frames and the honest no-model path all work.")
    return 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
