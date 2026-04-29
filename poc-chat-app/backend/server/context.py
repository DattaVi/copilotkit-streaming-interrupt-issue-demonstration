"""Shared per-process server state.

Holds long-lived resources (postgres pool, compiled agent graph, checkpointer)
created at FastAPI startup and reused across requests. Routes pull this from
`request.app.state.server_state`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from fastapi import HTTPException, Request


@dataclass
class ServerState:
    checkpointer: Any
    agent: Any                              # CompiledStateGraph
    db_pool: Optional[Any] = None           # psycopg_pool.AsyncConnectionPool


def get_server_state(request: Request) -> ServerState:
    state: ServerState | None = getattr(request.app.state, "server_state", None)
    if state is None:
        raise HTTPException(status_code=503, detail="Server state not initialised")
    return state
