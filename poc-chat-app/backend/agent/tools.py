from datetime import datetime, timedelta
from langchain_core.tools import tool
from langchain_mcp_adapters.tools import load_mcp_tools as adapter_load_mcp_tools


SECOPS_MCP_CONFIG = {
    "hexstrikers-mcp-server": {
        "url": "http://localhost:8001/mcp",
        "transport": "streamable_http",
        "timeout": timedelta(seconds=60),
        "sse_read_timeout": timedelta(seconds=1800),
    },
}


async def get_secops_tools():
    secops_tools = await adapter_load_mcp_tools(
        session=None,
        connection=dict(SECOPS_MCP_CONFIG["hexstrikers-mcp-server"]),
        server_name="hexstrikers-mcp-server",
    )
    return secops_tools[:50]


@tool
def echo_tool(message: str) -> str:
    """Echoes the provided message back to the user."""
    return f"Echo: {message}"


@tool
def get_time_tool() -> str:
    """Returns the current date and time."""
    return f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"


@tool
def add_numbers(a: float, b: float) -> str:
    """Adds two numbers and returns the result."""
    result = a + b
    return f"{a} + {b} = {result}"
