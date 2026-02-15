import './styles.css';
import type { WorkerRequest, WorkerResponse } from './types';
import duckdbEhWasm from '@duckdb/duckdb-wasm/dist/duckdb-eh.wasm?url';
import duckdbMvpWasm from '@duckdb/duckdb-wasm/dist/duckdb-mvp.wasm?url';
import duckdbEhWorker from '@duckdb/duckdb-wasm/dist/duckdb-browser-eh.worker.js?url';
import duckdbMvpWorker from '@duckdb/duckdb-wasm/dist/duckdb-browser-mvp.worker.js?url';

type PendingResolver = (msg: WorkerResponse) => void;

type DuckDbState = {
  db: any;
  conn: any;
  worker: Worker;
  loadedSource: string | null;
};

const worker = new Worker(new URL('./worker.ts', import.meta.url), { type: 'module' });
const pending = new Map<string, PendingResolver>();

worker.onmessage = (event: MessageEvent<WorkerResponse>) => {
  const msg = event.data;
  const resolver = pending.get(msg.id);
  if (resolver) {
    pending.delete(msg.id);
    resolver(msg);
  }
};

function request(type: WorkerRequest['type'], payload: Record<string, unknown> = {}) {
  return new Promise<WorkerResponse>((resolve) => {
    const id = crypto.randomUUID();
    const msg: WorkerRequest = { id, type, payload };
    pending.set(id, resolve);
    worker.postMessage(msg);
  });
}

const app = document.querySelector<HTMLDivElement>('#app');
if (!app) {
  throw new Error('Missing app root');
}

app.innerHTML = `
  <h1>PuckDB</h1>
  <p class="status" id="status">Initializing Pyodide runtime...</p>
  <div class="grid">
    <section class="panel">
      <h2>Load JSON</h2>
      <input id="file" type="file" accept="application/json" />
      <p>Or paste JSON:</p>
      <textarea id="jsonInput" placeholder='[{"user":{"id":1},"amount":10}]'></textarea>
      <div>
        <button id="loadBtn">Load Dataset</button>
      </div>
      <h3>Schema</h3>
      <pre id="schemaView">No dataset loaded.</pre>
    </section>
    <section class="panel">
      <h2>SQL Query</h2>
      <textarea id="sqlInput">SELECT id FROM data LIMIT 100</textarea>
      <div>
        <button id="runPuckBtn">Run Query (PuckDB)</button>
        <button class="secondary" id="runDuckBtn">Run Query (DuckDB)</button>
        <button class="secondary" id="exportBtn">Export CSV (PuckDB)</button>
      </div>
      <p class="status" id="metrics"></p>
      <div class="table-wrap">
        <table id="resultTable"></table>
      </div>
      <div>
        <button class="secondary" id="prevBtn">Prev</button>
        <button class="secondary" id="nextBtn">Next</button>
      </div>
    </section>
  </div>
`;

const statusEl = document.querySelector<HTMLParagraphElement>('#status')!;
const metricsEl = document.querySelector<HTMLParagraphElement>('#metrics')!;
const schemaView = document.querySelector<HTMLPreElement>('#schemaView')!;
const fileInput = document.querySelector<HTMLInputElement>('#file')!;
const jsonInput = document.querySelector<HTMLTextAreaElement>('#jsonInput')!;
const sqlInput = document.querySelector<HTMLTextAreaElement>('#sqlInput')!;
const resultTable = document.querySelector<HTMLTableElement>('#resultTable')!;

let currentHandle = '';
let currentOffset = 0;
const chunkSize = 200;
let currentRows: Record<string, unknown>[] = [];
let currentDatasetSource: string | null = null;
let duckState: DuckDbState | null = null;

function setStatus(text: string) {
  statusEl.textContent = text;
}

function setMetrics(text: string) {
  metricsEl.textContent = text;
}

function escapeHtml(value: unknown) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;');
}

function formatCell(value: unknown) {
  if (value === null || value === undefined) {
    return 'NULL';
  }
  if (typeof value === 'string') {
    return value;
  }
  return JSON.stringify(value);
}

function renderTable(rows: Record<string, unknown>[]) {
  currentRows = rows;
  if (!rows.length) {
    resultTable.innerHTML = '<thead><tr><th>No results</th></tr></thead>';
    return;
  }
  const columns = Object.keys(rows[0]);
  const thead = `<thead><tr>${columns.map((c) => `<th data-col="${c}">${escapeHtml(c)}</th>`).join('')}</tr></thead>`;
  const bodyRows = rows
    .map((row) => `<tr>${columns.map((c) => `<td>${escapeHtml(formatCell(row[c]))}</td>`).join('')}</tr>`)
    .join('');
  resultTable.innerHTML = `${thead}<tbody>${bodyRows}</tbody>`;

  resultTable.querySelectorAll('th').forEach((th) => {
    th.addEventListener('click', () => {
      const col = (th as HTMLElement).dataset.col;
      if (!col) return;
      const sorted = [...currentRows].sort((a, b) => {
        const av = String(a[col] ?? '');
        const bv = String(b[col] ?? '');
        return av.localeCompare(bv, undefined, { numeric: true });
      });
      renderTable(sorted);
    });
  });
}

async function init() {
  const initMsg = await request('INIT');
  if (initMsg.type === 'ERROR') {
    setStatus(`Init failed: ${initMsg.error?.message}`);
    return;
  }
  setStatus('Ready. Load JSON to begin.');
}

async function readSource(): Promise<string> {
  const file = fileInput.files?.[0];
  if (file) {
    return file.text();
  }
  return jsonInput.value;
}

async function fetchChunk(offset: number) {
  const msg = await request('FETCH', { handle: currentHandle, offset, size: chunkSize });
  if (msg.type === 'ERROR') {
    throw new Error(msg.error?.message ?? 'Fetch error');
  }
  currentOffset = Number(msg.payload?.offset ?? 0);
  renderTable((msg.payload?.rows as Record<string, unknown>[]) ?? []);
}

async function ensureDuckDb(): Promise<DuckDbState> {
  if (duckState) {
    return duckState;
  }
  const duckdb = await import('@duckdb/duckdb-wasm');
  const bundles: any = {
    mvp: {
      mainModule: duckdbMvpWasm,
      mainWorker: duckdbMvpWorker,
    },
    eh: {
      mainModule: duckdbEhWasm,
      mainWorker: duckdbEhWorker,
    },
  };
  const bundle = await duckdb.selectBundle(bundles);
  const duckWorker = new Worker(bundle.mainWorker!);
  const logger = new duckdb.ConsoleLogger();
  const db = new duckdb.AsyncDuckDB(logger, duckWorker);
  await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
  const conn = await db.connect();
  duckState = { db, conn, worker: duckWorker, loadedSource: null };
  return duckState;
}

async function ensureDuckDbDataset(source: string): Promise<DuckDbState> {
  const state = await ensureDuckDb();
  if (state.loadedSource === source) {
    return state;
  }
  await state.db.registerFileText('active_dataset.json', source);
  await state.conn.query('DROP TABLE IF EXISTS data');
  await state.conn.insertJSONFromPath('active_dataset.json', { name: 'data' });
  state.loadedSource = source;
  return state;
}

function normalizeDuckRows(table: any): Record<string, unknown>[] {
  const rows = table.toArray() as any[];
  return rows.map((row) => {
    if (row && typeof row.toJSON === 'function') {
      return row.toJSON() as Record<string, unknown>;
    }
    if (row && typeof row === 'object') {
      return { ...(row as Record<string, unknown>) };
    }
    return { value: row };
  });
}

document.querySelector<HTMLButtonElement>('#loadBtn')!.addEventListener('click', async () => {
  try {
    setStatus('Loading JSON...');
    const source = await readSource();
    const msg = await request('LOAD', { source });
    if (msg.type === 'ERROR') {
      throw new Error(msg.error?.message ?? 'Unknown load error');
    }
    currentDatasetSource = source;
    if (duckState) {
      duckState.loadedSource = null;
    }
    schemaView.textContent = JSON.stringify(msg.payload?.schema ?? {}, null, 2);
    setStatus(`Loaded ${msg.payload?.rows ?? 0} rows.`);
  } catch (err) {
    setStatus(`Load error: ${err instanceof Error ? err.message : String(err)}`);
  }
});

document.querySelector<HTMLButtonElement>('#runPuckBtn')!.addEventListener('click', async () => {
  try {
    setStatus('Running query on PuckDB...');
    const msg = await request('QUERY', { sql: sqlInput.value, options: { chunk_size: chunkSize } });
    if (msg.type === 'ERROR') {
      throw new Error(msg.error?.message ?? 'Query error');
    }
    currentHandle = String(msg.payload?.handle ?? '');
    currentOffset = 0;
    const metrics = msg.payload?.metrics as Record<string, unknown>;
    setMetrics(`Engine: PuckDB | Rows: ${msg.payload?.total_rows} | elapsed: ${metrics?.elapsed_ms ?? '?'} ms`);
    await fetchChunk(0);
    setStatus('PuckDB query completed.');
  } catch (err) {
    setStatus(`PuckDB query failed: ${err instanceof Error ? err.message : String(err)}`);
  }
});

document.querySelector<HTMLButtonElement>('#runDuckBtn')!.addEventListener('click', async () => {
  try {
    if (!currentDatasetSource) {
      throw new Error('Load a dataset first.');
    }
    setStatus('Running query on DuckDB...');
    const state = await ensureDuckDbDataset(currentDatasetSource);
    const start = performance.now();
    const table = await state.conn.query(sqlInput.value);
    const elapsed = performance.now() - start;
    const rows = normalizeDuckRows(table);
    currentHandle = '';
    currentOffset = 0;
    renderTable(rows);
    setMetrics(`Engine: DuckDB | Rows: ${rows.length} | elapsed: ${elapsed.toFixed(3)} ms`);
    setStatus('DuckDB query completed.');
  } catch (err) {
    setStatus(`DuckDB query failed: ${err instanceof Error ? err.message : String(err)}`);
  }
});

document.querySelector<HTMLButtonElement>('#nextBtn')!.addEventListener('click', async () => {
  if (!currentHandle) return;
  await fetchChunk(currentOffset + chunkSize);
});

document.querySelector<HTMLButtonElement>('#prevBtn')!.addEventListener('click', async () => {
  if (!currentHandle) return;
  await fetchChunk(Math.max(0, currentOffset - chunkSize));
});

document.querySelector<HTMLButtonElement>('#exportBtn')!.addEventListener('click', async () => {
  if (!currentHandle) {
    setStatus('Export supports PuckDB query results only. Run PuckDB query first.');
    return;
  }
  const msg = await request('EXPORT', { handle: currentHandle });
  if (msg.type === 'ERROR') {
    setStatus(`Export failed: ${msg.error?.message}`);
    return;
  }
  const csv = String(msg.payload?.csv ?? '');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = 'puckdb-export.csv';
  anchor.click();
  URL.revokeObjectURL(url);
  setStatus('CSV exported.');
});

void init();
