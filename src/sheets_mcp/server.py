"""The MCP tools."""
from __future__ import annotations

import sys
import time

from . import __version__
from .mcp import Server, ToolError
from .store import Store

INSTRUCTIONS = ("Local CSV/XLSX files loaded as SQLite tables (read-only). Call list_tables first, then "
                "describe_table, then query with SQLite SELECT syntax. Column names are lowercase snake_case.")


def build(store: Store, watch: bool = False, interval: float = 2.0) -> Server:
    """watch=True: before a tool runs, reload the tables if any file changed (checked at most
    once per `interval` seconds; a check only reads file sizes and modification times)."""
    srv = Server("sheets-mcp", __version__, INSTRUCTIONS)
    last = [float("-inf")]
    if watch:
        store.refresh()  # remember the current file state

    def fresh():
        if not watch or time.monotonic() - last[0] < interval:
            return
        last[0] = time.monotonic()
        changed = store.refresh()
        if changed:
            state = store.reload_error or f"reloaded, {len(store.tables)} tables"
            print(f"sheets-mcp: {', '.join(changed)}: {state}", file=sys.stderr)

    @srv.tool("list_tables", "List the tables loaded from local CSV/XLSX files with row counts and column names.",
              {"type": "object", "properties": {}, "additionalProperties": False})
    def list_tables():
        fresh()
        return store.list()

    @srv.tool("describe_table", "Show a table's columns (type, nulls, distinct count, min, max) and a few sample rows.",
              {"type": "object", "properties": {"table": {"type": "string"},
                                                 "sample_rows": {"type": "integer", "minimum": 0, "maximum": 50, "default": 5}},
               "required": ["table"], "additionalProperties": False})
    def describe_table(table, sample_rows=5):
        fresh()
        return store.describe(table, sample_rows)

    @srv.tool("query", "Run one read-only SQLite SELECT (or WITH ... SELECT) query over the loaded tables. "
                       "Results are capped; use aggregates and LIMIT for large tables.",
              {"type": "object", "properties": {"sql": {"type": "string", "description": "SQLite SELECT statement"},
                                                 "limit": {"type": "integer", "minimum": 1, "description": "max rows to return"}},
               "required": ["sql"], "additionalProperties": False})
    def query(sql, limit=None):
        fresh()
        try:
            res = store.query(sql, limit)
            if store.reload_error:
                res["warning"] = store.reload_error
            return res
        except ValueError as e:
            raise ToolError(str(e)) from None

    return srv
