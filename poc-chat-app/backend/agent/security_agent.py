"""Security operations subagent.

A specialized agent for security scanning, vulnerability analysis, and
threat investigation. Runs as an async subagent under the supervisor —
the supervisor launches it as a background job and checks on it later.

This agent loads its tools dynamically from the HexStrikers SecOps MCP
server at startup. If the MCP server is unreachable, it falls back to
operating with LLM knowledge only.

Uses CompletionNotifierMiddleware to push a notification back to the
supervisor's thread when the scan finishes — no polling needed.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_core.runnables import RunnableConfig
from langchain_mcp_adapters.tools import load_mcp_tools as adapter_load_mcp_tools
from langchain_openai import ChatOpenAI

from agent.middleware.completion_notifier import build_completion_notifier

load_dotenv()

logger = logging.getLogger(__name__)

SECOPS_MCP_CONFIG = {
    "url": "http://localhost:8888/mcp",
    "transport": "streamable_http",
    "timeout": timedelta(seconds=60),
    "sse_read_timeout": timedelta(seconds=1800),
}


_TOOL_DUMP_PATH = Path(__file__).parent.parent / "secops_tools.json"


async def get_secops_tools():
    tools = await adapter_load_mcp_tools(
        session=None,
        connection=dict(SECOPS_MCP_CONFIG),
        server_name="hexstrikers-mcp-server",
    )
    tools = tools[:50]
    _dump_tools(tools)
    return tools


def _dump_tools(tools) -> None:
    """Write tool name, description, and args schema to secops_tools.json."""
    dump = []
    for tool in tools:
        schema = getattr(tool, "args_schema", None)
        if schema is not None:
            try:
                args = schema.model_json_schema()
            except Exception:
                args = {}
        else:
            args = {}
        dump.append({
            "name": tool.name,
            "description": tool.description,
            "args": args,
        })
    try:
        _TOOL_DUMP_PATH.write_text(json.dumps(dump, indent=2))
        logger.info(f"[SECURITY_AGENT] Tool dump written to {_TOOL_DUMP_PATH}")
    except Exception as e:
        logger.warning(f"[SECURITY_AGENT] Failed to write tool dump: {e}")


SYSTEM_PROMPT = """\
You are a security operations (SecOps) agent specializing in offensive and
defensive security tasks.

You have access to a suite of security tools via the HexStrikers MCP server.
Use them to carry out the task you've been given. Focus on:

1. Precision — run the right tool for the job; don't fire tools unnecessarily
2. Thoroughness — cover all relevant attack surfaces and vectors
3. Clarity — present findings in structured sections: Summary, Findings, Risk,
   Recommendations
4. Safety — never perform destructive actions on systems you do not own;
   always note when a finding requires manual verification
5. Context — explain what each finding means in plain English alongside the
   raw tool output

## Workflow
- Read the task from the supervisor carefully before choosing tools
- Call tools one at a time, analysing each result before proceeding
- Synthesise all findings into a concise final report when done
- If a tool fails or the MCP server is unreachable, note it and continue
  with available information

You are running as a background job. Take your time to be thorough — the
supervisor will collect your results when ready.
"""

model = ChatOpenAI(
    model="gpt-4o",
    temperature=0,
    api_key=os.environ.get("OPENAI_API_KEY"),
)


@contextlib.asynccontextmanager
async def graph(config: RunnableConfig):
    """Dynamic graph factory — loads SecOps MCP tools and wires completion notifier."""
    # Load MCP tools
    try:
        logger.info("[SECURITY_AGENT] Loading SecOps tools from MCP server...")
        tools = await get_secops_tools()
        logger.info(f"[SECURITY_AGENT] Loaded {len(tools)} tools: {[t.name for t in tools]}")
    except Exception as e:
        logger.warning(
            f"[SECURITY_AGENT] MCP server unreachable ({type(e).__name__}: {e}). "
            "Running with LLM knowledge only."
        )
        tools = []

    # Wire completion notifier — pushes result back to supervisor when done
    configurable = config.get("configurable", {})
    logger.info(f"[SECURITY_AGENT] parent_thread_id={configurable.get('parent_thread_id')}")
    logger.info(f"[SECURITY_AGENT] parent_assistant_id={configurable.get('parent_assistant_id')}")
    notifier = build_completion_notifier(
        parent_thread_id=configurable.get("parent_thread_id"),
        parent_assistant_id=configurable.get("parent_assistant_id"),
        subagent_name="security_agent",
    )

    yield create_agent(
        model=model,
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
        middleware=[notifier],
        name="security_agent",
    )
