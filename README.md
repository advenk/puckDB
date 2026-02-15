# PuckDB MVP

Browser-only JSON query engine with Python (Pyodide) in a Web Worker.

## Features

- JSON upload or paste
- Nested schema inference
- SQL subset:
  - `SELECT ... FROM data`
  - `WHERE`, `GROUP BY`, `ORDER BY`, `LIMIT`
  - `COUNT`, `SUM`, `AVG`, `MIN`, `MAX`
  - `json_get(path)`, `array_get(path, idx)`, `is_null(expr)`, `CAST(... AS ...)`
- Run the same SQL on current dataset with:
  - PuckDB engine
  - DuckDB-Wasm engine
- Chunked result fetching (PuckDB)
- CSV export (PuckDB)

## Run

```bash
npm install
npm run dev
```

## Tests

```bash
pytest python/tests
```

## Notes

- Runs fully in browser; no backend services.
- DuckDB query path executes against the currently loaded/uploaded dataset.
