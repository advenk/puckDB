export type WorkerRequestType =
  | 'INIT'
  | 'LOAD'
  | 'QUERY'
  | 'FETCH'
  | 'EXPORT'
  | 'CANCEL';

export type WorkerResponseType =
  | 'INIT_OK'
  | 'LOAD_OK'
  | 'QUERY_OK'
  | 'FETCH_OK'
  | 'EXPORT_OK'
  | 'CANCEL_OK'
  | 'ERROR';

export interface WorkerRequest {
  id: string;
  type: WorkerRequestType;
  payload?: Record<string, unknown>;
}

export interface WorkerResponse {
  id: string;
  type: WorkerResponseType;
  payload?: Record<string, unknown>;
  error?: {
    code: string;
    message: string;
    location?: string;
    hint?: string;
  };
}
