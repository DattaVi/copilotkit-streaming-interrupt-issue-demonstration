"""A2A client for the FinOps supervisor mounted at http://localhost:8000/a2a/.

Demonstrates all three A2A methods:
  1. message/send    — non-streaming, get full response in one shot
  2. message/stream  — Server-Sent Events, receive partial results live
  3. tasks/get       — fetch state + artifacts of a previously-created task

Usage:
    cd poc-chat-app/backend
    source .venv/bin/activate
    python -m agent.a2a_client                                      # default prompt
    python -m agent.a2a_client "Explain AWS Savings Plans"          # send method
    python -m agent.a2a_client --stream "Compare EC2 vs Fargate"    # stream method
    python -m agent.a2a_client --task-get <task_id>                 # fetch a task
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid

import httpx

A2A_URL = os.environ.get("A2A_URL", "http://localhost:8000/a2a/")


# ── helpers ───────────────────────────────────────────────────────────────────

def _text_from_parts(parts):
    for part in parts or []:
        if part.get("kind") == "text" and part.get("text"):
            return part["text"]
    return None


def extract_text(response: dict) -> str:
    """Best-effort text extraction from an A2A result (Task or Message)."""
    res = response.get("result", {})
    if res.get("kind") == "message":
        t = _text_from_parts(res.get("parts"))
        if t:
            return t
    for art in res.get("artifacts") or []:
        t = _text_from_parts(art.get("parts"))
        if t:
            return t
    msg = (res.get("status") or {}).get("message") or {}
    t = _text_from_parts(msg.get("parts"))
    if t:
        return t
    for m in reversed(res.get("history") or []):
        if m.get("role") == "agent":
            t = _text_from_parts(m.get("parts"))
            if t:
                return t
    return "(no text found)"


# ── 1. message/send ───────────────────────────────────────────────────────────

async def send(prompt: str) -> None:
    print("=" * 70)
    print("1. message/send — non-streaming")
    print("=" * 70)

    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "message/send",
        "params": {
            "message": {
                "role": "user",
                "parts": [{"kind": "text", "text": prompt}],
                "messageId": str(uuid.uuid4()),
            }
        },
    }

    print(f"→ POST {A2A_URL}")
    print(f"→ prompt: {prompt}\n")

    async with httpx.AsyncClient(timeout=300.0) as client:
        resp = await client.post(A2A_URL, json=payload, headers={"Accept": "application/json"})
        resp.raise_for_status()
        data = resp.json()

    if "error" in data:
        print(f"← ERROR: {json.dumps(data['error'], indent=2)}")
        return

    res = data.get("result", {})
    task_id = res.get("id") if res.get("kind") == "task" else res.get("taskId")

    print(f"← kind:       {res.get('kind')}")
    print(f"← task_id:    {task_id}")
    print(f"← context_id: {res.get('contextId')}")
    print(f"\n← response:\n{extract_text(data)}")


# ── 2. message/stream ─────────────────────────────────────────────────────────

async def stream(prompt: str) -> None:
    print("=" * 70)
    print("2. message/stream — SSE")
    print("=" * 70)

    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "message/stream",
        "params": {
            "message": {
                "role": "user",
                "parts": [{"kind": "text", "text": prompt}],
                "messageId": str(uuid.uuid4()),
            }
        },
    }

    print(f"→ POST {A2A_URL} (SSE)")
    print(f"→ prompt: {prompt}\n")

    async with httpx.AsyncClient(timeout=300.0) as client:
        async with client.stream(
            "POST",
            A2A_URL,
            json=payload,
            headers={"Accept": "text/event-stream"},
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[len("data:"):].strip()
                if not raw or raw == "[DONE]":
                    continue
                try:
                    evt = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                result = evt.get("result", {})
                kind = result.get("kind") or "unknown"

                if kind == "status-update":
                    state = (result.get("status") or {}).get("state")
                    msg = (result.get("status") or {}).get("message") or {}
                    text = _text_from_parts(msg.get("parts"))
                    print(f"  [status] {state}")
                    if text:
                        print(f"    {text[:200]}")

                elif kind == "artifact-update":
                    text = _text_from_parts((result.get("artifact") or {}).get("parts"))
                    if text:
                        print(f"  [artifact] {text[:200]}")

                elif kind == "task":
                    state = (result.get("status") or {}).get("state")
                    print(f"  [task] id={result.get('id')} state={state}")

                elif kind == "message":
                    text = _text_from_parts(result.get("parts"))
                    print(f"  [message] {text[:200] if text else ''}")

                else:
                    print(f"  [{kind}] {json.dumps(result)[:200]}")


# ── 3. tasks/get ──────────────────────────────────────────────────────────────

async def task_get(task_id: str, history_length: int | None = None) -> None:
    print("=" * 70)
    print(f"3. tasks/get — fetch task {task_id}")
    print("=" * 70)

    params: dict = {"id": task_id}
    if history_length is not None:
        params["historyLength"] = history_length

    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "tasks/get",
        "params": params,
    }

    print(f"→ POST {A2A_URL} (tasks/get)\n")

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(A2A_URL, json=payload, headers={"Accept": "application/json"})
        resp.raise_for_status()
        data = resp.json()

    if "error" in data:
        print(f"← ERROR: {json.dumps(data['error'], indent=2)}")
        return

    res = data.get("result", {})
    print(f"← kind:       {res.get('kind')}")
    print(f"← id:         {res.get('id')}")
    print(f"← context_id: {res.get('contextId')}")
    print(f"← state:      {(res.get('status') or {}).get('state')}")

    artifacts = res.get("artifacts") or []
    print(f"\n← artifacts:  {len(artifacts)}")
    for i, art in enumerate(artifacts):
        text = _text_from_parts(art.get("parts"))
        if text:
            snippet = text if len(text) <= 600 else text[:600] + "..."
            print(f"\n  [artifact {i}] name={art.get('name')}\n{snippet}")

    history = res.get("history") or []
    print(f"\n← history: {len(history)} messages")
    for i, m in enumerate(history):
        text = _text_from_parts(m.get("parts")) or ""
        snippet = text if len(text) <= 200 else text[:200] + "..."
        print(f"  [{i}] role={m.get('role'):<6} {snippet}")


# ── agent card discovery ──────────────────────────────────────────────────────

async def show_card() -> None:
    """Print the agent card from the well-known URL."""
    base = A2A_URL.rstrip("/")
    url = f"{base}/.well-known/agent-card.json"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        card = resp.json()
    print(f"Connected to: {card.get('name')}")
    print(f"Description:  {card.get('description')}")
    print(f"Skills:       {[s['name'] for s in card.get('skills', [])]}")
    print(f"Streaming:    {(card.get('capabilities') or {}).get('streaming')}")
    print("-" * 70)


# ── CLI ───────────────────────────────────────────────────────────────────────

async def main():
    args = sys.argv[1:]

    # Flags
    use_stream = "--stream" in args
    if use_stream:
        args.remove("--stream")
    task_get_id = None
    if "--task-get" in args:
        idx = args.index("--task-get")
        task_get_id = args[idx + 1] if idx + 1 < len(args) else None
        args = args[:idx] + args[idx + 2:]

    prompt = " ".join(args) if args else "Explain AWS Savings Plans in 3 sentences"

    await show_card()

    if task_get_id:
        await task_get(task_get_id)
    elif use_stream:
        await stream(prompt)
    else:
        await send(prompt)


if __name__ == "__main__":
    asyncio.run(main())
