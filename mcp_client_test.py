import os

import certifi
from dotenv import load_dotenv
from langchain_mcp_adapters.client import MultiServerMCPClient

# --- Environment setup -------------------------------------------------------
os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

load_dotenv()

TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
TAVILY_MCP_URL = f"https://mcp.tavily.com/mcp/?tavilyApiKey={TAVILY_API_KEY}"

# --- MCP client --------------------------------------------------------------
client = MultiServerMCPClient(
    {
        "tavily": {
            "transport": "streamable_http",
            "url": TAVILY_MCP_URL,
        },
    }
)

# Cached tavily_search tool object (populated lazily on first use)
tavily_search_tool = None


def _print_tools(tools) -> None:
    """Print the names of the available MCP tools."""
    print("\nAvailable MCP Tools:\n")
    for tool in tools:
        print(f"  - {tool.name}")


async def get_all_tools():
    """Fetch and print all tools exposed by the configured MCP servers."""
    tools = await client.get_tools()
    _print_tools(tools)
    return tools


async def get_tavily_search_tool():
    """Load and cache the `tavily_search` tool from the MCP server."""
    global tavily_search_tool

    if tavily_search_tool is not None:
        return tavily_search_tool

    tools = await client.get_tools()
    _print_tools(tools)

    tavily_search_tool = next(tool for tool in tools if tool.name == "tavily_search")
    return tavily_search_tool


async def tavily_mcp_search(query: str):
    """Run a Tavily web search via MCP. Used by backend.py."""
    tool = await get_tavily_search_tool()
    return await tool.ainvoke({"query": query})
