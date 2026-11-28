# Changelog

## 0.1.0 - 2026-11-29

### Added
- MCP stdio server with `list_tables`, `describe_table`, `query` (read-only, authorizer-enforced, row cap, timeout).
- CSV/TSV loader with delimiter sniffing, UTF-8/cp1252, ragged rows; XLSX loader (one table per sheet).
- `serve`, `tables`, `query` CLI commands; synthetic example data; 17 tests including a stdio handshake.
