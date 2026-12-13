"""Tool registry for Kernel's MCP server, plus shared helpers.

Each tool is a plain function returning a short string; raise ToolError for a
failure the model should see. Registered with @tool and served by mcp_server.
"""
import subprocess
from dataclasses import dataclass
from typing import Callable


class ToolError(Exception):
    """A failure to report back to the model as the tool's result."""


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    fn: Callable[..., str]

    @property
    def spec(self) -> dict:
        return {"name": self.name, "description": self.description,
                "inputSchema": self.schema}


TOOLS: dict[str, Tool] = {}


def tool(description: str, properties: dict | None = None, required: tuple = ()):
    def register(fn):
        TOOLS[fn.__name__] = Tool(
            fn.__name__, description,
            {"type": "object", "properties": properties or {},
             "required": list(required)},
            fn,
        )
        return fn
    return register


def run(cmd: list[str], timeout: float = 10, check: bool = True) -> str:
    """Run a command and return its stdout. stdin is closed: ours is the MCP pipe."""
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=timeout)
    except FileNotFoundError:
        raise ToolError(f"{cmd[0]} is not installed")
    except subprocess.TimeoutExpired:
        raise ToolError(f"{cmd[0]} timed out")
    if check and p.returncode:
        raise ToolError((p.stderr or p.stdout).strip() or f"{cmd[0]} failed")
    return p.stdout.strip()
