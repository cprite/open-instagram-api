"""Smoke test without Instagram: the package installs, the MCP server starts over stdio and lists its tools,
and every tool and parameter has a description. Run: python tests/smoke_mcp.py"""
import asyncio
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = 33


async def main():
    # the installed command, not `python -m ...`: from the repo root that would import the source folder instead
    cmd = os.path.join(os.path.dirname(sys.executable), "open-instagram-api")
    params = StdioServerParameters(command=cmd, args=["mcp"],
                                   env={**os.environ, "IGDM_AUTOSTART": "0", "IGDM_HOME": os.path.abspath(os.environ.get("IGDM_HOME", ".ci-home"))})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
    problems = []
    if len(tools) != EXPECTED_TOOLS:
        problems.append(f"expected {EXPECTED_TOOLS} tools, got {len(tools)}")
    for t in tools:
        if len(t.description or "") < 40:
            problems.append(f"{t.name}: description too short")
        for name, schema in (t.inputSchema.get("properties") or {}).items():
            if not schema.get("description"):
                problems.append(f"{t.name}.{name}: no description")
        if t.annotations is None or t.annotations.readOnlyHint is None:
            problems.append(f"{t.name}: no read-only annotation")
    if problems:
        sys.exit("\n".join(problems))
    print(f"ok: {len(tools)} tools, all described")


asyncio.run(main())
