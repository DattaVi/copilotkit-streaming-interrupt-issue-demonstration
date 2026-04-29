"""Supervisor agent with an inline (sync) FinOps subagent.

This module exposes `build_graph(checkpointer)` (async) which:
  1. Loads AWS WAR MCP tools at startup
  2. Builds a sync FinOps SubAgent spec with those tools attached
  3. Compiles the supervisor deep agent with the subagent inline
  4. Returns the compiled graph for FastAPI to reuse across requests

The FinOps subagent runs synchronously: when the supervisor delegates
to it, control blocks until it returns. Long analyses tie up the
HTTP stream — acceptable trade-off vs. the async-subagent complexity.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

# agent/ on path (kept for any local imports)
sys.path.insert(0, os.path.dirname(__file__))

from dotenv import load_dotenv
from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from deepagents.middleware.subagents import SubAgent
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_mcp_adapters.tools import load_mcp_tools as adapter_load_mcp_tools

load_dotenv()

logger = logging.getLogger(__name__)


# ── MCP config ────────────────────────────────────────────────────────────────
FINOPS_MCP_CONFIG = {
    "url": "http://localhost:8888/mcp",
    "transport": "streamable_http",
    "timeout": timedelta(seconds=60),
    "sse_read_timeout": timedelta(seconds=1800),
}

_TOOL_DUMP_PATH = Path(__file__).parent.parent / "finops_tools.json"


async def get_finops_tools():
    """Load AWS WAR MCP tools. Returns [] if the MCP server is unreachable."""
    try:
        logger.info("[SUPERVISOR] Loading FinOps MCP tools...")
        tools = await adapter_load_mcp_tools(
            session=None,
            connection=dict(FINOPS_MCP_CONFIG),
            server_name="aws-war-mcp-server",
        )
        tools = tools[:50]
        _dump_tools(tools)
        logger.info(f"[SUPERVISOR] Loaded {len(tools)} FinOps tools")
        return tools
    except Exception as e:
        logger.warning(
            f"[SUPERVISOR] MCP server unreachable ({type(e).__name__}: {e}). "
            "FinOps subagent will run with LLM knowledge only."
        )
        return []


def _extract_args_schema(tool) -> dict:
    schema = getattr(tool, "args_schema", None)
    if schema is not None:
        if hasattr(schema, "model_json_schema"):
            try:
                return schema.model_json_schema()
            except Exception:
                pass
        if hasattr(schema, "schema"):
            try:
                return schema.schema()
            except Exception:
                pass
        if isinstance(schema, dict):
            return schema
    args = getattr(tool, "args", None)
    if isinstance(args, dict):
        return args
    for attr in ("tool_call_schema", "input_schema", "inputSchema"):
        val = getattr(tool, attr, None)
        if isinstance(val, dict):
            return val
        if val is not None and hasattr(val, "model_json_schema"):
            try:
                return val.model_json_schema()
            except Exception:
                pass
    return {}


def _dump_tools(tools) -> None:
    """Write tool name/description/args to finops_tools.json for inspection."""
    dump = []
    for tool in tools:
        dump.append({
            "name": getattr(tool, "name", "(unnamed)"),
            "type": type(tool).__name__,
            "description": getattr(tool, "description", "") or "",
            "args": _extract_args_schema(tool),
        })
    try:
        _TOOL_DUMP_PATH.write_text(json.dumps(dump, indent=2, default=str))
    except Exception as e:
        logger.warning(f"[SUPERVISOR] Failed to write tool dump: {e}")


# ── Prompts ────────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """\
You are the main supervisor agent for a FinOps platform.
You are both a cloud cost research expert and an orchestrator for AWS analysis.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SYNC SUBAGENT — finops_agent
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
A FinOps specialist with access to AWS WAR MCP tools (cost analysis,
resource optimisation, Well-Architected reviews, rightsizing, spend
anomaly detection). Runs inline and returns results directly.
AWS account credentials are handled automatically by the MCP server — do
NOT ask the user for account IDs, access keys, or regions.

Use `task(subagent="finops_agent", ...)` to delegate.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
DIRECT RESPONSE — research & general chat (handled by you)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Handle these yourself using your knowledge and filesystem tools:
- AWS cost concepts, pricing explanations, service comparisons
- FinOps best practices, tagging strategies, budget planning
- Summarising analysis results, general conversation

## Routing guide:
- AWS cost analysis, resource optimisation, Well-Architected review, rightsizing
  → delegate to finops_agent (sync)
- Knowledge questions, pricing queries, best practice explanations
  → answer directly yourself
- Summarise/explain analysis results
  → answer directly yourself

## Important rules:
- Never ask for AWS credentials or account details — the MCP server handles auth
- For research, use filesystem tools to write structured notes when helpful
"""

FINOPS_SUBAGENT_SYSTEM_PROMPT = """\
You are a FinOps agent specialising in AWS cloud cost analysis and
resource optimisation using the AWS Well-Architected Review (WAR) framework.

## Auth
AWS account credentials are handled automatically by the MCP server. Do NOT
ask the user for account IDs, access keys, regions, or profiles.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TOOL DISCOVERY — how to find and call AWS tools
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
You have THREE meta-tools that give you access to the full AWS tool catalog:

  1. `search(query, detail, tags)`  → discover tools
  2. `get_schema(tool_name)`        → get full params for a tool
  3. `execute(tool_name, params)`   → actually run the tool

### Workflow (follow this order strictly):

1. Start with `search` to discover tools. Use a plain-language query that
   describes the task (e.g. "check S3 encryption", "list unused EBS volumes",
   "get monthly cost by service"). This is the PRIMARY entry point — always
   start here.

2. For the `detail` parameter:
     - First call: `detail="brief"` → cheap, returns names + short descriptions
     - Second call (only for tools you plan to use): `detail="detailed"` or
       `detail="full"` → richer info

3. The `tags` parameter is a SOFT filter. Do NOT rely on it heavily. If a
   tag-filtered search returns nothing, retry WITHOUT the `tags` filter.

4. Prefer MULTIPLE SMALL searches over one broad one.

5. Once you've identified the tools you want, call `get_schema(tool_name)`
   to see exact parameters, then `execute(tool_name, params)` to run them.

6. Call tools one at a time and analyse each result before the next call.

### Common mistakes to avoid:
- Do NOT call `search` with one giant query hoping to find everything.
- Do NOT skip `search` and try to call AWS tools directly.
- Do NOT assume what parameters a tool takes — always use `get_schema` first.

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


FINOPS_SUBAGENT_SPEC: dict = {
    "name": "finops_agent",
    "description": (
        "FinOps specialist with AWS WAR MCP tools. Use for cost analysis, "
        "resource optimisation, Well-Architected reviews, rightsizing, and "
        "spend anomaly detection. Runs synchronously."
    ),
    "system_prompt": FINOPS_SUBAGENT_SYSTEM_PROMPT,
}


# ── Backend & model ───────────────────────────────────────────────────────────
_AGENT_DIR = Path(__file__).parent
_backend = FilesystemBackend(root_dir=str(_AGENT_DIR), virtual_mode=True)

model = ChatGoogleGenerativeAI(
    model="gemini-2.5-flash",
    temperature=0,
    google_api_key=os.environ.get("GOOGLE_API_KEY"),
)


# ── Graph factory ─────────────────────────────────────────────────────────────
async def build_graph(checkpointer: Any | None = None):
    """Build and compile the supervisor with the inline FinOps subagent.

    Loads MCP tools, attaches them to the SubAgent spec, then compiles
    the deep agent. Called once at FastAPI startup.
    """
    tools = await get_finops_tools()
    finops_subagent: SubAgent = {**FINOPS_SUBAGENT_SPEC, "tools": tools}

    if checkpointer is not None:
        logger.info("[SUPERVISOR] Building graph with PostgreSQL checkpointer")
    else:
        logger.info("[SUPERVISOR] Building graph without checkpointer (in-memory)")

    return create_deep_agent(
        model=model,
        system_prompt=SYSTEM_PROMPT,
        subagents=[finops_subagent],
        backend=_backend,
        skills=["/skills/research/"],
        checkpointer=checkpointer,
    )
