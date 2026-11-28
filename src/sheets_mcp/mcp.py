"""Minimal MCP stdio server: newline-delimited JSON-RPC 2.0, tools only, no dependencies."""
from __future__ import annotations

import json
import sys
import traceback
from typing import Callable

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


class ToolError(Exception):
    """Raised by a tool for an expected, user-facing error (returned with isError: true)."""


class Server:
    def __init__(self, name: str, version: str, instructions: str = ""):
        self.name, self.version, self.instructions = name, version, instructions
        self.tools: dict[str, tuple[dict, Callable]] = {}

    def tool(self, name: str, description: str, schema: dict, read_only: bool = True):
        def deco(fn):
            self.tools[name] = ({"name": name, "description": description, "inputSchema": schema,
                                 "annotations": {"readOnlyHint": read_only, "openWorldHint": False}}, fn)
            return fn
        return deco

    def handle(self, msg: dict) -> dict | None:
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:  # notification
            return None
        try:
            if method == "initialize":
                asked = (msg.get("params") or {}).get("protocolVersion")
                result = {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": self.name, "version": self.version}}
                if self.instructions:
                    result["instructions"] = self.instructions
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [t[0] for t in self.tools.values()]}
            elif method == "tools/call":
                params = msg.get("params") or {}
                name = params.get("name")
                if name not in self.tools:
                    return _err(mid, -32602, f"unknown tool: {name}")
                try:
                    data = self.tools[name][1](**(params.get("arguments") or {}))
                    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1, default=str)
                    result = {"content": [{"type": "text", "text": text}], "isError": False}
                    if isinstance(data, dict):
                        result["structuredContent"] = data
                except (ToolError, TypeError, ValueError) as e:
                    result = {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}
            else:
                return _err(mid, -32601, f"method not found: {method}")
        except Exception as e:  # pragma: no cover - defensive
            traceback.print_exc(file=sys.stderr)
            return _err(mid, -32603, str(e))
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def run(self, stdin=None, stdout=None) -> None:
        stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                reply = _err(None, -32700, "parse error")
            else:
                reply = self.handle(msg) if isinstance(msg, dict) else _err(None, -32600, "invalid request")
            if reply is not None:
                stdout.write(json.dumps(reply, ensure_ascii=False, default=str) + "\n")
                stdout.flush()


def _err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}
