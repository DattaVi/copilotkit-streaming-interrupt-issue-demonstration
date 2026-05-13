"""A2A remote-agent integration for the supervisor.

Adds the supervisor two tools (`list_remote_agents`, `send_message_to_remote_agent`)
plus state-schema continuity for per-remote `task_id` / `context_id` carryover
across turns and across server restarts.

Mirrors the upstream pattern at:
  ~/Desktop/a2a-samples/samples/python/hosts/multiagent/{host_agent,remote_agent_connection}.py
stripped of ADK-specific bits (ToolContext, escalate/skip_summarization,
convert_part file/blob handling). We keep the core: card discovery via
A2ACardResolver, a thin Client wrapper, and the two tools the host LLM uses.

Continuation works through LangGraph's per-thread state:
  `a2a_remote_contexts: dict[agent_name, {task_id, context_id, last_status, updated_at}]`
written via a reducer that merges per-key (so each remote's row updates without
disturbing the others). Checkpointer persists it like any other state field.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, NotRequired

import httpx
from a2a.client import A2ACardResolver, Client, ClientConfig, ClientFactory
from a2a.types import (
    AgentCard,
    Message,
    MessageSendConfiguration,
    Part,
    PushNotificationAuthenticationInfo,
    PushNotificationConfig,
    Role,
    Task,
    TaskArtifactUpdateEvent,
    TaskState,
    TaskStatusUpdateEvent,
    TextPart,
    TransportProtocol,
)
from langchain.agents.middleware.types import AgentMiddleware, AgentState
from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.types import Command

logger = logging.getLogger(__name__)


# Terminal task statuses — once a remote reports the task in one of these
# states, the task_id is dead and the remote will reject any follow-up
# message that addresses it (some remotes return JSON-RPC error -32602
# "Task is in terminal state: ..."). For the *next* turn we keep
# `context_id` (so the conversation is preserved) but drop `task_id`, which
# tells the remote to mint a fresh task within the same context.
_TERMINAL_TASK_STATUSES: frozenset[str] = frozenset({
    "completed",
    "canceled",
    "failed",
    "unknown",
})


# ──────────────────────────────────────────────────────────────────────────────
#  State schema — adds one merge-reducer field to the supervisor's state.
# ──────────────────────────────────────────────────────────────────────────────

def _a2a_contexts_reducer(
    existing: dict[str, dict] | None,
    update: dict[str, dict] | None,
) -> dict[str, dict]:
    """Shallow per-agent merge: update overwrites only the keys it mentions."""
    merged = dict(existing or {})
    merged.update(update or {})
    return merged


class A2ARemoteState(AgentState):
    """Extends AgentState with per-remote continuation state.

    Inheriting from `AgentState` keeps `messages` etc. Middleware-contributed
    fields (`todos`, `files`, ...) get union'd in by `create_agent`'s
    middleware-composition machinery.
    """

    a2a_remote_contexts: Annotated[
        NotRequired[dict[str, dict]], _a2a_contexts_reducer
    ]


class A2ARemoteSchemaMiddleware(AgentMiddleware):
    """Schema-only middleware — adds `a2a_remote_contexts` to supervisor state.

    `create_deep_agent` doesn't accept `state_schema=` directly, but it does
    accept `middleware=[...]` and merges each middleware's `state_schema`
    additively. So this empty-otherwise class is the standard way to extend
    state without losing deepagents' built-in fields (todos, files, etc.).
    """

    state_schema = A2ARemoteState


# ──────────────────────────────────────────────────────────────────────────────
#  RemoteAgentConnection — one per peer.
# ──────────────────────────────────────────────────────────────────────────────

class RemoteAgentConnection:
    """Thin wrapper over a2a-sdk's Client for one remote agent."""

    def __init__(self, client_factory: ClientFactory, agent_card: AgentCard) -> None:
        self.card: AgentCard = agent_card
        self.client: Client = client_factory.create(agent_card)

    @staticmethod
    def _is_terminal_or_interrupted(task: Task) -> bool:
        return task.status.state in (
            TaskState.completed,
            TaskState.canceled,
            TaskState.failed,
            TaskState.input_required,
            TaskState.unknown,
        )

    async def send_message(
        self,
        message: Message,
        *,
        push_config: PushNotificationConfig | None = None,
    ) -> Task | Message | None:
        """Send a message, drain the event stream, return the final Task or Message.

        If `push_config` is provided, it's threaded into the request as
        `MessageSendConfiguration.push_notification_config` so the remote
        registers our callback URL for this task. Subsequent task progress
        will POST to that URL (handled by `server/a2a_notify.py`).
        """
        last_task: Task | None = None

        config = None
        if push_config is not None:
            config = MessageSendConfiguration(
                accepted_output_modes=["text"],
                push_notification_config=push_config,
            )

        async for event in self.client.send_message(message, configuration=config):
            # The SDK yields either a Message (sync answer) or a tuple of
            # (Task, optional update event). Mirror upstream's branching.
            if isinstance(event, Message):
                logger.info(
                    f"[A2A:REMOTE]   ← Message from '{self.card.name}' "
                    f"(parts={len(event.parts or [])})"
                )
                return event

            task: Task = event[0]
            update: TaskStatusUpdateEvent | TaskArtifactUpdateEvent | None = (
                event[1] if len(event) > 1 else None
            )
            state = task.status.state.value if task.status and task.status.state else "?"
            evt_kind = type(update).__name__ if update is not None else "-"
            logger.info(
                f"[A2A:REMOTE]   ← Task id={task.id[:8]} state={state} "
                f"event={evt_kind}"
            )
            if self._is_terminal_or_interrupted(task):
                return task
            last_task = task
        return last_task


# ──────────────────────────────────────────────────────────────────────────────
#  Helpers
# ──────────────────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _short(s: str | None, n: int = 8) -> str:
    return (s or "-")[:n]


def _short_text(text: str, n: int = 200) -> str:
    text = (text or "").replace("\n", " ")
    return text if len(text) <= n else text[: n - 3] + "..."


def _extract_text_from_parts(parts: list[Part] | None) -> str:
    """Concat text parts; skip non-text with a placeholder."""
    if not parts:
        return ""
    out: list[str] = []
    for p in parts:
        kind = getattr(p.root, "kind", None)
        if kind == "text":
            out.append(p.root.text)
        elif kind == "data":
            try:
                out.append(json.dumps(p.root.data, default=str))
            except Exception:
                out.append("[unrenderable data part]")
        elif kind == "file":
            out.append("[non-text file part omitted]")
        else:
            out.append(f"[unknown part kind={kind}]")
    return "\n".join(out)


def _extract_text_and_continuation(
    result: Task | Message | None, agent_name: str
) -> tuple[str, dict | None]:
    """Pull plain text out of the remote's response, plus continuation IDs if any."""
    if result is None:
        return "(no response from remote)", None

    if isinstance(result, Message):
        return _extract_text_from_parts(result.parts) or "(empty message)", None

    # Task
    pieces: list[str] = []
    if result.status and result.status.message:
        pieces.append(_extract_text_from_parts(result.status.message.parts))
    for art in result.artifacts or []:
        pieces.append(_extract_text_from_parts(art.parts))
    text = "\n".join(p for p in pieces if p).strip() or f"(task {result.id} returned no text)"

    new_ctx = {
        "task_id": result.id,
        "context_id": result.context_id,
        "last_status": result.status.state.value if result.status and result.status.state else "?",
        "updated_at": _now_iso(),
        "agent_name": agent_name,
    }
    return text, new_ctx


def _render_agents_block(cards: dict[str, AgentCard]) -> str:
    """Pre-render the static 'available agents' block injected into the supervisor prompt."""
    if not cards:
        return ""
    lines = ["━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
             "AVAILABLE REMOTE A2A AGENTS",
             "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"]
    for card in cards.values():
        skills = [s.name for s in (card.skills or [])]
        skill_str = f" (skills: {', '.join(skills)})" if skills else ""
        lines.append(f"- **{card.name}** — {card.description}{skill_str}")
    lines.append("")
    lines.append("Call `send_message_to_remote_agent(agent_name, message)` to delegate.")
    lines.append("The supervisor tracks task_id/context_id per remote automatically — just")
    lines.append("call send_message_to_remote_agent again with the same agent_name to continue")
    lines.append("the same conversation. Use `list_remote_agents()` to see this list at runtime.")
    return "\n".join(lines)


# ──────────────────────────────────────────────────────────────────────────────
#  Tools — closures over resolved cards/connections.
# ──────────────────────────────────────────────────────────────────────────────

def make_list_remote_agents_tool(cards: dict[str, AgentCard]) -> StructuredTool:
    """Build the `list_remote_agents` tool (closes over `cards`)."""

    def list_remote_agents() -> list[dict[str, Any]]:
        """List the remote A2A agents the supervisor can delegate to."""
        out = []
        for card in cards.values():
            out.append({
                "name": card.name,
                "description": card.description,
                "skills": [s.name for s in (card.skills or [])],
            })
        logger.info(f"[A2A:REMOTE] list_remote_agents → {len(out)} agent(s)")
        return out

    async def alist_remote_agents() -> list[dict[str, Any]]:
        return list_remote_agents()

    return StructuredTool.from_function(
        name="list_remote_agents",
        func=list_remote_agents,
        coroutine=alist_remote_agents,
        description=(
            "List the external A2A peer agents available for delegation. "
            "Returns name + description + skill names for each."
        ),
    )


def make_send_message_tool(
    connections: dict[str, RemoteAgentConnection],
    *,
    notify_base_url: str | None = None,
) -> StructuredTool:
    """Build the `send_message_to_remote_agent` tool (closes over `connections`).

    Args:
      connections: name → RemoteAgentConnection.
      notify_base_url: optional. If set, every outgoing message includes a
        push-notification config pointing at
        `{notify_base_url}/{sup_thread_id}/{agent_name}` so the remote can
        POST status/artifact events back to us (handled by server/a2a_notify.py).
    """

    available_names = sorted(connections.keys())
    desc = (
        "Send a message to a remote A2A peer agent. Available agents: "
        f"{available_names}. Reuses task_id/context_id across turns automatically "
        "— call again with the same agent_name to continue the conversation."
    )

    async def asend_message_to_remote_agent(
        agent_name: str,
        message: str,
        runtime: ToolRuntime,
    ) -> str | Command:
        """Delegate a task to a remote A2A peer agent and return its text response."""
        if agent_name not in connections:
            err = (
                f"Agent '{agent_name}' is not registered. "
                f"Available: {sorted(connections)}"
            )
            logger.warning(f"[A2A:REMOTE] ✗ {err}")
            return err

        # Read prior continuation IDs from state (per-agent slot).
        state = getattr(runtime, "state", None) or {}
        contexts = (state.get("a2a_remote_contexts") if isinstance(state, dict) else None) or {}
        prev = contexts.get(agent_name) or {}
        prev_context_id = prev.get("context_id")
        prev_status = (prev.get("last_status") or "").lower()

        # Only carry task_id forward if the prior task is still non-terminal.
        # See _TERMINAL_TASK_STATUSES above for the why.
        stored_task_id = prev.get("task_id")
        if prev_status in _TERMINAL_TASK_STATUSES:
            prev_task_id = None
            dropped_note = f" (dropped terminal task_id={_short(stored_task_id)})"
        else:
            prev_task_id = stored_task_id
            dropped_note = ""

        logger.info(
            f"[A2A:REMOTE] send → '{agent_name}' "
            f"task_id={_short(prev_task_id)} context_id={_short(prev_context_id)} "
            f"prev_status={prev_status or '-'}{dropped_note} "
            f"msg={_short_text(message)}"
        )

        a2a_msg = Message(
            role=Role.user,
            parts=[Part(root=TextPart(text=message))],
            message_id=str(uuid.uuid4()),
            context_id=prev_context_id,
            task_id=prev_task_id,
        )

        # Build push-notification config if we have a notify_base_url and can
        # resolve the supervisor's own thread_id from runtime.config. This
        # tells the remote "POST progress updates to this URL for this task".
        push_config: PushNotificationConfig | None = None
        run_cfg = getattr(runtime, "config", None) or {}
        sup_thread_id = (
            (run_cfg.get("configurable") or {}).get("thread_id")
            if isinstance(run_cfg, dict)
            else None
        )
        if notify_base_url and sup_thread_id:
            notify_url = f"{notify_base_url.rstrip('/')}/{sup_thread_id}/{agent_name}"
            push_config = PushNotificationConfig(
                url=notify_url,
                authentication=PushNotificationAuthenticationInfo(schemes=["bearer"]),
            )
            logger.info(
                f"[A2A:REMOTE]   registering push-notification url={notify_url}"
            )
        elif notify_base_url and not sup_thread_id:
            logger.warning(
                "[A2A:REMOTE]   no supervisor thread_id in runtime.config — "
                "skipping push-notification registration for this send"
            )

        try:
            result = await connections[agent_name].send_message(
                a2a_msg, push_config=push_config
            )
        except Exception as exc:
            logger.exception(f"[A2A:REMOTE]   ✗ send to '{agent_name}' raised: {exc}")
            return f"Remote agent '{agent_name}' raised an error: {exc}"

        text, new_ctx = _extract_text_and_continuation(result, agent_name)
        logger.info(
            f"[A2A:REMOTE]   ← result text={_short_text(text)}"
        )

        update: dict[str, Any] = {
            "messages": [
                ToolMessage(content=text, tool_call_id=runtime.tool_call_id)
            ]
        }
        if new_ctx is not None:
            update["a2a_remote_contexts"] = {agent_name: new_ctx}
            logger.info(
                f"[A2A:REMOTE]   ✓ state updated: {agent_name} → "
                f"task_id={_short(new_ctx['task_id'])} "
                f"context_id={_short(new_ctx['context_id'])} "
                f"status={new_ctx['last_status']}"
            )
        return Command(update=update)

    # Sync wrapper for completeness (langchain Tool requires `func`).
    def send_message_to_remote_agent(
        agent_name: str, message: str, runtime: ToolRuntime
    ) -> str | Command:
        return asyncio.run(
            asend_message_to_remote_agent(agent_name, message, runtime)
        )

    return StructuredTool.from_function(
        name="send_message_to_remote_agent",
        func=send_message_to_remote_agent,
        coroutine=asend_message_to_remote_agent,
        description=desc,
    )


# ──────────────────────────────────────────────────────────────────────────────
#  Bootstrap — resolve cards + build connections + render prompt block.
# ──────────────────────────────────────────────────────────────────────────────

async def _resolve_one(
    url: str,
    http_client: httpx.AsyncClient,
    factory: ClientFactory,
    connections: dict[str, RemoteAgentConnection],
    cards: dict[str, AgentCard],
) -> None:
    try:
        card = await A2ACardResolver(http_client, url).get_agent_card()
        connections[card.name] = RemoteAgentConnection(factory, card)
        cards[card.name] = card
        skills = [s.name for s in (card.skills or [])]
        logger.info(
            f"[A2A:REMOTE]   ✓ '{card.name}' at {url} skills={skills}"
        )
    except Exception as e:
        logger.warning(
            f"[A2A:REMOTE]   ✗ failed to resolve {url} "
            f"({type(e).__name__}: {e})"
        )


async def resolve_remote_agents(
    urls: list[str],
    http_client: httpx.AsyncClient,
) -> tuple[dict[str, RemoteAgentConnection], dict[str, AgentCard], str]:
    """Fetch each agent's card and build a RemoteAgentConnection.

    Returns:
      (connections, cards, agents_block) — empty dicts + "" if `urls` is empty.

    Failures for individual URLs are logged and skipped; startup never aborts.
    """
    if not urls:
        logger.info("[A2A:REMOTE] no A2A_REMOTE_AGENT_URLS configured")
        return {}, {}, ""

    logger.info(f"[A2A:REMOTE] resolving {len(urls)} agent address(es): {urls}")

    config = ClientConfig(
        httpx_client=http_client,
        supported_transports=[
            TransportProtocol.jsonrpc,
            TransportProtocol.http_json,
        ],
    )
    factory = ClientFactory(config)

    connections: dict[str, RemoteAgentConnection] = {}
    cards: dict[str, AgentCard] = {}

    async with asyncio.TaskGroup() as tg:
        for url in urls:
            tg.create_task(_resolve_one(url, http_client, factory, connections, cards))

    block = _render_agents_block(cards)
    logger.info(
        f"[A2A:REMOTE] registered {len(cards)} agent(s): {sorted(cards)}"
    )
    return connections, cards, block
