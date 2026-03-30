from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import Request
from psycopg_pool import AsyncConnectionPool


@dataclass(slots=True)
class ServerState:
    """Shared resources initialised during FastAPI startup."""
    checkpointer: Any
    agent: Any
    db_pool: Optional[AsyncConnectionPool] = None


def get_server_state(request: Request) -> ServerState:
    """Retrieve ServerState from the FastAPI app context."""
    return request.app.state.server_state
