"""FastAPI application factory with structured startup/shutdown handling."""

from __future__ import annotations

import sys
import os
import logging

# Add backend root to path so agent imports work
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool
from psycopg.rows import dict_row

from ag_ui.core import (
    EventType,
    MessagesSnapshotEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateSnapshotEvent,
    TextMessageStartEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
)
from ag_ui.core.types import RunAgentInput
from ag_ui.encoder import EventEncoder
from ag_ui_langgraph.agent import LangGraphAgent
from ag_ui_langgraph.utils import langchain_messages_to_agui

from agent import get_agent
from server.context import ServerState
from server.routes.history import router as history_router

import uuid

load_dotenv()

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s:%(name)s:%(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
    force=True,
)
logging.getLogger().setLevel(logging.INFO)


# ---------------------------------------------------------------------------
# Checkpointer factory — matches reference repo exactly
# ---------------------------------------------------------------------------

async def _create_checkpointer() -> tuple[Any, AsyncConnectionPool | None]:
    """Initialise the configured LangGraph checkpointer."""
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        logger.info("Using MemorySaver checkpointer (no DATABASE_URL provided).")
        return MemorySaver(), None

    logger.info("Using PostgreSQL checkpointer.")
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
    logger.info("PostgreSQL checkpointer initialised.")
    return checkpointer, pool


# ---------------------------------------------------------------------------
# Helper: create streaming response from agent run
# ---------------------------------------------------------------------------

def _create_streaming_response(
    agent: LangGraphAgent,
    input_data: RunAgentInput,
    request: Request,
    app: FastAPI = None,
) -> StreamingResponse:
    """Stream agent execution events back to the client."""

    encoder = EventEncoder(accept=request.headers.get("accept"))
    thread_id = getattr(input_data, "thread_id", None)
    run_id = getattr(input_data, "run_id", None) or str(uuid.uuid4())

    from langchain_core.messages import HumanMessage, AIMessage, SystemMessage

    # Log what we received from the frontend
    logger.info(f"[STREAM] thread_id={thread_id} run_id={run_id}")
    logger.info(f"[STREAM] input messages count={len(input_data.messages or [])}")
    for i, msg in enumerate(input_data.messages or []):
        logger.info(f"[STREAM]   msg[{i}] role={getattr(msg, 'role', '?')} content={str(getattr(msg, 'content', ''))[:80]}")

    messages = []
    for msg in (input_data.messages or []):
        role = getattr(msg, "role", None)
        content = getattr(msg, "content", "")
        if role == "user":
            messages.append(HumanMessage(content=content))
        elif role == "assistant":
            messages.append(AIMessage(content=content))
        elif role == "system":
            messages.append(SystemMessage(content=content))

    logger.info(f"[STREAM] converted to {len(messages)} LangChain messages")

    # Log the graph object so we can confirm it is accessible
    logger.info(f"[STREAM] agent.graph type={type(agent.graph)}")

    async def generate():
        logger.info(f"[STREAM] generator started, yielding RUN_STARTED")
        yield encoder.encode(
            RunStartedEvent(
                type=EventType.RUN_STARTED,
                thread_id=thread_id,
                run_id=run_id,
            )
        )

        try:
            config = {"configurable": {"thread_id": thread_id}} if thread_id else {}
            current_message_id = None
            chunk_count = 0

            # stream_mode="messages" yields (message_chunk, metadata) tuples directly
            # — the correct LangGraph way to stream token-by-token content
            logger.info(f"[STREAM] calling astream with stream_mode=messages config={config}")
            async for chunk, _ in agent.graph.astream(
                {"messages": messages},
                config=config,
                stream_mode="messages",
            ):
                chunk_count += 1
                content = getattr(chunk, "content", None)
                chunk_type = type(chunk).__name__
                logger.info(f"[STREAM] chunk #{chunk_count} type={chunk_type} content={repr(content)[:60]}")

                # Only stream AI message chunks that have text content
                # Skip ToolMessage, HumanMessage, empty chunks, and tool_call chunks
                if chunk_type in ("AIMessageChunk", "AIMessage") and content:
                    if current_message_id is None:
                        current_message_id = str(uuid.uuid4())
                        logger.info(f"[STREAM] → TEXT_MESSAGE_START id={current_message_id}")
                        yield encoder.encode(
                            TextMessageStartEvent(
                                type=EventType.TEXT_MESSAGE_START,
                                message_id=current_message_id,
                                role="assistant",
                            )
                        )
                    logger.info(f"[STREAM] → TEXT_MESSAGE_CONTENT delta={repr(content)[:40]}")
                    yield encoder.encode(
                        TextMessageContentEvent(
                            type=EventType.TEXT_MESSAGE_CONTENT,
                            message_id=current_message_id,
                            delta=content,
                        )
                    )

            logger.info(f"[STREAM] astream finished, total chunks={chunk_count}")

            # Close the open message after streaming ends
            if current_message_id is not None:
                logger.info(f"[STREAM] → TEXT_MESSAGE_END id={current_message_id}")
                yield encoder.encode(
                    TextMessageEndEvent(
                        type=EventType.TEXT_MESSAGE_END,
                        message_id=current_message_id,
                    )
                )

        except Exception as e:
            logger.error(f"[STREAM] agent run error: {e}", exc_info=True)

        logger.info(f"[STREAM] yielding RUN_FINISHED")
        yield encoder.encode(
            RunFinishedEvent(
                type=EventType.RUN_FINISHED,
                thread_id=thread_id,
                run_id=run_id,
            )
        )

    return StreamingResponse(generate(), media_type=encoder.get_content_type())


# ---------------------------------------------------------------------------
# Exact endpoint implementation from original repo
# ---------------------------------------------------------------------------

def add_copilotkit_v2_single_endpoint(
    app: FastAPI,
    agents: dict[str, LangGraphAgent],
    path: str = "/copilotkit",
):
    @app.post(path)
    async def copilotkit_v2_endpoint(request: Request):
        body = await request.json()
        method = body.get("method")
        params = body.get("params", {})
        agent_id = params.get("agentId")

        logger.info(f"[CopilotKit] method={method} agent_id={agent_id}")

        if method == "info":
            return {
                "version": "0.1.0",
                "agents": {
                    name: {"name": name, "description": agent.description or ""}
                    for name, agent in agents.items()
                },
                "audioFileTranscriptionEnabled": False,
            }

        if method == "agent/connect":
            agent = agents.get(agent_id)
            if not agent:
                raise HTTPException(404, f"Agent '{agent_id}' not found")

            request_body = body.get("body", {})
            messages = request_body.get("messages", [])

            if messages:
                input_data = RunAgentInput(**request_body)
                return _create_streaming_response(agent, input_data, request, app)

            thread_id = request_body.get("threadId")
            run_id = request_body.get("runId")
            encoder = EventEncoder(accept=request.headers.get("accept"))

            logger.info(f"[CopilotKit] agent/connect thread_id={thread_id}")

            async def connect_stream():
                yield encoder.encode(
                    RunStartedEvent(
                        type=EventType.RUN_STARTED,
                        thread_id=thread_id,
                        run_id=run_id,
                    )
                )

                if thread_id:
                    config = {"configurable": {"thread_id": thread_id}}
                    state = await agent.graph.aget_state(config)
                    if state and state.values:
                        msgs = state.values.get("messages", [])
                        yield encoder.encode(
                            StateSnapshotEvent(
                                type=EventType.STATE_SNAPSHOT,
                                snapshot=state.values,
                            )
                        )
                        yield encoder.encode(
                            MessagesSnapshotEvent(
                                type=EventType.MESSAGES_SNAPSHOT,
                                messages=langchain_messages_to_agui(msgs),
                            )
                        )

                yield encoder.encode(
                    RunFinishedEvent(
                        type=EventType.RUN_FINISHED,
                        thread_id=thread_id,
                        run_id=run_id,
                    )
                )

            return StreamingResponse(
                connect_stream(), media_type=encoder.get_content_type()
            )

        if method == "agent/run":
            agent = agents.get(agent_id)
            if not agent:
                raise HTTPException(404, f"Agent '{agent_id}' not found")
            request_body = body.get("body", {})

            # CopilotKit v2 may send threadId in different locations/cases depending on
            # the request source. Normalize to snake_case for RunAgentInput compatibility.
            thread_id = request_body.get("threadId") or request_body.get("thread_id")
            if not thread_id:
                forwarded = request_body.get("forwardedProps", {}) or request_body.get("forwarded_props", {})
                thread_id = forwarded.get("threadId") or forwarded.get("thread_id")

            if thread_id:
                request_body["thread_id"] = thread_id  # Use snake_case for RunAgentInput

            input_data = RunAgentInput(**request_body)
            return _create_streaming_response(agent, input_data, request, app)

        if method == "agent/stop":
            return {"stopped": False, "message": "Stop not implemented"}

        if method is None:
            input_data = RunAgentInput(**body)
            default_agent = next(iter(agents.values()))
            return _create_streaming_response(default_agent, input_data, request)

        raise HTTPException(400, f"Unknown method: {method}")

    @app.get(f"{path}/health")
    def health():
        return {
            "status": "ok",
            "agents": list(agents.keys()),
        }


# ---------------------------------------------------------------------------
# Startup / shutdown hooks — matches reference repo exactly
# ---------------------------------------------------------------------------

async def _startup(app: FastAPI) -> None:
    """FastAPI startup hook."""
    checkpointer, db_pool = await _create_checkpointer()
    agent = await get_agent(checkpointer)

    langgraph_agent = LangGraphAgent(
        name="chat_agent",
        description="A conversational agent with echo, time, and arithmetic tools.",
        graph=agent,
    )

    add_copilotkit_v2_single_endpoint(
        app=app,
        agents={"chat_agent": langgraph_agent},
        path="/copilotkit",
    )

    app.state.server_state = ServerState(
        checkpointer=checkpointer,
        agent=agent,
        db_pool=db_pool,
    )

    logger.info("Chat agent initialised and CopilotKit endpoint ready.")
    if db_pool:
        logger.info("Using PostgreSQL checkpointer — thread history persists across restarts.")
    else:
        logger.info("Using MemorySaver — thread history is in-process only.")


async def _shutdown(app: FastAPI) -> None:
    """FastAPI shutdown hook."""
    state: ServerState | None = getattr(app.state, "server_state", None)
    if state and state.db_pool:
        logger.info("Closing database connection pool...")
        await state.db_pool.close()
        logger.info("Database connection pool closed.")


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

def create_app() -> FastAPI:
    """Construct the FastAPI application."""
    app = FastAPI(
        title="POC Chat Backend",
        description="LangGraph + CopilotKit AG-UI backend",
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
    async def health_check() -> dict[str, str]:
        return {"status": "ok", "agent": "chat_agent", "endpoint": "/copilotkit"}

    return app
