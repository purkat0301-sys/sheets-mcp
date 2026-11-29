# Changelog

## Unreleased

### Changed
- CI: GitHub Actions are pinned to commit SHAs, git installs in CI and git dependencies are pinned to commit SHAs, and third-party Python packages are installed with `constraints-ci.txt` (exact versions, regenerated with `uv pip compile`). No code change.

## 0.1.1 - 2026-11-29

### Fixed
- Multi-statement queries are reported as a tool error on Python 3.10 and 3.11 (sqlite3 raised `Warning` there).

## 0.1.0 - 2026-11-29

### Added
- MCP stdio server with `list_tables`, `describe_table`, `query` (read-only, authorizer-enforced, row cap, timeout).
- CSV/TSV loader with delimiter sniffing, UTF-8/cp1252, ragged rows; XLSX loader (one table per sheet).
- `serve`, `tables`, `query` CLI commands; synthetic example data; 17 tests including a stdio handshake.
