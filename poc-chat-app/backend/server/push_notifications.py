"""Push notification listener for remote A2A task updates."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Request, Response


logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/a2a/push-notifications")
async def validate_push_notification_endpoint(
    request: Request,
) -> Response:
    """Echo the validation token used by A2A push notification senders."""
    validation_token = request.query_params.get("validationToken")
    logger.info(
        "[A2A:PUSH] validation request received token=%s",
        validation_token,
    )
    print(f"[A2A:PUSH] validation request received => {validation_token}")

    if not validation_token:
        return Response(status_code=400)

    return Response(content=validation_token, status_code=200)


@router.post("/a2a/push-notifications")
async def receive_push_notification(request: Request) -> dict[str, Any]:
    """Receive and log task update notifications from remote A2A agents."""
    payload = await request.json()
    logger.info("[A2A:PUSH] notification received: %s", payload)
    print(f"[A2A:PUSH] notification received => {payload}")
    return {"ok": True}
