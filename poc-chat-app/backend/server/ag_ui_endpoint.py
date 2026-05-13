"""CopilotKit v2 endpoint — adapter between CopilotKit's POST /copilotkit
JSON-RPC envelope and the LangGraph agent's astream output.

Methods supported:
  - info             → list registered agents
  - agent/connect    → return current thread state (messages + state snapshot)
  - agent/run        → stream the agent's response back as AG-UI events
  - agent/stop       → no-op (not implemented)

Streams AG-UI events:
  RunStarted → TextMessageStart → TextMessageContent (deltas) → TextMessageEnd → RunFinished
"""

from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse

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

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agent.finops_agent import StepLogger

logger = logging.getLogger(__name__)


def _stream_run(agent: LangGraphAgent, input_data: RunAgentInput, request: Request) -> StreamingResponse:
    """Run the agent and stream events back to the client."""
    encoder = EventEncoder(accept=request.headers.get("accept"))
    thread_id = getattr(input_data, "thread_id", None)
    run_id = getattr(input_data, "run_id", None) or str(uuid.uuid4())

    # Convert AG-UI message dicts → LangChain messages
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

    logger.info(
        f"[STREAM] thread={thread_id} run={run_id} messages={len(messages)}"
    )

    async def generate():
        yield encoder.encode(
            RunStartedEvent(type=EventType.RUN_STARTED, thread_id=thread_id, run_id=run_id)
        )

        try:
            config: dict = {"callbacks": [StepLogger(run_id, prefix="SUPERVISOR")]}
            if thread_id:
                config["configurable"] = {"thread_id": thread_id}
            current_message_id: str | None = None

            # stream_mode="messages" yields (message_chunk, metadata) tuples
            async for chunk, _ in agent.graph.astream(
                {"messages": messages},
                config=config,
                stream_mode="messages",
            ):
                chunk_type = type(chunk).__name__
                if chunk_type not in ("AIMessageChunk", "AIMessage"):
                    continue

                # Bedrock / Anthropic Converse returns content as a list of
                # blocks like [{'type': 'text', 'text': 'Hey', 'index': 0}].
                # Older OpenAI-style chunks return a plain string. Normalise.
                raw = getattr(chunk, "content", None)
                if isinstance(raw, str):
                    text = raw
                elif isinstance(raw, list):
                    text = "".join(
                        b.get("text", "") for b in raw
                        if isinstance(b, dict) and b.get("type") == "text"
                    )
                else:
                    text = ""

                if not text:
                    continue

                if current_message_id is None:
                    current_message_id = str(uuid.uuid4())
                    yield encoder.encode(
                        TextMessageStartEvent(
                            type=EventType.TEXT_MESSAGE_START,
                            message_id=current_message_id,
                            role="assistant",
                        )
                    )
                yield encoder.encode(
                    TextMessageContentEvent(
                        type=EventType.TEXT_MESSAGE_CONTENT,
                        message_id=current_message_id,
                        delta=text,
                    )
                )

            if current_message_id is not None:
                yield encoder.encode(
                    TextMessageEndEvent(
                        type=EventType.TEXT_MESSAGE_END,
                        message_id=current_message_id,
                    )
                )
        except Exception as e:
            logger.error(f"[STREAM] agent error: {e}", exc_info=True)

        yield encoder.encode(
            RunFinishedEvent(type=EventType.RUN_FINISHED, thread_id=thread_id, run_id=run_id)
        )

    return StreamingResponse(generate(), media_type=encoder.get_content_type())


def add_copilotkit_endpoint(
    app: FastAPI,
    agents: dict[str, LangGraphAgent],
    path: str = "/copilotkit",
) -> None:
    """Register the CopilotKit v2 single-endpoint handler."""

    @app.post(path)
    async def copilotkit(request: Request):
        body = await request.json()
        method = body.get("method")
        params = body.get("params", {})
        agent_id = params.get("agentId")

        logger.info(f"[CopilotKit] method={method} agent_id={agent_id}")

        # ── info — list available agents ─────────────────────────────────────
        if method == "info":
            return {
                "version": "0.1.0",
                "agents": {
                    name: {"name": name, "description": agent.description or ""}
                    for name, agent in agents.items()
                },
                "audioFileTranscriptionEnabled": False,
            }

        # ── agent/connect — return existing thread state ─────────────────────
        if method == "agent/connect":
            agent = agents.get(agent_id)
            if not agent:
                raise HTTPException(404, f"Agent '{agent_id}' not found")

            req_body = body.get("body", {})
            messages = req_body.get("messages", [])

            # If messages present, treat as a fresh run
            if messages:
                input_data = RunAgentInput(**req_body)
                return _stream_run(agent, input_data, request)

            thread_id = req_body.get("threadId")
            run_id = req_body.get("runId")
            encoder = EventEncoder(accept=request.headers.get("accept"))

            async def connect_stream():
                yield encoder.encode(
                    RunStartedEvent(type=EventType.RUN_STARTED, thread_id=thread_id, run_id=run_id)
                )

                if thread_id:
                    config = {"configurable": {"thread_id": thread_id}}
                    state = await agent.graph.aget_state(config)
                    if state and state.values:
                        msgs = state.values.get("messages", [])
                        yield encoder.encode(
                            StateSnapshotEvent(type=EventType.STATE_SNAPSHOT, snapshot=state.values)
                        )
                        yield encoder.encode(
                            MessagesSnapshotEvent(
                                type=EventType.MESSAGES_SNAPSHOT,
                                messages=langchain_messages_to_agui(msgs),
                            )
                        )

                yield encoder.encode(
                    RunFinishedEvent(type=EventType.RUN_FINISHED, thread_id=thread_id, run_id=run_id)
                )

            return StreamingResponse(connect_stream(), media_type=encoder.get_content_type())

        # ── agent/run — stream a fresh run ───────────────────────────────────
        if method == "agent/run":
            agent = agents.get(agent_id)
            if not agent:
                raise HTTPException(404, f"Agent '{agent_id}' not found")

            req_body = body.get("body", {})
            thread_id = req_body.get("threadId") or req_body.get("thread_id")
            if not thread_id:
                fwd = req_body.get("forwardedProps", {}) or req_body.get("forwarded_props", {})
                thread_id = fwd.get("threadId") or fwd.get("thread_id")
            if thread_id:
                req_body["thread_id"] = thread_id

            input_data = RunAgentInput(**req_body)
            return _stream_run(agent, input_data, request)

        # ── agent/stop — not implemented ─────────────────────────────────────
        if method == "agent/stop":
            return {"stopped": False, "message": "Stop not implemented"}

        # ── direct call (no method wrapper) ──────────────────────────────────
        if method is None:
            input_data = RunAgentInput(**body)
            default_agent = next(iter(agents.values()))
            return _stream_run(default_agent, input_data, request)

        raise HTTPException(400, f"Unknown method: {method}")

    @app.get(f"{path}/health")
    def health():
        return {"status": "ok", "agents": list(agents.keys())}
