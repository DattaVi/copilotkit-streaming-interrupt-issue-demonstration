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

from ag_ui_langgraph.agent import LangGraphAgent

from agent import finops_agent
from agent.a2a_remote_agents import (
    make_list_remote_agents_tool,
    make_send_message_tool,
    resolve_remote_agents,
)
from agent.supervisor import build_graph
from server.a2a_endpoint import mount_a2a
from server.a2a_notify import make_a2a_notify_router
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
    connections, cards, agents_block = await resolve_remote_agents(urls, http_client)

    # Push-notification base URL — remotes will POST to
    # {NOTIFY_BASE}/{sup_thread_id}/{agent_name}. Must be reachable FROM the
    # remote. For local-dev both-on-same-box, the default works. In prod swap
    # to a public URL that points at this backend.
    # NOTE: must NOT live under /a2a — that path is owned by the mounted
    # A2A Starlette sub-app (mount_a2a below), which greedily intercepts
    # every /a2a/* request and would 404 our notify routes.
    notify_base_url = os.environ.get(
        "A2A_PUSH_NOTIFICATION_BASE_URL",
        "http://localhost:8000/a2a-notify",
    )

    a2a_tools: list = []
    if cards:
        a2a_tools = [
            make_list_remote_agents_tool(cards),
            make_send_message_tool(connections, notify_base_url=notify_base_url),
        ]
        logger.info(
            f"[A2A:REMOTE] push-notification base URL: {notify_base_url} "
            f"→ remotes will POST to {notify_base_url}/{{sup_thread_id}}/{{agent_name}}"
        )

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

    add_copilotkit_endpoint(
        app,
        agents={"supervisor": supervisor_agent},
        path="/copilotkit",
    )

    # Mount the A2A server. Lets peer agents reach our supervisor via the
    # A2A protocol (separate from /copilotkit, which is for the browser UI).
    mount_a2a(app, supervisor_graph, path="/a2a", host="localhost", port=8000)

    # Mount the push-notification receiver. Listens at
    # /a2a-notify/{sup_thread_id}/{agent_name}. (Outside /a2a on purpose —
    # /a2a/* is owned by the mounted Starlette sub-app above.) On notification
    # we update state and (for noteworthy statuses) fire a supervisor run.
    app.include_router(make_a2a_notify_router(supervisor_graph))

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
