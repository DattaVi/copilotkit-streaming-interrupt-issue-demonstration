"""Thread history endpoint — direct postgres query against the checkpointer DB."""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request

from server.context import get_server_state
from server.title_generator import extract_first_user_message, generate_thread_title

logger = logging.getLogger(__name__)
router = APIRouter(tags=["history"])


async def _get_or_generate_title(state, thread_id: str) -> str:
    """Return cached title in checkpoint metadata, else generate + persist."""
    try:
        agent = state.agent
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await agent.aget_state(config)
        if not snapshot:
            return "New Conversation"

        metadata = snapshot.metadata or {}
        cached = metadata.get("thread_title")
        if cached:
            return cached

        messages = snapshot.values.get("messages", [])
        first = extract_first_user_message(messages)
        if not first:
            return "New Conversation"

        title = await generate_thread_title(first)
        if not title or title == "New Conversation":
            return "New Conversation"

        # Persist title in latest checkpoint metadata
        if state.db_pool:
            try:
                updated = {**metadata, "thread_title": title}
                async with state.db_pool.connection() as conn:
                    async with conn.cursor() as cur:
                        await cur.execute(
                            """
                            UPDATE checkpoints
                            SET metadata = %s
                            WHERE thread_id = %s
                              AND checkpoint_ns = ''
                              AND checkpoint_id = (
                                  SELECT MAX(checkpoint_id)
                                  FROM checkpoints
                                  WHERE thread_id = %s AND checkpoint_ns = ''
                              )
                            """,
                            (json.dumps(updated), thread_id, thread_id),
                        )
            except Exception as e:
                logger.warning(f"failed to cache title for {thread_id}: {e}")

        return title
    except Exception as e:
        logger.warning(f"title lookup failed for {thread_id}: {e}")
        return "New Conversation"


@router.get("/threads/{thread_id}/state")
async def thread_state(thread_id: str, request: Request):
    """Diagnostic — return the same state that agent/connect uses for this thread."""
    state = get_server_state(request)
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = await state.agent.aget_state(config)

    if not snapshot:
        return {"thread_id": thread_id, "found": False}

    msgs = (snapshot.values or {}).get("messages", [])
    return {
        "thread_id": thread_id,
        "found": True,
        "message_count": len(msgs),
        "metadata": snapshot.metadata or {},
        "value_keys": list((snapshot.values or {}).keys()),
        "messages": [
            {
                "type": type(m).__name__,
                "role": getattr(m, "type", None),
                "content_preview": str(getattr(m, "content", ""))[:200],
            }
            for m in msgs
        ],
    }


@router.get("/threads")
async def list_threads(request: Request):
    """List supervisor threads, newest first."""
    state = get_server_state(request)
    if state.db_pool is None:
        raise HTTPException(503, "Database not initialised — checkpoints unavailable")

    try:
        async with state.db_pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT thread_id,
                           COUNT(*)             AS checkpoint_count,
                           MAX(checkpoint_id)   AS last_checkpoint_id
                    FROM checkpoints
                    WHERE checkpoint_ns = ''
                    GROUP BY thread_id
                    ORDER BY last_checkpoint_id DESC
                    """
                )
                rows = await cur.fetchall()
    except Exception as exc:
        raise HTTPException(500, f"Failed to list threads: {exc}") from exc

    threads = []
    for row in rows:
        thread_id = row["thread_id"]
        if "__" in thread_id:
            continue                                     # skip async-subagent threads
        title = await _get_or_generate_title(state, thread_id)
        threads.append({
            "thread_id": thread_id,
            "title": title,
            "checkpoint_count": row["checkpoint_count"],
            "last_checkpoint_id": row["last_checkpoint_id"],
        })

    return {"threads": threads, "total": len(threads)}
