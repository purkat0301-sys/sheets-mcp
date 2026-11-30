"""Load CSV / XLSX files into an in-memory SQLite database and query it read-only."""
from __future__ import annotations

import csv
import io
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

SUFFIXES = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm"}
ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)}
NUM = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")
INT = re.compile(r"^-?\d+$")


def ident(name: str) -> str:
    s = re.sub(r"[^0-9a-zA-Z_]+", "_", name.strip()).strip("_").lower() or "col"
    return "_" + s if s[0].isdigit() else s


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


@dataclass
class Table:
    name: str
    source: str
    columns: list[str]
    types: list[str]
    original: list[str]
    rows: int
    notes: list[str] = field(default_factory=list)


def _infer(values: list[str]) -> str:
    seen = [v for v in values if v != ""]
    if not seen:
        return "TEXT"
    if any(re.match(r"^-?0\d", v) for v in seen):  # zip codes, IDs with leading zeros
        return "TEXT"
    if all(INT.match(v) for v in seen):
        return "INTEGER"
    if all(NUM.match(v) for v in seen):
        return "REAL"
    return "TEXT"


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.isoformat(sep=" ") if (v.hour or v.minute or v.second) else v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _unique(names: list[str]) -> list[str]:
    out, seen = [], {}
    for n in names:
        base = ident(n)
        k = base
        while k in seen:
            seen[base] += 1
            k = f"{base}_{seen[base]}"
        seen.setdefault(k, 1)
        out.append(k)
    return out


def read_csv(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:20000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
    return [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]


def read_xlsx(path: Path) -> dict[str, list[list[str]]]:
    try:
        import openpyxl
    except ImportError:  # pragma: no cover
        raise RuntimeError("XLSX support needs openpyxl: pip install 'sheets-mcp[xlsx]'") from None
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = {}
    for ws in wb.worksheets:
        rows = [[_cell(c) for c in r] for r in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(r)]
        if rows:
            out[ws.title] = rows
    wb.close()
    return out


def _wanted(f: Path) -> bool:
    return f.is_file() and f.suffix.lower() in SUFFIXES and not f.name.startswith(("~$", "."))


def _files_under(p: Path) -> list[Path]:
    if p.is_dir():
        return [f for f in sorted(p.rglob("*")) if _wanted(f)]
    return [p] if p.is_file() else []


def _signature(files) -> dict[str, tuple[int, int]]:
    sig = {}
    for f in files:
        try:
            st = f.stat()
        except OSError:  # removed between listing and stat
            continue
        sig[str(f)] = (st.st_mtime_ns, st.st_size)
    return sig


class Store:
    def __init__(self, max_rows: int = 500, timeout: float = 5.0):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.tables: dict[str, Table] = {}
        self.max_rows, self.timeout = max_rows, timeout
        self.roots: list[Path] = []
        self.loaded_at = time.time()
        self.reload_error = ""

    # loading -------------------------------------------------------------
    def add_path(self, path) -> list[str]:
        p = Path(path).expanduser()
        if p.is_dir():
            self.roots.append(p)
            added = []
            for f in _files_under(p):
                added += self.add_file(f, prefix=p)
            return added
        if not p.exists():
            raise FileNotFoundError(f"not found: {p}")
        self.roots.append(p)
        return self.add_file(p)

    # reloading -----------------------------------------------------------
    def snapshot(self) -> dict[str, tuple[int, int]]:
        """(mtime, size) of every file the loaded paths cover right now."""
        files = []
        for r in self.roots:
            files += _files_under(r)
        return _signature(files)

    def changes(self, before: dict, after: dict) -> list[str]:
        out = [f"added {Path(f).name}" for f in after if f not in before]
        out += [f"removed {Path(f).name}" for f in before if f not in after]
        out += [f"changed {Path(f).name}" for f in after if f in before and after[f] != before[f]]
        return out

    def refresh(self) -> list[str]:
        """Reload every table if any file was added, removed or changed since the last load.

        Returns what changed ([] if nothing). If a file cannot be read (for example while it is
        still being written), the previous tables stay in place and `reload_error` says why;
        the next call tries again."""
        if not hasattr(self, "_sig"):
            self._sig = self.snapshot()
            return []
        now = self.snapshot()
        if now == self._sig:
            return []
        changed = self.changes(self._sig, now)
        fresh = Store(self.max_rows, self.timeout)
        try:
            for r in self.roots:
                if r.exists():
                    fresh.add_path(r)
                else:
                    fresh.roots.append(r)  # keep watching a file that may come back
        except Exception as e:  # noqa: BLE001 - any reader error keeps the old data
            fresh.db.close()
            self.reload_error = f"reload failed, previous data kept: {e}"
            return changed
        old = self.db
        self.db, self.tables, self.loaded_at = fresh.db, fresh.tables, time.time()
        self._sig, self.reload_error = now, ""
        old.close()
        return changed

    def add_file(self, f: Path, prefix: Path | None = None) -> list[str]:
        rel = f.relative_to(prefix).with_suffix("") if prefix else Path(f.stem)
        base = ident("_".join(rel.parts))
        if f.suffix.lower() in (".xlsx", ".xlsm"):
            sheets = read_xlsx(f)
            return [self._create(base if len(sheets) == 1 else f"{base}_{ident(s)}", f"{f.name} [{s}]", rows)
                    for s, rows in sheets.items()]
        return [self._create(base, f.name, read_csv(f))]

    def _create(self, name: str, source: str, rows: list[list[str]]) -> str:
        k, n = name, 1
        while k in self.tables:
            n += 1
            k = f"{name}_{n}"
        header, body = (rows[0], rows[1:]) if rows else ([], [])
        width = max([len(header)] + [len(r) for r in body]) if rows else 0
        header = header + [f"col_{i + 1}" for i in range(len(header), width)]
        cols = _unique([h or f"col_{i + 1}" for i, h in enumerate(header)])
        body = [(r + [""] * width)[:width] for r in body]
        types = [_infer([r[i] for r in body]) for i in range(width)]
        notes = []
        if any(len(r) != len(rows[0]) for r in rows[1:]):
            notes.append("some rows had a different number of fields")
        self.db.execute(f"CREATE TABLE {quote(k)} ({', '.join(f'{quote(c)} {t}' for c, t in zip(cols, types))})")

        def conv(v, t):
            if v == "":
                return None
            return int(v) if t == "INTEGER" else float(v) if t == "REAL" else v
        self.db.executemany(f"INSERT INTO {quote(k)} VALUES ({', '.join('?' * width)})",
                            [[conv(v, t) for v, t in zip(r, types)] for r in body])
        self.tables[k] = Table(k, source, cols, types, header, len(body), notes)
        return k

    # querying ------------------------------------------------------------
    def _guard(self, action, *_):
        return sqlite3.SQLITE_OK if action in ALLOWED else sqlite3.SQLITE_DENY

    def query(self, sql: str, limit: int | None = None) -> dict:
        sql = sql.strip().rstrip(";").strip()
        if not sql:
            raise ValueError("empty query")
        if not re.match(r"(?is)^(select|with)\b", sql):
            raise ValueError("only SELECT (or WITH ... SELECT) queries are allowed")
        limit = max(1, min(int(limit or self.max_rows), self.max_rows))
        deadline = time.monotonic() + self.timeout
        self.db.set_authorizer(self._guard)
        self.db.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
        try:
            cur = self.db.execute(sql)
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(limit + 1)
        except (sqlite3.DatabaseError, sqlite3.ProgrammingError, sqlite3.Warning) as e:  # Warning: py<=3.11 multi-statement
            msg = "query timed out" if "interrupted" in str(e) else str(e)
            if "one statement" in msg:
                msg = "one statement per call"
            if "not authorized" in msg:
                msg = "not allowed: the database is read-only and only SELECT is permitted"
            raise ValueError(msg) from None
        finally:
            self.db.set_authorizer(None)
            self.db.set_progress_handler(None, 0)
        truncated = len(rows) > limit
        return {"columns": cols, "rows": [list(r) for r in rows[:limit]], "row_count": min(len(rows), limit),
                "truncated": truncated}

    def describe(self, table: str, sample: int = 5) -> dict:
        t = self.tables.get(table)
        if not t:
            raise ValueError(f"unknown table {table!r}; tables: {', '.join(self.tables) or '(none)'}")
        cols = []
        for c, ty, orig in zip(t.columns, t.types, t.original):
            q = quote(c)
            nulls, distinct, lo, hi = self.db.execute(
                f"SELECT SUM({q} IS NULL), COUNT(DISTINCT {q}), MIN({q}), MAX({q}) FROM {quote(t.name)}").fetchone()
            cols.append({"name": c, "original": orig, "type": ty, "nulls": nulls or 0, "distinct": distinct,
                         "min": lo, "max": hi})
        rows = self.db.execute(f"SELECT * FROM {quote(t.name)} LIMIT ?", (max(0, min(sample, 50)),)).fetchall()
        return {"table": t.name, "source": t.source, "rows": t.rows, "columns": cols,
                "sample": [list(r) for r in rows], "notes": t.notes}

    def list(self) -> dict:
        out = {"tables": [{"name": t.name, "source": t.source, "rows": t.rows, "columns": t.columns}
                          for t in self.tables.values()]}
        if self.reload_error:
            out["warning"] = self.reload_error
        return out
