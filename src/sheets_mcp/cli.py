"""sheets-mcp command line."""
from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .server import build
from .store import Store


def _table(cols, rows) -> str:
    cells = [[("" if v is None else f"{v:g}" if isinstance(v, float) else str(v)) for v in r] for r in rows]
    w = [max([len(c)] + [len(r[i]) for r in cells]) for i, c in enumerate(cols)]
    num = [all(isinstance(r[i], (int, float)) or r[i] is None for r in rows) for i in range(len(cols))]
    fmt = lambda vals: "  ".join(v.rjust(w[i]) if num[i] else v.ljust(w[i]) for i, v in enumerate(vals))
    return "\n".join([fmt(cols), fmt(["-" * x for x in w])] + [fmt(r) for r in cells])


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="sheets-mcp", description="Read-only SQL over local CSV/XLSX files, as an MCP server.")
    p.add_argument("--version", action="version", version=f"sheets-mcp {__version__}")
    sub = p.add_subparsers(dest="cmd")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("paths", nargs="+", help="CSV/XLSX files or folders")
    common.add_argument("--max-rows", type=int, default=500, help="row cap per query (default 500)")
    common.add_argument("--timeout", type=float, default=5.0, help="seconds per query (default 5)")
    sv = sub.add_parser("serve", parents=[common], help="run the MCP server on stdio")
    sv.add_argument("--watch", action="store_true", help="reload tables when the files change (checked before tool calls)")
    sv.add_argument("--watch-interval", type=float, default=2.0, help="min seconds between file checks (default 2)")
    sub.add_parser("tables", parents=[common], help="list the tables that would be served")
    q = sub.add_parser("query", parents=[common], help="run one SELECT from the terminal")
    q.add_argument("--sql", required=True)
    q.add_argument("--json", action="store_true")
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in ("serve", "tables", "query", "-h", "--help", "--version"):
        argv.insert(0, "serve")  # `sheets-mcp ./data` == `sheets-mcp serve ./data`
    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return 2
    store = Store(max_rows=a.max_rows, timeout=a.timeout)
    try:
        for path in a.paths:
            store.add_path(path)
    except (OSError, RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.cmd == "serve":
        print(f"sheets-mcp {__version__}: {len(store.tables)} tables loaded" + (" (watching for changes)" if a.watch else ""),
              file=sys.stderr)
        build(store, watch=a.watch, interval=max(0.0, a.watch_interval)).run()
        return 0
    if a.cmd == "tables":
        for t in store.tables.values():
            print(f"{t.name:<24} {t.rows:>7} rows  from {t.source}")
            print("    " + ", ".join(f"{c} {ty.lower()}" for c, ty in zip(t.columns, t.types)))
        return 0
    try:
        res = store.query(a.sql)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(res, indent=1, default=str))
    else:
        print(_table(res["columns"], res["rows"]))
        print(f"\n{res['row_count']} rows" + (" (truncated)" if res["truncated"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
