# ============================================================
# COMMENTED OUT — replaced by deepagents supervisor pattern.
# See agent/supervisor.py, agent/security_agent.py, agent/chat_agent.py
# and langgraph.json at the backend root.
# ============================================================

# import logging
# import os
# from typing import Any
#
# from langgraph.graph import StateGraph, START
# from langgraph.checkpoint.memory import MemorySaver
# from langgraph.prebuilt import ToolNode, tools_condition
# from langchain_openai import ChatOpenAI
# from dotenv import load_dotenv
# load_dotenv()
# from copilotkit import CopilotKitState
# import os
#
# from .tools import echo_tool, get_time_tool, add_numbers, get_secops_tools
#
# logger = logging.getLogger(__name__)
#
# BASIC_TOOLS = [echo_tool, get_time_tool, add_numbers]
#
# llm = ChatOpenAI(
#     model="gpt-4o-mini",
#     streaming=True,
#     api_key=os.environ.get("OPENAI_API_KEY"),
# )
#
#
# class AgentState(CopilotKitState):
#     pass
#
#
# async def get_agent(checkpointer: Any = None):
#     """
#     Build the agent graph, loading secops MCP tools at startup.
#     Falls back to basic tools only if the MCP server is unreachable.
#     """
#     effective_checkpointer = checkpointer or MemorySaver()
#
#     # Load secops tools — fall back gracefully if MCP server is not running
#     try:
#         logger.info("[SECOPS] Attempting to load tools from MCP server...")
#         secops_tools = await get_secops_tools()
#         logger.info(f"[SECOPS] Successfully loaded {len(secops_tools)} tools")
#         for t in secops_tools:
#             logger.info(f"[SECOPS]   tool: {t.name}")
#     except Exception as e:
#         logger.error(f"[SECOPS] Failed to load tools — type={type(e).__name__} error={e}", exc_info=True)
#         secops_tools = []
#
#     all_tools = BASIC_TOOLS + secops_tools
#     logger.info(f"Agent binding {len(all_tools)} total tools: {[t.name for t in all_tools]}")
#
#     llm_with_tools = llm.bind_tools(all_tools)
#
#     async def call_model(state: AgentState):
#         response = await llm_with_tools.ainvoke(state["messages"])
#         return {"messages": [response]}
#
#     builder = StateGraph(AgentState)
#     builder.add_node("agent", call_model)
#     builder.add_node("tools", ToolNode(all_tools))
#
#     builder.add_edge(START, "agent")
#     builder.add_conditional_edges("agent", tools_condition)
#     builder.add_edge("tools", "agent")
#
#     return builder.compile(checkpointer=effective_checkpointer)
