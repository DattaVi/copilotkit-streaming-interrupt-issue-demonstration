"""Supervisor agent — a deep agent that orchestrates FinOps and (soon) A2A peers.

Architecture:
  - FinOps is an INLINE SYNC subagent. The supervisor's auto-injected `task`
    tool dispatches to it; results stream back through the same conversation.
    No HTTP hop, no completion notifier, no agent_threads bookkeeping.
  - Cross-process collaboration with PEER agents will go through the A2A
    protocol via a separate middleware (planned: agent/middleware/a2a_remote_agents.py),
    exposing `list_remote_agents` + `send_message_to_remote_agent` tools.

The supervisor itself uses `create_deep_agent` to keep the deepagents
features (todos, filesystem, skills) but with the simpler sync subagent
shape instead of the async/remote pattern.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

# agent/ on path (kept for any local imports)
sys.path.insert(0, os.path.dirname(__file__))

from dotenv import load_dotenv
from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from langchain_openai import ChatOpenAI

from agent import finops_agent
from agent.a2a_remote_agents import A2ARemoteSchemaMiddleware

load_dotenv()
logger = logging.getLogger(__name__)


SYSTEM_PROMPT = """\
You are the main supervisor agent for a FinOps platform.

You have TWO delegation channels:

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1) INTERNAL SUBAGENT — finops_agent (sync, inline)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
A FinOps specialist with AWS WAR MCP tools (cost analysis, resource
optimisation, Well-Architected reviews, rightsizing, spend anomaly
detection). It runs INLINE inside this conversation — call it via the
`task` tool with `subagent_type="finops_agent"` and a clear description.
It returns the full report synchronously.

AWS account credentials are handled automatically by the MCP server. Do NOT
ask the user for account IDs, access keys, or regions.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
2) EXTERNAL A2A PEERS (sync, remote)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Independent agents reachable over the A2A protocol. Two tools:
  - `list_remote_agents()` — refresh the available list at runtime.
  - `send_message_to_remote_agent(agent_name, message)` — delegate.
    Call it again with the same `agent_name` to continue the same
    conversation (task_id/context_id are tracked under the hood).

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
DIRECT RESPONSE — research & general chat
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Answer these yourself:
- AWS cost concepts, pricing explanations, service comparisons
- FinOps best practices, tagging strategies, budget planning
- General conversation / summarising results

## Routing:
- AWS / FinOps work → `task(..., subagent_type="finops_agent")`
- Anything matching a remote agent's description → `send_message_to_remote_agent`
- Knowledge questions → answer directly.

## Rules:
- Never ask for AWS credentials — the MCP server handles auth.
- Surface the full subagent / remote-agent response to the user.
- Be sure to include the remote agent's name in your reply when relaying
  its output.
"""

# FilesystemBackend for skills + filesystem tools (deepagents feature, unchanged)
_AGENT_DIR = Path(__file__).parent
_backend = FilesystemBackend(root_dir=str(_AGENT_DIR), virtual_mode=True)


# OpenAI for the supervisor. (Override via OPENAI_MODEL_NAME env var.)
_DEFAULT_MODEL = "gpt-4o-mini"
model = ChatOpenAI(
    model=os.environ.get("OPENAI_MODEL_NAME", _DEFAULT_MODEL),
    temperature=0,
    streaming=True,
    api_key=os.environ.get("OPENAI_API_KEY"),
)


async def build_graph(
    checkpointer: Any | None = None,
    *,
    a2a_tools: list | None = None,
    a2a_agents_block: str = "",
):
    """Compile the supervisor as a deep agent.

    - FinOps is an inline sync subagent (deepagents auto-injects `task`).
    - Optional A2A remote-agent tools added to `tools=`.
    - Optional pre-rendered agents block appended to the system prompt.
    - `state_schema=A2ARemoteState` extends supervisor state with
      `a2a_remote_contexts` for per-remote continuation. Other middleware-
      contributed fields (todos, files, …) are union'd in by create_agent's
      composition machinery — we don't lose any deepagents state.
    """
    if checkpointer is not None:
        logger.info("[SUPERVISOR] Building graph with PostgreSQL checkpointer")
    else:
        logger.info("[SUPERVISOR] Building graph without checkpointer (in-memory)")

    finops_spec = finops_agent.get_finops_subagent()
    logger.info(
        f"[SUPERVISOR] FinOps sync subagent attached: "
        f"name='{finops_spec['name']}' tools={len(finops_spec.get('tools') or [])}"
    )

    a2a_tools = a2a_tools or []
    if a2a_tools:
        logger.info(
            f"[SUPERVISOR] A2A remote tools attached: "
            f"{[t.name for t in a2a_tools]}"
        )
    else:
        logger.info("[SUPERVISOR] no A2A remote tools (env var unset / no remotes)")

    prompt = SYSTEM_PROMPT
    if a2a_agents_block:
        prompt = f"{SYSTEM_PROMPT}\n\n{a2a_agents_block}"
        logger.info("[SUPERVISOR] system prompt extended with A2A agents block")

    return create_deep_agent(
        model=model,
        system_prompt=prompt,
        subagents=[finops_spec],            # sync subagent — no graph_id/url
        tools=a2a_tools,                    # A2A remote-agent tools
        middleware=[A2ARemoteSchemaMiddleware()],  # adds a2a_remote_contexts field
        backend=_backend,
        skills=["/skills/research/"],
        checkpointer=checkpointer,
    )
