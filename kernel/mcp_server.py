"""Kernel's MCP server: desktop, system, timer, reminder and email tools for the voice session.

Speaks MCP over stdio (newline-delimited JSON-RPC) with no dependencies, so it
starts in milliseconds. Claude Code launches it; see claude_session.py.

Try it:  echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python3 kernel/mcp_server.py
"""
import json
import os
import sys
import traceback

# Run as a script: import the package from the repo root, not from kernel/.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[0] = ROOT

from kernel.tools import TOOLS, ToolError  # noqa: E402
from kernel.tools import desktop, mail, reminders, system, timers  # noqa: E402,F401  (registers tools)

PROTOCOL_VERSION = "2025-06-18"


def text_result(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def call(params: dict) -> dict:
    t = TOOLS.get(params.get("name", ""))
    if t is None:
        return text_result(f"Unknown tool {params.get('name')!r}", error=True)
    args = params.get("arguments") or {}
    try:
        return text_result(t.fn(**args) or "Done.")
    except ToolError as e:
        return text_result(str(e), error=True)
    except TypeError as e:
        return text_result(f"Bad arguments: {e}", error=True)
    except Exception as e:
        traceback.print_exc(file=sys.stderr)
        return text_result(f"Tool crashed: {e!r}", error=True)


def handle(msg: dict) -> dict | None:
    if "id" not in msg:
        return None  # a notification, e.g. notifications/initialized
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        result = {
            "protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "kernel", "version": "0.1.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [t.spec for t in TOOLS.values()]}
    elif method == "tools/call":
        result = call(params)
    else:
        return {"jsonrpc": "2.0", "id": msg["id"],
                "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


def main() -> None:
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            reply = handle(json.loads(line))
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None,
                     "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
