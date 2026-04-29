"""FastAPI application factory.

Lifecycle:
  startup  → open postgres pool, build AsyncPostgresSaver, compile supervisor graph,
             register CopilotKit + thread routes, store everything on app.state.
  shutdown → close postgres pool.
"""

from __future__ import annotations

import logging
import os
import sys

# Ensure backend root is on sys.path (so `agent.*` and `server.*` resolve)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from ag_ui_langgraph.agent import LangGraphAgent

from agent.supervisor import build_graph
from server.a2a_endpoint import mount_a2a
from server.ag_ui_endpoint import add_copilotkit_endpoint
from server.context import ServerState
from server.routes.history import router as history_router

load_dotenv()

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


async def _create_checkpointer() -> tuple[Any, AsyncConnectionPool | None]:
    """Open postgres pool + AsyncPostgresSaver. Falls back to MemorySaver."""
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        logger.warning("DATABASE_URL not set — using MemorySaver (no persistence)")
        return MemorySaver(), None

    logger.info(f"Opening postgres pool to {db_url.split('@')[-1]}")
    pool = AsyncConnectionPool(
        conninfo=db_url,
        min_size=2,
        max_size=10,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open()

    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()
    logger.info("PostgreSQL checkpointer ready")
    return checkpointer, pool


async def _startup(app: FastAPI) -> None:
    checkpointer, db_pool = await _create_checkpointer()
    agent_graph = await build_graph(checkpointer)

    supervisor_agent = LangGraphAgent(
        name="supervisor",
        description="FinOps supervisor — orchestrates AWS cost analysis subagent.",
        graph=agent_graph,
    )

    add_copilotkit_endpoint(
        app,
        agents={"supervisor": supervisor_agent},
        path="/copilotkit",
    )

    # Mount the A2A server (uses python a2a-sdk under the hood)
    mount_a2a(app, agent_graph, path="/a2a", host="localhost", port=8000)

    app.state.server_state = ServerState(
        checkpointer=checkpointer,
        agent=agent_graph,
        db_pool=db_pool,
    )

    if db_pool:
        logger.info("Startup complete — postgres-backed.")
    else:
        logger.info("Startup complete — in-memory only.")


async def _shutdown(app: FastAPI) -> None:
    state: ServerState | None = getattr(app.state, "server_state", None)
    if state and state.db_pool:
        logger.info("Closing postgres pool...")
        await state.db_pool.close()


def create_app() -> FastAPI:
    app = FastAPI(
        title="FinOps Backend",
        description="LangGraph deep agent + CopilotKit AG-UI endpoint",
        version="0.1.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(history_router, prefix="/api")

    @app.on_event("startup")
    async def _on_startup() -> None:
        await _startup(app)

    @app.on_event("shutdown")
    async def _on_shutdown() -> None:
        await _shutdown(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
