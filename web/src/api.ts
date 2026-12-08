import type {
  AppState,
  AssistantMode,
  ConnectionOptions,
  ModelOptions,
  QueryRecord,
  SafetyOptions,
  SchemaInfo,
  TestModelResult,
} from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "X-Requested-With": "XMLHttpRequest",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
    credentials: "same-origin",
    cache: "no-store",
  });
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const message =
      payload && typeof payload === "object" && "error" in payload
        ? String(payload.error)
        : `The request failed (${response.status}).`;
    throw new Error(message);
  }
  return payload as T;
}

function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: "POST", body: JSON.stringify(body) });
}

export const api = {
  state: () => request<AppState>("/api/state"),
  schema: () => request<SchemaInfo>("/api/schema"),
  history: () => request<QueryRecord[]>("/api/history"),
  ask: (question: string, mode: AssistantMode, requestId: string, signal: AbortSignal) =>
    request<QueryRecord>("/api/ask", {
      method: "POST",
      body: JSON.stringify({ question, mode, request_id: requestId }),
      signal,
    }),
  cancel: (requestId: string) =>
    post<{ cancelled: boolean }>("/api/cancel", { request_id: requestId }),
  execute: (sql: string) => post<QueryRecord>("/api/execute", { sql }),
  connect: (options: ConnectionOptions) =>
    post<AppState>("/api/connect", {
      engine: options.engine,
      location: options.location,
      region: options.region,
      schemas: options.schemas,
      row_limit: options.rowLimit,
      statement_timeout_ms: options.timeoutMs,
      verify_joins: options.verifyJoins,
    }),
  saveModel: (options: ModelOptions) =>
    post<AppState>("/api/model", {
      model: `${options.provider}:${options.model}`,
      api_key: options.apiKey || undefined,
      clear_api_key: options.clearApiKey,
    }),
  testModel: (options: ModelOptions) =>
    post<TestModelResult>("/api/model/test", {
      model: `${options.provider}:${options.model}`,
      api_key: options.apiKey || undefined,
    }),
  saveSafety: (options: SafetyOptions) =>
    post<AppState>("/api/safety", {
      row_limit: options.rowLimit,
      statement_timeout_ms: options.timeoutMs,
      verify_joins: options.verifyJoins,
    }),
};
