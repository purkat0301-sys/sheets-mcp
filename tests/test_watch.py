import json
import os
import subprocess
import sys
from pathlib import Path

from sheets_mcp.server import build
from sheets_mcp.store import Store

ROOT = Path(__file__).resolve().parents[1]


def call(srv, name, args, i=[100]):
    i[0] += 1
    r = srv.handle({"jsonrpc": "2.0", "id": i[0], "method": "tools/call", "params": {"name": name, "arguments": args}})
    return r["result"]


def bump(path: Path, text: str):
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # make the change visible on coarse clocks


def test_refresh_picks_up_changed_added_and_removed_files(tmp_path):
    (tmp_path / "a.csv").write_text("x\n1\n2\n", encoding="utf-8")
    s = Store()
    s.add_path(tmp_path)
    assert s.refresh() == []  # first call only remembers the state
    assert s.refresh() == []
    bump(tmp_path / "a.csv", "x,y\n1,a\n2,b\n3,c\n")
    assert s.refresh() == ["changed a.csv"]
    assert s.query("SELECT COUNT(*), MAX(y) FROM a")["rows"] == [[3, "c"]]
    (tmp_path / "b.csv").write_text("k\n9\n", encoding="utf-8")
    assert s.refresh() == ["added b.csv"] and set(s.tables) == {"a", "b"}
    (tmp_path / "a.csv").unlink()
    assert s.refresh() == ["removed a.csv"] and set(s.tables) == {"b"}


def test_unreadable_file_keeps_previous_tables_then_recovers(tmp_path):
    good = tmp_path / "book.xlsx"
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.append(["n"])
    wb.active.append([1])
    wb.save(good)
    s = Store()
    s.add_path(tmp_path)
    s.refresh()
    good.write_bytes(b"not a zip yet")  # e.g. a file still being written
    st = good.stat()
    os.utime(good, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert s.refresh() == ["changed book.xlsx"]
    assert "previous data kept" in s.reload_error
    assert s.query("SELECT n FROM book")["rows"] == [[1]]
    assert s.list()["warning"].startswith("reload failed")
    wb.active.append([2])
    wb.save(good)
    os.utime(good, ns=(st.st_atime_ns, st.st_mtime_ns + 9_000_000_000))
    assert s.refresh() == ["changed book.xlsx"] and s.reload_error == ""
    assert s.query("SELECT COUNT(*) FROM book")["rows"] == [[2]]


def test_single_file_path_can_disappear_and_come_back(tmp_path):
    f = tmp_path / "one.csv"
    f.write_text("v\n1\n", encoding="utf-8")
    s = Store()
    s.add_path(f)
    s.refresh()
    f.unlink()
    assert s.refresh() == ["removed one.csv"] and s.tables == {}
    f.write_text("v\n1\n2\n", encoding="utf-8")
    assert s.refresh() == ["added one.csv"] and s.tables["one"].rows == 2


def test_server_watch_reloads_before_tool_calls_and_respects_interval(tmp_path, capsys):
    f = tmp_path / "t.csv"
    f.write_text("v\n1\n", encoding="utf-8")
    s = Store()
    s.add_path(tmp_path)
    srv = build(s, watch=True, interval=0)
    bump(f, "v\n1\n2\n3\n")
    assert call(srv, "query", {"sql": "SELECT COUNT(*) FROM t"})["structuredContent"]["rows"] == [[3]]
    assert "changed t.csv: reloaded, 1 tables" in capsys.readouterr().err

    s2 = Store()
    s2.add_path(tmp_path)
    slow = build(s2, watch=True, interval=3600)
    call(slow, "list_tables", {})  # uses up the check for this interval
    bump(f, "v\n1\n")
    assert call(slow, "query", {"sql": "SELECT COUNT(*) FROM t"})["structuredContent"]["rows"] == [[3]]


def test_without_watch_nothing_reloads(tmp_path):
    f = tmp_path / "t.csv"
    f.write_text("v\n1\n", encoding="utf-8")
    s = Store()
    s.add_path(tmp_path)
    srv = build(s)
    bump(f, "v\n1\n2\n")
    assert call(srv, "query", {"sql": "SELECT COUNT(*) FROM t"})["structuredContent"]["rows"] == [[1]]


def test_serve_watch_over_stdio(tmp_path):
    f = tmp_path / "t.csv"
    f.write_text("v\n1\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_tables", "arguments": {}}}]
    out = subprocess.run([sys.executable, "-m", "sheets_mcp", "serve", str(tmp_path), "--watch", "--watch-interval", "0"],
                         input="\n".join(map(json.dumps, msgs)) + "\n", capture_output=True, text=True, env=env, timeout=30)
    assert "(watching for changes)" in out.stderr
    replies = [json.loads(x) for x in out.stdout.splitlines()]
    assert replies[1]["result"]["structuredContent"]["tables"][0]["rows"] == 1
