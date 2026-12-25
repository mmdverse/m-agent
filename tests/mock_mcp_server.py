"""Real local MCP STDIO server used by integration tests."""
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("m-agent-test-server")


@mcp.tool()
def echo(text: str) -> str:
    """Echo the provided text."""
    return f"echo:{text}"


@mcp.tool()
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


if __name__ == "__main__":
    mcp.run()
