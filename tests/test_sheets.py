import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sheets_mcp.cli import main
from sheets_mcp.server import build
from sheets_mcp.store import Store, ident

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "examples" / "data"


@pytest.fixture
def store():
    s = Store()
    s.add_path(DATA)
    return s


def test_loading_names_and_types(store):
    assert set(store.tables) == {"orders", "catalog_products", "catalog_suppliers"}
    o = store.tables["orders"]
    assert o.rows == 240 and o.columns[:2] == ["order_id", "order_date"]
    assert dict(zip(o.columns, o.types))["qty"] == "INTEGER"
    assert dict(zip(o.columns, o.types))["unit_price"] == "REAL"
    assert store.tables["catalog_suppliers"].columns[-1] == "lead_time_days"
    assert ident("2024 Sales (EUR)") == "_2024_sales_eur"


def test_join_query(store):
    r = store.query("SELECT p.category, SUM(o.qty) u FROM orders o JOIN catalog_products p USING (sku) "
                    "GROUP BY 1 ORDER BY u DESC")
    assert r["columns"] == ["category", "u"] and r["rows"][0] == ["Apparel", 263]
    assert sum(x[1] for x in r["rows"]) == store.query("SELECT SUM(qty) FROM orders")["rows"][0][0]


@pytest.mark.parametrize("sql", ["DELETE FROM orders", "DROP TABLE orders", "UPDATE orders SET qty = 0",
                                 "WITH x AS (SELECT 1) DELETE FROM orders", "PRAGMA table_info(orders)",
                                 "ATTACH DATABASE 'x.db' AS x", "SELECT 1; DROP TABLE orders",
                                 "SELECT * FROM pragma_table_info('orders')", "CREATE TABLE t (a)"])
def test_writes_and_tricks_are_rejected(store, sql):
    with pytest.raises(ValueError):
        store.query(sql)
    assert store.query("SELECT COUNT(*) FROM orders")["rows"] == [[240]]


def test_row_cap_and_timeout():
    s = Store(max_rows=10, timeout=0.2)
    s.add_path(DATA / "orders.csv")
    r = s.query("SELECT * FROM orders")
    assert r["row_count"] == 10 and r["truncated"] is True
    assert s.query("SELECT * FROM orders", limit=3)["row_count"] == 3
    t = time.monotonic()
    with pytest.raises(ValueError, match="timed out"):
        s.query("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT COUNT(*) FROM c")
    assert time.monotonic() - t < 3


def test_csv_quirks(tmp_path):
    (tmp_path / "eu.csv").write_text("Name;Zip;Amount\nA;01234;10\nB;;\nC;99999;7\n", encoding="utf-8")
    (tmp_path / "eu2.csv").write_bytes("id,city\n1,K\xf6ln\n".encode("cp1252"))
    (tmp_path / "ragged.csv").write_text("a,a,\n1,2,3,4\n", encoding="utf-8")
    s = Store()
    s.add_path(tmp_path)
    eu = s.describe("eu")
    types = {c["name"]: c["type"] for c in eu["columns"]}
    assert types == {"name": "TEXT", "zip": "TEXT", "amount": "INTEGER"}  # leading zero kept as text
    assert s.query("SELECT zip FROM eu WHERE name = 'A'")["rows"] == [["01234"]]
    assert eu["columns"][2]["nulls"] == 1
    assert s.query("SELECT city FROM eu2")["rows"] == [["K\u00f6ln"]]
    assert s.tables["ragged"].columns == ["a", "a_2", "col_3", "col_4"] and s.tables["ragged"].notes


def test_describe_unknown(store):
    with pytest.raises(ValueError, match="unknown table"):
        store.describe("nope")


def test_server_handle(store):
    srv = build(store)
    init = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [t["name"] for t in srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]]
    assert names == ["list_tables", "describe_table", "query"]
    ok = srv.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "query", "arguments": {"sql": "SELECT COUNT(*) n FROM orders"}}})
    assert ok["result"]["structuredContent"]["rows"] == [[240]] and not ok["result"]["isError"]
    bad = srv.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                      "params": {"name": "query", "arguments": {"sql": "DELETE FROM orders"}}})
    assert bad["result"]["isError"] is True
    assert srv.handle({"jsonrpc": "2.0", "id": 5, "method": "nope"})["error"]["code"] == -32601


def test_stdio_handshake_subprocess():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_tables", "arguments": {}}}]
    out = subprocess.run([sys.executable, "-m", "sheets_mcp", str(DATA)], input="\n".join(map(json.dumps, msgs)) + "\n",
                         capture_output=True, text=True, env=env, timeout=30)
    replies = [json.loads(line) for line in out.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3]
    assert replies[0]["result"]["serverInfo"]["name"] == "sheets-mcp"
    assert len(replies[2]["result"]["structuredContent"]["tables"]) == 3
    assert "3 tables loaded" in out.stderr


def test_cli(capsys):
    assert main(["tables", str(DATA)]) == 0
    assert "catalog_suppliers" in capsys.readouterr().out
    assert main(["query", str(DATA), "--sql", "SELECT COUNT(*) AS n FROM orders", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["rows"] == [[240]]
    assert main(["query", str(DATA), "--sql", "DELETE FROM orders"]) == 1
    assert main(["tables", "/no/such/path"]) == 2
