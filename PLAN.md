## PuckDB MVP Plan (Python-in-Browser, DuckDB-Comparable)

### Summary
Build a browser-only JSON analytics app from `/Users/adityavenkatesh/Documents/Code/puckDB/prd.md` with a Python query engine running in WebAssembly, a SQL-subset interface, nested JSON support, and benchmark gates targeting **2-3x DuckDB-Wasm** on up to **1M rows** for core query classes.

### Scope Locked
- Runtime: Python in browser via Pyodide.
- Engine: Custom vectorized execution engine in Python.
- UI/query surface: SQL subset.
- Data model: Full nested JSON support.
- Performance target: 2-3x DuckDB baseline.
- Deployment: Static browser app (no backend).
- “All Python” interpretation: Core logic in Python, thin JS/TS shell allowed for browser bootstrapping.

### Architecture
1. App shell
- Use a thin web host (Vite + minimal TS) to load UI, worker, and Pyodide.
- Run Python engine inside a Web Worker to keep UI responsive.
- Keep all data in-memory in browser; no network calls for data processing.

2. Data ingestion
- Accept file upload and pasted JSON.
- Parse in streaming chunks where possible to reduce peak memory.
- Validate root forms: array-of-objects and nested object trees.
- Generate recursive schema tree with stable field paths (e.g. `user.address.city`).

3. Core storage layout (Python)
- Convert columns to typed vectors (NumPy arrays where feasible).
- Keep nested fields in path-indexed column groups.
- Store null bitmaps separately for vectorized ops.
- Use dictionary encoding for low-cardinality strings.
- Use chunked table partitions for memory control and incremental execution.

4. Query pipeline
- SQL parser layer: SQL subset to logical plan.
- Optimizer: projection pruning, filter pushdown, constant folding, expression simplification.
- Physical planner: vectorized operators (`Scan`, `Filter`, `Project`, `HashAggregate`, `Sort`, `Limit`).
- Executor: chunk-at-a-time (e.g. 64K rows/chunk), avoiding Python row loops.
- Nested access: path extraction functions and typed coercion rules.

5. Result handling
- Return result chunks from worker to UI via transferable objects.
- UI grid supports virtualization and client-side sort toggles.
- CSV export streams rows from result chunks to avoid huge in-memory string assembly.

### SQL Subset Specification (MVP)
- `SELECT <exprs>`
- `FROM data`
- `WHERE <predicates>`
- `GROUP BY <fields>`
- Aggregates: `COUNT`, `SUM`, `AVG`, `MIN`, `MAX`
- `ORDER BY <field> [ASC|DESC]`
- `LIMIT <n>`
- Nested functions:
- `json_get(path)` for object path extraction
- `array_get(path, idx)` for indexed array access
- `is_null(expr)` and typed casts (`CAST(... AS ...)`)
- Exclusions for MVP:
- Joins, subqueries, window functions, DDL, multi-table support

### Public Interfaces / Types
- Python API in worker:
- `load_json(source: str | bytes) -> LoadResult`
- `infer_schema() -> SchemaTree`
- `execute_sql(sql: str, options: ExecOptions) -> QueryHandle`
- `fetch_chunk(handle: str, offset: int, size: int) -> ResultChunk`
- `export_csv(handle: str) -> bytes | stream`
- Core types:
- `SchemaNode { path, kind, nullable, children?, stats? }`
- `ColumnVector { dtype, data, null_bitmap, encoding? }`
- `LogicalPlan`, `PhysicalPlan`, `ExecMetrics`
- Browser bridge contract:
- Message types: `INIT`, `LOAD`, `QUERY`, `FETCH`, `EXPORT`, `CANCEL`, `ERROR`
- Structured error envelope: `{ code, message, location?, hint? }`

### Performance Plan
1. Benchmark harness
- Run in-browser against same datasets and query set for:
- Custom engine (Pyodide)
- DuckDB-Wasm baseline
- Measure p50/p95 latency, cold start, memory, and throughput.

2. Required benchmark suites
- Scan + projection
- Selective filter
- Group-by low cardinality
- Group-by high cardinality
- Sort + limit
- Nested path filter + aggregate

3. Acceptance gates
- Core query classes at 1M rows must be within 2-3x DuckDB-Wasm.
- No UI freeze over 100ms on interaction.
- OOM-free operation on target benchmark datasets in modern desktop browsers.

### Testing and Validation
- Unit tests (Python):
- Type inference, null semantics, expression evaluation, aggregate correctness, nested path extraction.
- Property tests:
- Compare selected query outputs vs DuckDB reference on randomized datasets.
- Integration tests:
- Worker protocol correctness, cancellation behavior, chunk pagination, CSV export integrity.
- Browser E2E:
- Upload/paste flows, schema rendering, query errors, large result virtualization.
- Performance regression tests:
- Fixed dataset + query corpus with threshold alarms on latency/memory drift.

### Milestones
1. Milestone 1: Engine skeleton
- Loader, schema inference, column vectors, simple select/filter/limit.
2. Milestone 2: SQL + aggregates
- Parser, planner, group-by, sort, CSV export.
3. Milestone 3: Nested JSON
- Recursive schema, path extraction, nested query support.
4. Milestone 4: Performance hardening
- Vectorization tuning, dictionary encoding, pushdowns, benchmark gating.
5. Milestone 5: Product polish
- Error UX, virtualization, docs, release packaging.

### Assumptions and Defaults
- Source of truth for planning is `/Users/adityavenkatesh/Documents/Code/puckDB/prd.md`; `design.md` was not present.
- Browser target is modern desktop Chromium/Firefox/Safari; mobile is best-effort for MVP.
- Thin JS/TS shell is permitted; Python owns ingestion, planning, execution, and export logic.
- “Full nesting” in MVP means nested object and array path access in expressions, not relational `UNNEST` joins.
- DuckDB comparison baseline is DuckDB-Wasm in-browser on the same machine/browser/session.
