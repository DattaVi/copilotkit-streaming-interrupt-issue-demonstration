"""A2A push-notification receiver.

Two routes per supervisor thread / remote agent:

  GET  /a2a-notify/{sup_thread_id}/{agent_name}    validation-token handshake
  POST /a2a-notify/{sup_thread_id}/{agent_name}    actual notifications

What we do on POST:
  1. Parse the body — A2A Task / TaskStatusUpdateEvent / TaskArtifactUpdateEvent.
  2. Update `a2a_remote_contexts[agent_name]` for that supervisor thread via
     `supervisor_graph.aupdate_state(...)`.
  3. If the status is INTERESTING (terminal or `input_required`), inject a
     HumanMessage describing the event into the supervisor's state AND fire a
     fresh supervisor run on that thread so the supervisor LLM processes the
     update. The response lands in checkpoints; the user sees it the next time
     they interact with that thread.

Mirrors the upstream listener at
~/Desktop/a2a-samples/samples/python/hosts/cli/push_notification_listener.py
but adapted to FastAPI (no separate thread; we already serve async).

The receiver needs an in-process handle to the compiled supervisor graph for
`aupdate_state` + `ainvoke`. The factory `make_a2a_notify_router(graph)`
takes it directly so we don't need a module-level setter.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, Response
from langchain_core.messages import HumanMessage

logger = logging.getLogger(__name__)


# Statuses that warrant injecting a message + initiating a supervisor run.
# Non-terminal "working"/"submitted" updates only update state cache (too noisy
# to surface to the user as chat messages).
_NOTEWORTHY_STATUSES: frozenset[str] = frozenset({
    "completed",
    "failed",
    "canceled",
    "input_required",
})

# Statuses that mean "the task is done — don't carry task_id forward."
# Same set we use on the send side. Kept in sync.
_TERMINAL_TASK_STATUSES: frozenset[str] = frozenset({
    "completed",
    "canceled",
    "failed",
    "unknown",
})


# ──────────────────────────────────────────────────────────────────────────────
#  Body parsing — pull what we need out of a Task / StatusUpdate / ArtifactUpdate
# ──────────────────────────────────────────────────────────────────────────────

def _parse_notification(body: dict) -> dict:
    """Parse an A2A push-notification body into our normalised form.

    Observed wire shape (from a2a-sdk BasePushNotificationSender — captured
    from a running Currency Agent on 2026-05-13):

        {
          "kind": "task",                                # always "task" — full snapshot
          "id": "<task_id>",                             # not taskId / task_id
          "contextId": "<context_id>",                   # camelCase
          "status": {
            "state": "submitted|working|input-required|completed|failed|canceled",
            "message"?: { "parts": [{"kind":"text","text":"..."}], ... },
            "timestamp"?: "..."
          },
          "artifacts"?: [{
            "artifactId": "...", "name": "...",
            "parts": [{"kind":"text","text":"..."}]
          }],
          "history"?: [ ... ]                            # transcript so far (not used)
        }

    Note: status.state uses HYPHENS ("input-required"). Our _NOTEWORTHY_STATUSES
    uses UNDERSCORES (python enum convention). We normalise here so the
    downstream membership check works uniformly.

    Returns:
      {
        "kind":       str,           # "task" for these payloads
        "task_id":    str | None,
        "context_id": str | None,
        "status":     str | None,    # normalised (hyphens → underscores)
        "text":       str            # status.message text + every artifact text, joined
      }
    """
    kind = (body.get("kind") or "").lower() or "unknown"

    # Field names: cover camelCase (observed wire format), `id` (Task's own id),
    # and snake_case (defensive — some older serialisers).
    task_id = (
        body.get("id")
        or body.get("taskId")
        or body.get("task_id")
    )
    context_id = body.get("contextId") or body.get("context_id")

    raw_state = (body.get("status") or {}).get("state")
    status = (raw_state or "").lower().replace("-", "_") or None

    # status.message.parts → text
    status_msg = ((body.get("status") or {}).get("message") or {})
    pieces: list[str] = []
    msg_text = _flatten_parts(status_msg.get("parts") or [])
    if msg_text:
        pieces.append(msg_text)

    # artifacts[*].parts → text (concatenated)
    for art in body.get("artifacts") or []:
        art_text = _flatten_parts(art.get("parts") or [])
        if art_text:
            pieces.append(art_text)

    # Singular `artifact` (defensive for artifact-update-only payloads, if any
    # remote ever sends them).
    art = body.get("artifact")
    if isinstance(art, dict):
        extra = _flatten_parts(art.get("parts") or [])
        if extra:
            pieces.append(extra)

    text = "\n".join(pieces)

    return {
        "kind": kind,
        "task_id": task_id,
        "context_id": context_id,
        "status": status,
        "text": text,
    }


def _flatten_parts(parts: list[dict]) -> str:
    """Flatten an A2A Part[] dict array into one text blob.

    Observed wire shape is the flat form `{"kind":"text","text":"..."}`. The
    `{"root": {...}}` form below is defensive — some Pydantic dumps produce
    it depending on how the model is serialised.
    """
    out: list[str] = []
    for p in parts:
        # Flat form (observed): {"kind":"text","text":"..."}
        if p.get("kind") == "text" and p.get("text"):
            out.append(p["text"])
            continue
        if p.get("kind") == "data":
            try:
                out.append(json.dumps(p.get("data"), default=str))
            except Exception:
                out.append("[unrenderable data part]")
            continue
        if p.get("kind") == "file":
            out.append("[non-text file part omitted]")
            continue

        # Nested {"root": {...}} form (defensive)
        root = p.get("root")
        if isinstance(root, dict):
            if root.get("kind") == "text" and root.get("text"):
                out.append(root["text"])
            elif root.get("kind") == "data":
                try:
                    out.append(json.dumps(root.get("data"), default=str))
                except Exception:
                    out.append("[unrenderable data part]")
            elif root.get("kind") == "file":
                out.append("[non-text file part omitted]")
            continue

        # Bare {text: ...} form (very defensive)
        if p.get("text"):
            out.append(p["text"])
    return "\n".join(out)


# ──────────────────────────────────────────────────────────────────────────────
#  Router factory
# ──────────────────────────────────────────────────────────────────────────────

def make_a2a_notify_router(supervisor_graph: Any) -> APIRouter:
    """Build the FastAPI router for receiving A2A push notifications.

    Args:
      supervisor_graph: the compiled supervisor graph (used to mutate
        supervisor checkpoint state + initiate a follow-up run).
    """
    router = APIRouter(tags=["a2a-notify"])

    @router.get("/a2a-notify/{sup_thread_id}/{agent_name}")
    async def validation(
        sup_thread_id: str,
        agent_name: str,
        request: Request,
    ) -> Response:
        """Validation-token echo for remotes that handshake before trusting us."""
        token = request.query_params.get("validationToken")
        logger.info(
            f"[A2A:NOTIFY] GET validation sup={sup_thread_id[:8]} "
            f"agent='{agent_name}' token_present={bool(token)}"
        )
        if not token:
            return PlainTextResponse("missing validationToken", status_code=400)
        return PlainTextResponse(content=token, status_code=200)

    @router.post("/a2a-notify/{sup_thread_id}/{agent_name}")
    async def notify(
        sup_thread_id: str,
        agent_name: str,
        request: Request,
    ) -> Response:
        body = await request.json()
        parsed = _parse_notification(body)
        short_task = (parsed["task_id"] or "-")[:8]
        short_ctx = (parsed["context_id"] or "-")[:8]
        status = parsed["status"] or "?"

        logger.info(
            f"[A2A:NOTIFY] ◀ POST sup={sup_thread_id[:8]} agent='{agent_name}' "
            f"kind={parsed['kind']} task={short_task} ctx={short_ctx} "
            f"status={status} text_len={len(parsed['text'])}"
        )

        # Helpful diagnostic if the parser ever can't classify a body —
        # dump the raw payload so we can fix the parser next iteration.
        if parsed["status"] is None or parsed["task_id"] is None:
            logger.warning(
                f"[A2A:NOTIFY]   unclassified or partial body — "
                f"keys={list(body.keys())} "
                f"raw={json.dumps(body, default=str)[:600]}"
            )

        # ─── 1. Update a2a_remote_contexts row for this remote ────────────────
        try:
            new_ctx = {
                "task_id": parsed["task_id"],
                "context_id": parsed["context_id"],
                "last_status": status,
                "updated_at": _now_iso(),
                "agent_name": agent_name,
                "source": "push-notification",
            }
            await supervisor_graph.aupdate_state(
                config={"configurable": {"thread_id": sup_thread_id}},
                values={"a2a_remote_contexts": {agent_name: new_ctx}},
            )
            logger.info(
                f"[A2A:NOTIFY]   state updated: {agent_name} → "
                f"task={short_task} status={status}"
            )
        except Exception:
            logger.warning(
                f"[A2A:NOTIFY]   ✗ failed to update state for sup={sup_thread_id[:8]}",
                exc_info=True,
            )
            # Still return 200 — don't make the remote retry the whole event
            # just because our local state write hiccuped.

        # ─── 2. Initiate a supervisor run for noteworthy statuses ─────────────
        if status in _NOTEWORTHY_STATUSES:
            text_preview = parsed["text"][:200] if parsed["text"] else "(no text)"
            notification_msg = (
                f"[Remote agent '{agent_name}' task {short_task} "
                f"reached status={status}]\n"
                f"{parsed['text'] or '(no message body)'}"
            )
            logger.info(
                f"[A2A:NOTIFY]   noteworthy status — initiating supervisor run "
                f"with injected message (preview={text_preview[:120]!r})"
            )

            # Fire-and-forget — return 200 to the remote ASAP. The supervisor
            # run writes its response into checkpoints; user sees it on next
            # interaction with this thread (e.g. fresh /copilotkit message).
            async def _run_supervisor() -> None:
                try:
                    await supervisor_graph.ainvoke(
                        {"messages": [HumanMessage(content=notification_msg)]},
                        config={"configurable": {"thread_id": sup_thread_id}},
                    )
                    logger.info(
                        f"[A2A:NOTIFY]   ✓ supervisor run finished for "
                        f"sup={sup_thread_id[:8]}"
                    )
                except Exception:
                    logger.exception(
                        f"[A2A:NOTIFY]   ✗ supervisor run failed for "
                        f"sup={sup_thread_id[:8]}"
                    )

            asyncio.create_task(_run_supervisor())
        else:
            logger.info(
                f"[A2A:NOTIFY]   status={status!r} not noteworthy — state "
                f"updated only, no supervisor run"
            )

        return Response(status_code=200)

    logger.info(
        "[A2A:NOTIFY] mounted receiver at "
        "GET|POST /a2a-notify/{sup_thread_id}/{agent_name}"
    )
    return router


# ──────────────────────────────────────────────────────────────────────────────
#  helpers
# ──────────────────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    from datetime import UTC, datetime
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
