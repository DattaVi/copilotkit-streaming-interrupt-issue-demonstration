"""FastAPI application factory.

Lifecycle:
  startup  → open postgres pool, build AsyncPostgresSaver, warm FinOps MCP
             tools, compile supervisor graph, register CopilotKit + A2A +
             history routes, store everything on app.state.
  shutdown → close postgres pool.

Routes mounted:
  POST /copilotkit      — AG-UI v2 (frontend chat stream)
  POST /a2a/            — A2A protocol (peer agents talking to OUR supervisor)
  GET  /a2a/.well-known/agent-card.json
  GET  /api/threads     — thread history (sidebar)
  GET  /health

NOTE: The previous `/supervisor/*` and `/finops/*` Agent Protocol routers
have been retired. FinOps is now an inline sync subagent of the supervisor's
deep agent — no HTTP round-trip needed. See server/agent_protocol.py and
server/supervisor_protocol.py for the retired stubs + preserved code.
"""

from __future__ import annotations

import logging
import os
import sys

# Ensure backend root is on sys.path (so `agent.*` and `server.*` resolve)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from ag_ui_langgraph import add_langgraph_fastapi_endpoint
from ag_ui_langgraph.agent import LangGraphAgent

from agent import finops_agent
from agent.a2a_remote_agents import (
    make_list_remote_agents_tool,
    make_send_message_tool,
    resolve_remote_agents,
)
from agent.supervisor import build_graph
from server.a2a_endpoint import mount_a2a
from server.context import ServerState
from server.push_notifications import router as push_notifications_router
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

    # Load FinOps MCP tools once. The supervisor's sync subagent reads them
    # from finops_agent._TOOLS_CACHE on every `task` dispatch.
    await finops_agent.warmup_tools()

    # Shared httpx client — used for A2ACardResolver at startup and lives for
    # the lifetime of the app so persistent SDK clients can reuse it.
    http_client = httpx.AsyncClient(timeout=30)
    app.state.http_client = http_client

    # Resolve A2A peer agents (empty list if env var unset).
    raw = os.environ.get("A2A_REMOTE_AGENT_URLS", "http://localhost:10000")
    urls = [u.strip() for u in raw.split(",") if u.strip()]
    push_notification_url = os.environ.get(
        "A2A_PUSH_NOTIFICATION_URL",
        "http://localhost:8000/a2a/push-notifications",
    )
    connections, cards, agents_block = await resolve_remote_agents(
        urls,
        http_client,
        push_notification_url=push_notification_url,
    )

    a2a_tools: list = []
    if cards:
        a2a_tools = [
            make_list_remote_agents_tool(cards),
            make_send_message_tool(connections),
        ]

    # Compile the supervisor — embeds FinOps as a sync subagent and (if any
    # were resolved) wires in the A2A remote tools + agents-block prompt.
    supervisor_graph = await build_graph(
        checkpointer,
        a2a_tools=a2a_tools,
        a2a_agents_block=agents_block,
    )

    supervisor_agent = LangGraphAgent(
        name="supervisor",
        description="FinOps supervisor — handles AWS cost analysis via inline subagent.",
        graph=supervisor_graph,
    )

    # Use the prebuilt AG-UI ↔ LangGraph adapter from `ag_ui_langgraph` instead
    # of our hand-rolled bridge in server/ag_ui_endpoint.py. Registers a single
    # POST {path} endpoint that handles info / agent/connect / agent/run /
    # agent/stop per the CopilotKit v2 / AG-UI protocol.
    add_langgraph_fastapi_endpoint(app, supervisor_agent, path="/copilotkit")
    logger.info("[AG-UI] mounted prebuilt langgraph endpoint at /copilotkit")

    # Mount the A2A server. Lets peer agents reach our supervisor via the
    # A2A protocol (separate from /copilotkit, which is for the browser UI).
    mount_a2a(app, supervisor_graph, path="/a2a", host="localhost", port=8000)

    app.state.server_state = ServerState(
        checkpointer=checkpointer,
        agent=supervisor_graph,
        db_pool=db_pool,
    )

    if db_pool:
        logger.info("Startup complete — postgres-backed; FinOps as sync subagent.")
    else:
        logger.warning("Startup complete — in-memory only.")


async def _shutdown(app: FastAPI) -> None:
    state: ServerState | None = getattr(app.state, "server_state", None)
    if state and state.db_pool:
        logger.info("Closing postgres pool...")
        await state.db_pool.close()
    http_client: httpx.AsyncClient | None = getattr(app.state, "http_client", None)
    if http_client is not None:
        logger.info("Closing shared httpx client (A2A)...")
        await http_client.aclose()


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
    app.include_router(push_notifications_router)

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
