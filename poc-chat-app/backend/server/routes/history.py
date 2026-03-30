"""Routers exposing thread and history endpoints."""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request

from server.context import get_server_state
from server.title_generator import extract_first_user_message, generate_thread_title

logger = logging.getLogger(__name__)
router = APIRouter(tags=["history"])


async def _get_or_generate_thread_title(state, thread_id: str) -> str:
    """Get thread title from metadata or generate and store it.

    - Checks checkpoint metadata for existing title
    - If missing, generates title from first message
    - Stores title in checkpoint metadata for persistence
    """
    try:
        agent = state.agent
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await agent.aget_state(config)

        if not snapshot:
            return "New Conversation"

        # Check metadata for existing title
        metadata = snapshot.metadata or {}
        cached_title = metadata.get("thread_title")

        if cached_title:
            return cached_title

        # Generate title from first message
        messages = snapshot.values.get("messages", [])
        first_message = extract_first_user_message(messages)

        if not first_message:
            title = "New Conversation"
        else:
            title = await generate_thread_title(first_message)

        # Store title in checkpoint metadata for future requests
        if state.db_pool and title and title != "New Conversation":
            try:
                updated_metadata = {**(metadata or {}), "thread_title": title}

                async with state.db_pool.connection() as conn:
                    async with conn.cursor() as cur:
                        await cur.execute(
                            """
                            UPDATE checkpoints
                            SET metadata = %s
                            WHERE thread_id = %s
                            AND checkpoint_id = (
                                SELECT MAX(checkpoint_id)
                                FROM checkpoints
                                WHERE thread_id = %s
                                AND checkpoint_ns = ''
                            )
                            AND checkpoint_ns = ''
                            """,
                            (json.dumps(updated_metadata), thread_id, thread_id),
                        )
                        await conn.commit()
                        logger.debug(f"Stored title '{title}' in metadata for thread {thread_id}")
            except Exception as e:
                logger.warning(f"Failed to store title in database for thread {thread_id}: {e}")

        return title
    except Exception as e:
        logger.warning(f"Failed to get/generate title for thread {thread_id}: {e}")
        return "New Conversation"


@router.get("/threads")
async def list_threads(request: Request):
    """List all conversation thread IDs with titles."""
    state = get_server_state(request)
    if state.db_pool is None:
        raise HTTPException(
            status_code=503,
            detail="Database not initialised. Checkpoints are not available.",
        )

    try:
        async with state.db_pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT
                        thread_id,
                        COUNT(*) AS checkpoint_count,
                        MAX(checkpoint_id) AS last_checkpoint_id
                    FROM checkpoints
                    WHERE checkpoint_ns = ''
                    GROUP BY thread_id
                    ORDER BY last_checkpoint_id DESC
                    """
                )
                rows = await cur.fetchall()
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to list threads: {exc}",
        ) from exc

    threads = []
    for row in rows:
        thread_id = row["thread_id"]

        # Skip subagent threads (contain __ in ID — not applicable here but future-proof)
        if "__" in thread_id:
            logger.debug(f"Skipping subagent thread: {thread_id}")
            continue

        title = await _get_or_generate_thread_title(state, thread_id)

        threads.append(
            {
                "thread_id": thread_id,
                "title": title,
                "checkpoint_count": row["checkpoint_count"],
                "last_checkpoint_id": row["last_checkpoint_id"],
            }
        )

    return {"threads": threads, "total": len(threads)}
