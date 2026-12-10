"""CI check of a built app: start its MCP server the way Claude Desktop does
and list the tools.   python packaging/smoke_mcp.py <command> [args...]"""
import asyncio
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def main(cmd, args):
    async with stdio_client(StdioServerParameters(command=cmd, args=args)) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        names = sorted(t.name for t in (await s.list_tools()).tools)
        print("tools:", ", ".join(names))
        assert "get_pages_to_translate" in names

asyncio.run(main(sys.argv[1], sys.argv[2:]))
