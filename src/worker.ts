/// <reference lib="webworker" />

import { loadPyodide } from 'pyodide';
import engineSource from './py/engine.py?raw';
import type { WorkerRequest, WorkerResponse } from './types';

let pyodideReady = false;
let pyodide: Awaited<ReturnType<typeof loadPyodide>> | null = null;
let cancelled = false;

function ok(id: string, type: WorkerResponse['type'], payload: Record<string, unknown> = {}): WorkerResponse {
  return { id, type, payload };
}

function fail(id: string, message: string, hint?: string): WorkerResponse {
  return {
    id,
    type: 'ERROR',
    error: {
      code: 'WORKER_ERROR',
      message,
      hint,
    },
  };
}

async function initPyodide() {
  if (pyodideReady) {
    return;
  }
  pyodide = await loadPyodide({
    indexURL: 'https://cdn.jsdelivr.net/pyodide/v0.27.7/full/',
  });
  pyodide.runPython(engineSource);
  pyodideReady = true;
}

async function callApi(name: string, ...args: unknown[]) {
  if (!pyodide) {
    throw new Error('Pyodide is not initialized');
  }
  const fn = pyodide.globals.get(name);
  try {
    const out = fn(...args);
    if (typeof out === 'string') {
      return out;
    }
    return out.toString();
  } finally {
    fn.destroy?.();
  }
}

self.onmessage = async (event: MessageEvent<WorkerRequest>) => {
  const req = event.data;
  try {
    switch (req.type) {
      case 'INIT': {
        await initPyodide();
        self.postMessage(ok(req.id, 'INIT_OK'));
        break;
      }
      case 'LOAD': {
        await initPyodide();
        const source = String(req.payload?.source ?? '');
        const raw = await callApi('api_load_json', source);
        self.postMessage(ok(req.id, 'LOAD_OK', JSON.parse(raw)));
        break;
      }
      case 'QUERY': {
        await initPyodide();
        cancelled = false;
        const sql = String(req.payload?.sql ?? '');
        const raw = await callApi('api_execute_sql', sql, req.payload?.options ?? {});
        if (cancelled) {
          self.postMessage(ok(req.id, 'CANCEL_OK'));
          break;
        }
        self.postMessage(ok(req.id, 'QUERY_OK', JSON.parse(raw)));
        break;
      }
      case 'FETCH': {
        await initPyodide();
        const handle = String(req.payload?.handle ?? '');
        const offset = Number(req.payload?.offset ?? 0);
        const size = Number(req.payload?.size ?? 200);
        const raw = await callApi('api_fetch_chunk', handle, offset, size);
        self.postMessage(ok(req.id, 'FETCH_OK', JSON.parse(raw)));
        break;
      }
      case 'EXPORT': {
        await initPyodide();
        const handle = String(req.payload?.handle ?? '');
        const csv = await callApi('api_export_csv', handle);
        self.postMessage(ok(req.id, 'EXPORT_OK', { csv }));
        break;
      }
      case 'CANCEL': {
        cancelled = true;
        self.postMessage(ok(req.id, 'CANCEL_OK'));
        break;
      }
      default:
        self.postMessage(fail(req.id, `Unknown message type: ${String(req.type)}`));
    }
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    self.postMessage(fail(req.id, message, 'Check SQL syntax or JSON format'));
  }
};
