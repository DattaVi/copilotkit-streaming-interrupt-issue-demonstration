"""FinOps subagent — now a SYNCHRONOUS subagent of the supervisor's deep agent.

History:
  - v1: hand-rolled async subagent reachable over HTTP via the LangGraph
        SDK / Agent Protocol. Required server-side `/finops/*` routes,
        agent_threads/agent_runs bookkeeping tables, and a completion-notifier
        middleware to push results back. RETIRED.
  - v2 (this): a plain SubAgent spec the supervisor's deep agent dispatches
        to inline via its built-in `task` tool. No HTTP hop. Result flows
        back through the LLM call stack directly. We'll add a SEPARATE
        capability for remote (peer) agents via the A2A protocol — see
        the planned `agent/middleware/a2a_remote_agents.py`.

Exports:
  - `warmup_tools()`           — load MCP tools once at FastAPI startup
  - `get_finops_subagent()`    — returns the deepagents SubAgent spec
                                  (name, description, prompt, tools)
  - `StepLogger`               — LLM/tool-step callback (still useful)

Reference deepagents pattern: a sync SubAgent has no `graph_id`/`url`;
deepagents auto-injects `SubAgentMiddleware` which gives the parent a
`task(description, subagent_type=...)` tool that runs the subagent inline.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_mcp_adapters.tools import load_mcp_tools as adapter_load_mcp_tools

load_dotenv()
logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────────
#  StepLogger — visibility into LLM steps + tool calls inside any run.
#  Still used by server/ag_ui_endpoint.py for supervisor-side step logging.
# ──────────────────────────────────────────────────────────────────────────────

def _short(text: Any, n: int = 200) -> str:
    s = text if isinstance(text, str) else json.dumps(text, default=str)
    s = s.replace("\n", " ")
    return s if len(s) <= n else s[: n - 3] + "..."


class StepLogger(AsyncCallbackHandler):
    """LangChain callback that logs each LLM call and tool invocation."""

    def __init__(self, run_id: str, prefix: str = "FINOPS") -> None:
        super().__init__()
        self.tag = f"[{prefix}][run={run_id[:8]}]"
        self._llm_step = 0
        self._tool_step = 0

    async def on_chat_model_start(self, serialized, messages, **kwargs):
        self._llm_step += 1
        msgs = messages[0] if messages else []
        logger.info(
            f"{self.tag} step {self._llm_step}: LLM call ({len(msgs)} messages)"
        )

    async def on_llm_end(self, response, **kwargs):
        try:
            gen = response.generations[0][0]
            msg = getattr(gen, "message", None)
            tool_calls = getattr(msg, "tool_calls", None) or []
            content = getattr(msg, "content", "") or ""
            if tool_calls:
                names = [tc.get("name", "?") for tc in tool_calls]
                logger.info(
                    f"{self.tag} step {self._llm_step}: LLM end → tool_calls={names}"
                )
            else:
                logger.info(
                    f"{self.tag} step {self._llm_step}: LLM end → text={_short(content)}"
                )
        except Exception as e:
            logger.debug(f"{self.tag} on_llm_end log failed: {e}")

    async def on_tool_start(self, serialized, input_str, **kwargs):
        self._tool_step += 1
        name = (serialized or {}).get("name", "?")
        logger.info(
            f"{self.tag} tool#{self._tool_step} START name={name} "
            f"input={_short(input_str)}"
        )

    async def on_tool_end(self, output, **kwargs):
        logger.info(
            f"{self.tag} tool#{self._tool_step} END   output={_short(output)}"
        )

    async def on_tool_error(self, error, **kwargs):
        logger.error(
            f"{self.tag} tool#{self._tool_step} ERROR "
            f"{type(error).__name__}: {error}"
        )


# ──────────────────────────────────────────────────────────────────────────────
#  MCP tool loading
# ──────────────────────────────────────────────────────────────────────────────

FINOPS_MCP_CONFIG = {
    "url": "http://localhost:8888/mcp",
    "transport": "streamable_http",
    "timeout": timedelta(seconds=60),
    "sse_read_timeout": timedelta(seconds=1800),
}

_TOOL_DUMP_PATH = Path(__file__).parent.parent / "finops_tools.json"


async def get_finops_tools():
    """Load AWS WAR MCP tools. Returns [] if MCP server is unreachable."""
    try:
        logger.info("[FINOPS] Loading tools from AWS WAR MCP server...")
        tools = await adapter_load_mcp_tools(
            session=None,
            connection=dict(FINOPS_MCP_CONFIG),
            server_name="aws-war-mcp-server",
        )
        tools = tools[:50]
        _dump_tools(tools)
        logger.info(f"[FINOPS] Loaded {len(tools)} tools")
        return tools
    except Exception as e:
        logger.warning(
            f"[FINOPS] MCP unreachable ({type(e).__name__}: {e}). "
            "Running with LLM knowledge only."
        )
        return []


def _extract_args(tool) -> dict:
    schema = getattr(tool, "args_schema", None)
    if schema is not None:
        if hasattr(schema, "model_json_schema"):
            try:
                return schema.model_json_schema()
            except Exception:
                pass
        if isinstance(schema, dict):
            return schema
    args = getattr(tool, "args", None)
    if isinstance(args, dict):
        return args
    return {}


def _dump_tools(tools) -> None:
    dump = [
        {
            "name": getattr(t, "name", "?"),
            "type": type(t).__name__,
            "description": getattr(t, "description", "") or "",
            "args": _extract_args(t),
        }
        for t in tools
    ]
    try:
        _TOOL_DUMP_PATH.write_text(json.dumps(dump, indent=2, default=str))
    except Exception as e:
        logger.warning(f"[FINOPS] Failed to write tool dump: {e}")


# ──────────────────────────────────────────────────────────────────────────────
#  Prompt
# ──────────────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are the FinOps specialist for AWS cloud cost analysis and resource
optimisation using the AWS Well-Architected Review (WAR) framework.

## Auth
AWS account credentials are handled automatically by the MCP server. Do NOT
ask the user for account IDs, access keys, regions, or profiles.

## Tooling
You have direct access to AWS WAR MCP tools. Call them with the parameters
each tool's schema specifies. Do NOT fabricate data — if a tool fails or
returns nothing, say so explicitly in your report.

When the `execute` tool runs Python code, ALWAYS use Python syntax:
  - `True` / `False`  (NOT `true` / `false`)
  - `None`            (NOT `null`)
JSON-style literals will fail with `NameError`.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
OUTPUT FORMAT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Always produce:
1. Executive Summary
2. Key Findings (ranked by cost impact)
3. Detailed Analysis
4. Recommendations (with estimated savings where possible)
5. Next Steps
"""


# ──────────────────────────────────────────────────────────────────────────────
#  SubAgent spec — populated at startup once tools are loaded.
# ──────────────────────────────────────────────────────────────────────────────

_TOOLS_CACHE: list = []


async def warmup_tools() -> None:
    """Load MCP tools once at FastAPI startup. Reused by every subagent invocation."""
    global _TOOLS_CACHE
    _TOOLS_CACHE = await get_finops_tools()
    logger.info(
        f"[FINOPS] tool cache warmed: {len(_TOOLS_CACHE)} tool(s) ready for runs"
    )


def get_finops_subagent() -> dict:
    """Return the deepagents SubAgent spec for FinOps.

    Call `warmup_tools()` before this so tools are loaded. Returns a TypedDict-
    shaped dict that deepagents recognises as a SYNC subagent (no `graph_id` /
    `url`). The supervisor's auto-injected `task` tool dispatches to it inline.
    """
    # NOTE: deepagents 0.5.0a expects `system_prompt` (not `prompt`) in the
    # SubAgent TypedDict. Verified against:
    #   .venv/.../deepagents/middleware/subagents.py:_get_subagents()
    return {
        "name": "finops_agent",
        "description": (
            "FinOps specialist with access to AWS WAR MCP tools. Use for cost "
            "analysis, resource optimisation, Well-Architected reviews, "
            "rightsizing, and spend anomaly detection. Runs inline and returns "
            "the full report when complete."
        ),
        "system_prompt": SYSTEM_PROMPT,
        "tools": _TOOLS_CACHE,
    }
