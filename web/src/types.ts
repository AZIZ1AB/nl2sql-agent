export type Page = "chat" | "history" | "explorer";
export type Engine = "SQLite" | "PostgreSQL" | "BigQuery";
export type Provider = "openai" | "google_genai" | "anthropic";
export type HistoryFilter = "all" | "ok" | "err";
export type AssistantMode = "agent" | "langchain_agent" | "ask" | "explain";

export interface AppState {
  connected: boolean;
  engine: Engine;
  database: string;
  dialect: string;
  table_count: number;
  model: string;
  location: string;
  region: string;
  using_environment_dsn: boolean;
  schemas: string;
  error: string | null;
  provider: Provider;
  api_key_configured: boolean;
  row_limit: number;
  statement_timeout_ms: number;
  verify_joins: boolean;
}

export interface ColumnInfo {
  name: string;
  type: string;
  nullable: boolean;
  key: string;
}

export interface RelationshipInfo {
  from: string;
  to: string;
  confidence: number;
  source: string;
}

export interface TableInfo {
  name: string;
  kind: string;
  row_estimate: number | null;
  columns: ColumnInfo[];
  relationships: RelationshipInfo[];
}

export interface SchemaInfo {
  database: string;
  dialect: string;
  table_count: number;
  relationship_count: number;
  tables: TableInfo[];
}

export interface QueryResult {
  columns: string[];
  rows: unknown[][];
  truncated: boolean;
}

export interface QueryRecord {
  id: string;
  created_at: string;
  question: string;
  mode: AssistantMode;
  sql: string | null;
  success: boolean;
  message: string;
  result: QueryResult | null;
  row_count: number;
  truncated: boolean;
  warnings: string[];
  attempts: string[];
  tables: string[];
  duration_ms: number;
}

export interface ModelOptions {
  provider: Provider;
  model: string;
  apiKey: string;
  clearApiKey: boolean;
}

export interface SafetyOptions {
  rowLimit: number;
  timeoutMs: number;
  verifyJoins: boolean;
}

export interface ConnectionOptions extends SafetyOptions {
  engine: Engine;
  location: string;
  region: string;
  schemas: string;
}

export interface TestModelResult {
  ok: boolean;
  provider: Provider;
  model: string;
}

