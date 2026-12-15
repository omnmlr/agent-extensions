"""Optional black-box check with an installed MCP Python SDK (no provider requests).

Run from the repository root with: python -I tests/sdk_smoke.py
Use --python to check an installed wheel in a separate fresh virtual environment.
"""

import argparse
import asyncio
import json
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(interpreter: str | None) -> None:
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as temporary:
        state = Path(temporary) / "no-state"
        env = {"AGENT_EXTENSIONS_STATE_DIR": str(state), "PYTHONDONTWRITEBYTECODE": "1"}
        options = ["-I"] if interpreter else []
        if not interpreter:
            env["PYTHONPATH"] = str(root / "src")
        server = StdioServerParameters(
            command=interpreter or sys.executable,
            args=[*options, "-B", "-m", "agent_extensions", "mcp"],
            cwd=temporary,
            env=env,
        )
        async with stdio_client(server) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                initialized = await session.initialize()
                listing = await session.list_tools()
                names = [item.name for item in listing.tools]
                if names != ["ae_capabilities"]:
                    raise ValueError("Unexpected tool surface")
                response = await session.call_tool("ae_capabilities", arguments={})
                if response.isError or not response.structuredContent:
                    raise ValueError("Tool did not return structured content")
                snapshot = json.loads(response.content[0].text)
                if snapshot != response.structuredContent or snapshot["name"] != "agent-extensions":
                    raise ValueError("Inconsistent discovery response")
                if "mcp" not in snapshot["commands"] or state.exists():
                    raise ValueError("Invalid discovery result or unexpected state directory")
                print(json.dumps({
                    "client_sdk": version("mcp"),
                    "protocol": initialized.protocolVersion,
                    "tools": names,
                    "command_count": len(snapshot["commands"]),
                    "source": "wheel" if interpreter else "checkout",
                }))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", help="Absolute path to Python with Agent Extensions installed.")
    asyncio.run(asyncio.wait_for(run(parser.parse_args().python), timeout=20))
