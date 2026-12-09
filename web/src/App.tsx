import {
  Activity,
  AlertCircle,
  ArrowDownToLine,
  ArrowRight,
  ArrowUp,
  Bot,
  Check,
  CheckCheck,
  ChevronDown,
  CircleHelp,
  Clock3,
  Copy,
  Database,
  Eye,
  EyeOff,
  FileCode2,
  History,
  KeyRound,
  LoaderCircle,
  LockKeyhole,
  MessageCircle,
  Play,
  Plus,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Square,
  Table2,
  Terminal,
  X,
} from "lucide-react";

import {
  type FormEvent,
  type KeyboardEvent,
  Suspense,
  useCallback,
  useEffect,
  lazy,
  useMemo,
  useRef,
  useState,
} from "react";
import { api } from "./api";
import type {
  AppState,
  ConnectionOptions,
  Engine,
  HistoryFilter,
  ModelOptions,
  Page,
  Provider,
  QueryRecord,
  SafetyOptions,
  AssistantMode,
  SchemaInfo,
  TableInfo,
} from "./types";

const PROVIDERS: { value: Provider; label: string; caption: string; models: string[] }[] = [
  {
    value: "google_genai",
    label: "Google Gemini",
    caption: "Gemini API",
    models: ["gemini-3.5-flash-lite"],
  },
  {
    value: "openai",
    label: "OpenAI",
    caption: "OpenAI API",
    models: ["gpt-4.1", "gpt-4.1-mini", "o4-mini"],
  },
  {
    value: "anthropic",
    label: "Anthropic",
    caption: "Claude API",
    models: ["claude-sonnet-4-5", "claude-haiku-4-5", "claude-opus-4-1"],
  },
];

const PROVIDER_KEY_NAMES: Record<Provider, string> = {
  openai: "OPENAI_API_KEY",
  google_genai: "GOOGLE_API_KEY",
  anthropic: "ANTHROPIC_API_KEY",
};

const EMPTY_SCHEMA: SchemaInfo = {
  database: "",
  dialect: "",
  table_count: 0,
  relationship_count: 0,
  tables: [],
};

const SqlPreview = lazy(() => import("./SqlPreview"));
const ASSISTANT_MODES: {
  value: AssistantMode;
  label: string;
  description: string;
  icon: typeof Sparkles;
}[] = [
  { value: "agent", label: "NL2SQL pipeline", description: "Fixed flow: generate, validate, and run SQL", icon: Sparkles },
  { value: "langchain_agent", label: "LangChain agent", description: "Choose tools to inspect, validate, and run SQL", icon: Bot },
  { value: "ask", label: "Ask", description: "Answer questions about your schema", icon: CircleHelp },
  { value: "explain", label: "Explain", description: "Explain a SQL query in plain English", icon: FileCode2 },
];

function providerModel(value: string): { provider: Provider; model: string } {
  const [prefix, ...rest] = value.split(":");
  const provider = PROVIDERS.some((item) => item.value === prefix)
    ? (prefix as Provider)
    : "openai";
  return { provider, model: rest.join(":") || "gpt-4.1" };
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong. Please try again.";
}

function formatTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

function displayValue(value: unknown): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "number") {
    return new Intl.NumberFormat(undefined, { maximumFractionDigits: 4 }).format(value);
  }
  return String(value);
}

function exportCsv(record: QueryRecord): void {
  if (!record.result) return;
  const quote = (value: unknown) => `"${String(value ?? "").replaceAll('"', '""')}"`;
  const csv = [record.result.columns, ...record.result.rows]
    .map((row) => row.map(quote).join(","))
    .join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "query-results.csv";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function App() {
  const [state, setState] = useState<AppState | null>(null);
  const [schema, setSchema] = useState<SchemaInfo>(EMPTY_SCHEMA);
  const [history, setHistory] = useState<QueryRecord[]>([]);
  const [selected, setSelected] = useState<QueryRecord | null>(null);
  const [page, setPage] = useState<Page>("chat");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [queryBusy, setQueryBusy] = useState(false);
  const [assistantMode, setAssistantMode] = useState<AssistantMode>("agent");
  const [activeRequestId, setActiveRequestId] = useState<string | null>(null);
  const [stoppingRequest, setStoppingRequest] = useState(false);
  const activeRequestRef = useRef<{ id: string; controller: AbortController } | null>(null);

  const notify = useCallback((message: string) => {
    setNotice(message);
    window.setTimeout(() => setNotice(""), 3800);
  }, []);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const current = await api.state();
      setState(current);
      setSchema(current.connected ? await api.schema() : EMPTY_SCHEMA);
      setHistory(await api.history());
    } catch (error) {
      notify(errorMessage(error));
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const openRecord = useCallback((record: QueryRecord) => {
    setSelected(record);
    setPage("chat");
  }, []);

  const submitQuestion = useCallback(async (question: string, mode: AssistantMode = "agent") => {
    if (!question.trim() || activeRequestRef.current) return;
    const requestId = crypto.randomUUID().replaceAll("-", "");
    const controller = new AbortController();
    activeRequestRef.current = { id: requestId, controller };
    setActiveRequestId(requestId);
    setStoppingRequest(false);
    setQueryBusy(true);
    try {
      const record = await api.ask(question.trim(), mode, requestId, controller.signal);
      setSelected(record);
      setHistory(await api.history());
      if (!record.success) notify(record.message);
    } catch (error) {
      if (!controller.signal.aborted) notify(errorMessage(error));
    } finally {
      if (activeRequestRef.current?.id === requestId) {
        activeRequestRef.current = null;
        setActiveRequestId(null);
      }
      setStoppingRequest(false);
      setQueryBusy(false);
    }
  }, [notify]);

  const stopQuestion = useCallback(async () => {
    const activeRequest = activeRequestRef.current;
    if (!activeRequest || stoppingRequest) return;
    setStoppingRequest(true);
    try {
      const result = await api.cancel(activeRequest.id);
      if (result.cancelled) {
        activeRequest.controller.abort();
      } else {
        setStoppingRequest(false);
      }
    } catch (error) {
      setStoppingRequest(false);
      notify(`Could not stop the request: ${errorMessage(error)}`);
    }
  }, [notify, stoppingRequest]);

  const runSql = useCallback(async (sql: string) => {
    setQueryBusy(true);
    try {
      const record = await api.execute(sql);
      setSelected(record);
      setHistory(await api.history());
      if (!record.success) notify(record.message);
    } catch (error) {
      notify(errorMessage(error));
    } finally {
      setQueryBusy(false);
    }
  }, [notify]);

  const applyModel = useCallback(async (options: ModelOptions) => {
    const updated = await api.saveModel(options);
    setState(updated);
    return updated;
  }, []);

  const applySafety = useCallback(async (options: SafetyOptions) => {
    const updated = await api.saveSafety(options);
    setState(updated);
    return updated;
  }, []);

  const connect = useCallback(async (options: ConnectionOptions) => {
    const updated = await api.connect(options);
    const [nextSchema, nextHistory] = await Promise.all([api.schema(), api.history()]);
    setState(updated);
    setSchema(nextSchema);
    setHistory(nextHistory);
    setSelected(null);
    notify(`Connected to ${updated.database}. ${updated.table_count} tables inspected.`);
    return updated;
  }, [notify]);

  const choosePage = (next: Page) => setPage(next);

  const newQuery = () => {
    setSelected(null);
    setPage("chat");
  };

  const recent = history.slice(0, 5);

  return (
    <div className="app-shell">
      <Sidebar
        page={page}
        state={state}
        recent={recent}
        selectedId={selected?.id ?? null}
        onNavigate={choosePage}
        onNew={newQuery}
        onOpen={openRecord}
        onSettings={() => setSettingsOpen(true)}
      />
      <main className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            <Database size={16} />
            <strong>{state?.connected ? state.database : "Local workspace"}</strong>
            <span className="crumb-slash">/</span>
            <span>{pageTitle(page)}</span>
          </div>
          <div className="topbar-actions">
            {state?.connected ? (
              <span className="connection-status"><span className="status-dot" />{state.engine} connected</span>
            ) : (
              <span className="connection-status disconnected"><span className="status-dot" />Not connected</span>
            )}
            <span className="readonly-pill"><LockKeyhole size={12} />Read-only</span>
            <button className="icon-button mobile-settings" onClick={() => setSettingsOpen(true)} aria-label="Settings">
              <Settings2 size={17} />
            </button>
          </div>
        </header>

        <div className="page-scroll" key={page}>
          {page === "chat" && (
            <Workspace
              state={state}
              schema={schema}
              record={selected}
              mode={assistantMode}
              busy={queryBusy}
              stoppable={activeRequestId !== null}
              stopping={stoppingRequest}
              onModeChange={setAssistantMode}
              onAsk={(question) => submitQuestion(question, assistantMode)}
              onStop={() => void stopQuestion()}
              onRunSql={runSql}
              onNew={newQuery}
            />
          )}
          {page === "history" && <HistoryPage records={history} onOpen={openRecord} />}
          {page === "explorer" && (
            <ExplorerPage state={state} schema={schema} onAskTable={(table) => {
              setSelected(null);
              setPage("chat");
              setAssistantMode("agent");
              window.setTimeout(() => {
                const question = `Show the 10 most recent rows from ${table}`;
                void submitQuestion(question, "agent");
              }, 0);
            }} />
          )}
        </div>
      </main>
      {settingsOpen && state && (
        <SettingsDialog
          state={state}
          onClose={() => setSettingsOpen(false)}
          onConnect={connect}
          onSaveModel={applyModel}
          onSaveSafety={applySafety}
          onNotice={notify}
        />
      )}
      {notice && <div className="toast" role="status"><AlertCircle size={15} />{notice}</div>}
      {loading && <div className="boot-overlay" aria-label="Loading workspace"><LoaderCircle className="spin" size={22} /></div>}
    </div>
  );
}

function pageTitle(page: Page): string {
  return { chat: "Workspace", history: "Query history", explorer: "Database explorer" }[page];
}

function Sidebar(props: {
  page: Page;
  state: AppState | null;
  recent: QueryRecord[];
  selectedId: string | null;
  onNavigate: (page: Page) => void;
  onNew: () => void;
  onOpen: (record: QueryRecord) => void;
  onSettings: () => void;
}) {
  const items = [
    { page: "chat" as const, label: "Chat", icon: MessageCircle },
    { page: "history" as const, label: "Query History", icon: History },
    { page: "explorer" as const, label: "Database Explorer", icon: Database },
  ];
  return (
    <aside className="sidebar">
      <a className="brand" href="#" onClick={(event) => { event.preventDefault(); props.onNew(); }}>
        <span className="brand-mark"><Terminal size={17} /></span>
        <span className="brand-name">QueryAI</span>
        <span className="brand-tag">LOCAL</span>
      </a>
      <button className="new-query-button" onClick={props.onNew}>
        <Plus size={16} /><span>New query</span><kbd>Ctrl K</kbd>
      </button>
      <nav className="primary-nav" aria-label="Primary">
        {items.map(({ page, label, icon: Icon }) => (
          <button key={page} className={`nav-link ${props.page === page ? "active" : ""}`}
            onClick={() => props.onNavigate(page)} aria-label={label} title={label}>
            <Icon size={16} /><span>{label}</span>
            {page === "history" && props.recent.length > 0 && <span className="nav-count">{props.recent.length}</span>}
          </button>
        ))}
      </nav>

      <section className="recent-section">
        <div className="section-label">RECENT QUERIES <span>{props.recent.length || ""}</span></div>
        {props.recent.length ? props.recent.map((record) => (
          <button key={record.id} className={`recent-link ${props.selectedId === record.id ? "selected" : ""}`}
            title={record.question} onClick={() => props.onOpen(record)}>
            <span className={`history-indicator ${record.success ? "success" : "failure"}`} />
            <span>{record.question}</span>
          </button>
        )) : <p className="sidebar-empty">Your recent queries will show up here.</p>}
      </section>

      <div className="sidebar-bottom">
        <div className={`database-card ${props.state?.connected ? "" : "muted"}`}>
          <div className="database-card-title"><Database size={15} /><strong>{props.state?.connected ? props.state.database : "No database connected"}</strong></div>
          <div className="database-card-meta"><span className="status-dot" />{props.state?.connected
            ? `${props.state.dialect.toUpperCase()} · ${props.state.table_count} tables`
            : "Configure a connection"}</div>
        </div>
        <button className="settings-link" onClick={props.onSettings}><Settings2 size={16} />Settings</button>
        <div className="security-note"><ShieldCheck size={14} /><span>Local only · read-only queries</span></div>
      </div>
    </aside>
  );
}

function Workspace(props: {
  state: AppState | null;
  schema: SchemaInfo;
  record: QueryRecord | null;
  mode: AssistantMode;
  busy: boolean;
  stoppable: boolean;
  stopping: boolean;
  onModeChange: (mode: AssistantMode) => void;
  onAsk: (question: string) => void;
  onStop: () => void;
  onRunSql: (sql: string) => void;
  onNew: () => void;
}) {
  const [question, setQuestion] = useState("");
  const [editing, setEditing] = useState(false);
  const [sqlDraft, setSqlDraft] = useState("");
  const [modeMenuOpen, setModeMenuOpen] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const modeMenuRef = useRef<HTMLDivElement>(null);
  const record = props.record;
  const tables = record?.tables?.length ? record.tables : [];
  const activeMode = ASSISTANT_MODES.find((item) => item.value === props.mode) ?? ASSISTANT_MODES[0];
  const responseMode = ASSISTANT_MODES.find((item) => item.value === record?.mode) ?? ASSISTANT_MODES[0];

  useEffect(() => {
    setSqlDraft(record?.sql ?? "");
    setEditing(false);
  }, [record?.id, record?.sql]);

  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        inputRef.current?.focus();
      }
      if (event.key === "Escape") setModeMenuOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!modeMenuOpen) return;
    const closeOnOutsideClick = (event: MouseEvent) => {
      if (event.target instanceof Node && !modeMenuRef.current?.contains(event.target)) {
        setModeMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", closeOnOutsideClick);
    return () => document.removeEventListener("mousedown", closeOnOutsideClick);
  }, [modeMenuOpen]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    props.onAsk(question);
    setQuestion("");
  };

  const keyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    const shouldSubmit = props.mode === "explain"
      ? event.key === "Enter" && (event.ctrlKey || event.metaKey)
      : event.key === "Enter" && !event.shiftKey;
    if (shouldSubmit) {
      event.preventDefault();
      if (question.trim()) {
        props.onAsk(question);
        setQuestion("");
      }
    }
  };

  const copySql = async () => {
    try {
      await navigator.clipboard.writeText(sqlDraft);
    } catch {
      const textArea = document.createElement("textarea");
      textArea.value = sqlDraft;
      document.body.appendChild(textArea);
      textArea.select();
      document.execCommand("copy");
      textArea.remove();
    }
  };

  return (
    <section className="workspace-view">
      <div className="page-heading">
        <div className="eyebrow"><span className="eyebrow-dot" />{props.mode === "agent"
          ? "NL2SQL PIPELINE"
          : props.mode === "langchain_agent" ? "LANGCHAIN TOOL-CALLING AGENT"
            : props.mode === "ask" ? "ASK ABOUT YOUR SCHEMA" : "UNDERSTAND A SQL QUERY"}</div>
        <div className="heading-row">
          <div>
            <h1>{record?.question ?? "Ask your database"}</h1>
            <p className="page-subtitle">{props.state?.connected
              ? `Explore ${props.state.table_count} tables. Every generated query is checked before it runs.`
              : "Connect a database to explore your data with natural language."}</p>
          </div>
          {record && <span className={`result-state ${record.success ? "good" : "bad"}`}>
            {record.success ? <Check size={13} /> : <AlertCircle size={13} />}{record.success ? "Complete" : "Needs attention"}
          </span>}
        </div>
      </div>

      {!props.state?.connected && (
        <div className="connect-prompt">
          <span className="connect-prompt-icon"><Database size={18} /></span>
          <div><strong>Connect a data source to get started</strong><p>Choose SQLite, PostgreSQL, or BigQuery in Settings. Connections are read-only.</p></div>
          <Settings2 size={16} className="prompt-arrow" />
        </div>
      )}

      {record && (
        <div className="conversation">
          <div className="question-message">
            <div className="message-label">YOUR QUESTION <span>{formatTime(record.created_at)}</span></div>
            <p>{record.question}</p>
          </div>
          <div className="assistant-message">
            <div className="assistant-avatar"><Sparkles size={14} /></div>
            <div className="assistant-body">
              <div className="assistant-title">QueryAI <span>{record.mode === "agent" ? record.message : responseMode.label}</span></div>
              {record.mode !== "agent" ? (
                <div className="assistant-answer">{record.message}</div>
              ) : <div className="pipeline-steps">
                <PipelineStep icon={<CheckCheck size={14} />} title="Schema" detail={`${props.schema.table_count} tables`} />
                <ArrowRight className="pipeline-arrow" size={14} />
                <PipelineStep icon={<Sparkles size={14} />} title="SQL" detail={props.state?.model ?? "Model"} />
                <ArrowRight className="pipeline-arrow" size={14} />
                <PipelineStep icon={record.success ? <ShieldCheck size={14} /> : <AlertCircle size={14} />}
                  title="Validation" detail={record.success ? "Read-only" : "Blocked"} />
                <ArrowRight className="pipeline-arrow" size={14} />
                <PipelineStep icon={record.success ? <Check size={14} /> : <X size={14} />}
                  title="Execution" detail={record.success ? `${record.row_count} rows` : "Failed"} />
              </div>}
              {!!record.warnings.length && <div className="query-warnings">
                {record.warnings.map((warning, index) => <p key={index}><CircleHelp size={13} />{warning}</p>)}
              </div>}
            </div>
          </div>

          {record.sql && (
            <article className="panel sql-panel">
              <div className="panel-header">
                <div className="panel-title"><FileCode2 size={15} /><strong>SQL preview</strong>
                  <span className="language-chip">{props.state?.dialect.toUpperCase()}</span></div>
                <div className="panel-actions">
                  <button className="subtle-button" onClick={() => void copySql()}><Copy size={13} />Copy</button>
                  <button className="subtle-button" onClick={() => setEditing((value) => !value)}>
                    {editing ? <Check size={13} /> : <FileCode2 size={13} />}{editing ? "Done" : "Edit"}
                  </button>
                  <button className="small-primary" disabled={props.busy} onClick={() => props.onRunSql(editing ? sqlDraft : record.sql ?? "")}>
                    {props.busy ? <LoaderCircle className="spin" size={13} /> : <Play size={13} />}Run safely
                  </button>
                </div>
              </div>
              {editing
                ? <textarea className="sql-editor" value={sqlDraft} onChange={(event) => setSqlDraft(event.target.value)} spellCheck={false} aria-label="Edit SQL query" />
                : <Suspense fallback={<pre className="sql-code" aria-label="SQL script"><code>{record.sql}</code></pre>}>
                  <SqlPreview sql={record.sql} dialect={props.state?.dialect ?? "sql"} />
                </Suspense>}
              <div className={`validation-bar ${record.success ? "" : "invalid"}`}>
                {record.success ? <ShieldCheck size={13} /> : <AlertCircle size={13} />}
                <span>{record.success ? "Read-only validation passed" : record.message}</span>
                {tables.length > 0 && <code>{tables.join(", ")}</code>}
              </div>
            </article>
          )}

          {record.result && (
            <ResultsPanel record={record} />
          )}
        </div>
      )}

      {props.state?.connected && (
        <div className="composer-wrap">
          <form className="composer" onSubmit={submit}>
            <textarea ref={inputRef} value={question} onChange={(event) => setQuestion(event.target.value)}
              onKeyDown={keyDown}
              placeholder={props.mode === "explain"
                ? "Paste a SQL query to explain…"
                : props.mode === "ask"
                  ? "Ask about tables, columns, or relationships…"
                  : props.mode === "langchain_agent"
                    ? "Ask a question; the agent will inspect your schema and tools…"
                    : "Ask a question about your data…"}
              rows={props.mode === "explain" ? 4 : 2}
              maxLength={4000} disabled={props.busy}
              aria-label={props.mode === "explain" ? "SQL query to explain" : "Question for the database"} />
            <div className="composer-footer">
              <div className="composer-context"><span className="context-pill"><Database size={12} />{props.state.database}</span>
                <span className="context-pill"><ShieldCheck size={12} />Read-only</span></div>
              <div className="composer-submit">
                <div className="mode-picker" ref={modeMenuRef}>
                  <button type="button" className="mode-trigger" aria-haspopup="menu"
                    aria-expanded={modeMenuOpen} disabled={props.busy}
                    onClick={() => setModeMenuOpen((open) => !open)}>
                    <activeMode.icon size={14} /><span>{activeMode.label}</span><ChevronDown size={12} />
                  </button>
                  {modeMenuOpen && <div className="mode-menu" role="menu" aria-label="Assistant mode">
                    {ASSISTANT_MODES.map((item) => (
                      <button key={item.value} type="button" role="menuitemradio"
                        aria-checked={props.mode === item.value}
                        className={`mode-option ${props.mode === item.value ? "selected" : ""}`}
                        onClick={() => {
                          props.onModeChange(item.value);
                          setModeMenuOpen(false);
                          inputRef.current?.focus();
                        }}>
                        <item.icon size={15} /><span><strong>{item.label}</strong><small>{item.description}</small></span>
                        {props.mode === item.value && <Check size={14} />}
                      </button>
                    ))}
                  </div>}
                </div>
                <span className="keyboard-hint">{props.mode === "explain"
                  ? <><kbd>Ctrl</kbd> + <kbd>Enter</kbd> to explain</>
                  : <><kbd>Enter</kbd> to {props.mode === "ask" ? "ask" : "run"}</>}</span>
                {props.stoppable ? (
                  <button type="button" className="stop-button" onClick={props.onStop} disabled={props.stopping}
                    aria-label="Stop generating">
                    {props.stopping ? <LoaderCircle className="spin" size={14} /> : <Square size={13} fill="currentColor" />}
                    <span>{props.stopping ? "Stopping…" : "Stop"}</span>
                  </button>
                ) : (
                  <button className="send-button" disabled={!question.trim() || props.busy}
                    aria-label={props.mode === "explain" ? "Explain SQL query"
                      : props.mode === "ask" ? "Ask about schema"
                        : props.mode === "langchain_agent" ? "Run LangChain agent" : "Run question"}>
                    {props.busy ? <LoaderCircle className="spin" size={16} /> : <ArrowUp size={17} />}
                  </button>
                )}
              </div>
            </div>
          </form>
          <div className="composer-disclaimer"><span>AI can make mistakes. Review SQL before execution.</span><span>{question.length}/4000</span></div>
        </div>
      )}
    </section>
  );
}

function PipelineStep(props: { icon: React.ReactNode; title: string; detail: string }) {
  return <div className="pipeline-step"><span className="pipeline-icon">{props.icon}</span>
    <span><strong>{props.title}</strong><small>{props.detail}</small></span></div>;
}

function ResultsPanel({ record }: { record: QueryRecord }) {
  const [search, setSearch] = useState("");
  const [pageIndex, setPageIndex] = useState(0);
  const [copied, setCopied] = useState(false);
  const [view, setView] = useState<"table" | "chart">("table");
  const columns = record.result?.columns ?? [];
  const rows = record.result?.rows ?? [];
  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    if (!term) return rows;
    return rows.filter((row) => row.some((value) => displayValue(value).toLowerCase().includes(term)));
  }, [rows, search]);
  const pageSize = 100;
  const visible = filtered.slice(pageIndex * pageSize, (pageIndex + 1) * pageSize);
  const numericColumn = columns.findIndex((_, index) =>
    rows.some((row) => typeof row[index] === "number" && Number.isFinite(row[index])));
  const chartRows = numericColumn < 0 ? [] : rows.slice(0, 12).map((row) => ({
    label: displayValue(row.find((value, index) => index !== numericColumn && value !== null)),
    value: Number(row[numericColumn]),
  })).filter((item) => Number.isFinite(item.value));
  const maxValue = Math.max(0, ...chartRows.map((item) => item.value));

  useEffect(() => setPageIndex(0), [search, record.id]);

  const copyResults = async () => {
    const text = [columns.join("\t"), ...rows.map((row) => row.map(displayValue).join("\t"))].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <article className="panel results-panel">
      <div className="panel-header results-header">
        <div className="panel-title"><Table2 size={15} /><strong>Results</strong>
          <span className="result-count">{record.row_count.toLocaleString()} {record.row_count === 1 ? "row" : "rows"}</span>
          {record.truncated && <span className="truncated-chip">Result capped</span>}</div>
        <div className="panel-actions">
          <div className="view-toggle">
            <button className={view === "table" ? "selected" : ""} onClick={() => setView("table")} aria-label="Table view"><Table2 size={14} /></button>
            <button className={view === "chart" ? "selected" : ""} onClick={() => setView("chart")} aria-label="Chart view" disabled={numericColumn < 0}><Activity size={14} /></button>
          </div>
          <button className="subtle-button" onClick={() => void copyResults()}>{copied ? <Check size={13} /> : <Copy size={13} />}{copied ? "Copied" : "Copy"}</button>
          <button className="subtle-button" onClick={() => exportCsv(record)}><ArrowDownToLine size={13} />CSV</button>
        </div>
      </div>
      {view === "table" ? (
        <>
          <div className="result-tools">
            <label className="result-search"><Search size={14} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Filter returned rows…" /></label>
            <span>Showing {filtered.length ? pageIndex * pageSize + 1 : 0}–{Math.min((pageIndex + 1) * pageSize, filtered.length)} of {filtered.length}</span>
          </div>
          <div className="data-grid"><table><thead><tr><th className="row-index">#</th>
            {columns.map((column, index) => <th key={`${column}-${index}`}>{column}</th>)}</tr></thead>
            <tbody>{visible.map((row, rowIndex) => <tr key={rowIndex}>
              <td className="row-index">{pageIndex * pageSize + rowIndex + 1}</td>
              {columns.map((column, columnIndex) => <td key={`${column}-${columnIndex}`}
                className={typeof row[columnIndex] === "number" ? "numeric-cell" : ""}>{displayValue(row[columnIndex])}</td>)}
            </tr>)}
            {!visible.length && <tr><td className="empty-row" colSpan={columns.length + 1}>No rows match the filter.</td></tr>}
            </tbody></table></div>
          <div className="results-footer">
            <span><Clock3 size={13} />Finished in {record.duration_ms.toLocaleString()} ms</span>
            <div className="pagination">
              <button onClick={() => setPageIndex((index) => Math.max(0, index - 1))} disabled={pageIndex === 0}>Previous</button>
              <span>Page {pageIndex + 1} of {Math.max(1, Math.ceil(filtered.length / pageSize))}</span>
              <button onClick={() => setPageIndex((index) => index + 1)} disabled={(pageIndex + 1) * pageSize >= filtered.length}>Next</button>
            </div>
          </div>
        </>
      ) : (
        <div className="chart-view">
          {chartRows.length > 0 ? <div className="bar-chart" role="img" aria-label={`Results chart for ${columns[numericColumn]}`}>
            <p>{columns[numericColumn]}</p>
            {chartRows.map((item, index) => <div className="bar-row" key={`${item.label}-${index}`}>
              <span title={item.label}>{item.label}</span><div className="bar-track"><i style={{ width: `${maxValue ? Math.max(2, item.value / maxValue * 100) : 0}%` }} /></div>
              <strong>{displayValue(item.value)}</strong>
            </div>)}
            {rows.length > chartRows.length && <small>Showing the first {chartRows.length} rows.</small>}
          </div> : <div className="empty-state">This result doesn’t contain a numeric column to chart.</div>}
        </div>
      )}
    </article>
  );
}

function HistoryPage(props: { records: QueryRecord[]; onOpen: (record: QueryRecord) => void }) {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<HistoryFilter>("all");
  const records = useMemo(() => props.records.filter((record) =>
    (filter === "all" || (filter === "ok" ? record.success : !record.success))
    && `${record.question} ${record.sql ?? ""}`.toLowerCase().includes(search.trim().toLowerCase())
  ), [filter, props.records, search]);
  return (
    <section className="content-page">
      <PageIntro eyebrow="YOUR WORK, IN ONE PLACE" title="Query history"
        subtitle="Search and revisit queries from this app session." />
      <div className="history-toolbar">
        <label className="search-field"><Search size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)}
          placeholder="Search questions or SQL…" aria-label="Search query history" /></label>
        <div className="filter-tabs" role="group" aria-label="Filter by status">
          {([["all", "All"], ["ok", "Succeeded"], ["err", "Failed"]] as const).map(([value, label]) => (
            <button key={value} className={filter === value ? "selected" : ""} onClick={() => setFilter(value)}>{label}</button>
          ))}
        </div>
      </div>
      <div className="history-summary"><span>{records.length} {records.length === 1 ? "query" : "queries"}</span>
        <span>History is local to this running app</span></div>
      <div className="history-list">
        {records.length ? records.map((record, index) => (
          <article className="history-row" key={record.id} style={{ animationDelay: `${Math.min(index, 8) * 35}ms` }}>
            <span className={`history-status ${record.success ? "success" : "failure"}`}>
              {record.success ? <Check size={14} /> : <X size={14} />}
            </span>
            <button className="history-query" onClick={() => props.onOpen(record)}>
              <strong>{record.question}</strong><code>{record.sql ?? record.message}</code>
            </button>
            <span className={`status-tag ${record.success ? "success" : "failure"}`}>{record.success ? "Succeeded" : "Failed"}</span>
            <span className="history-detail">{record.success ? `${record.row_count} rows` : "No results"}</span>
            <span className="history-detail">{record.duration_ms} ms</span>
            <button className="row-open" onClick={() => props.onOpen(record)}>Open <ArrowRight size={13} /></button>
            <time>{formatTime(record.created_at)}</time>
          </article>
        )) : <div className="empty-state"><History size={22} /><strong>{search || filter !== "all" ? "No matching queries" : "No queries yet"}</strong>
          <p>Run a natural-language question in Chat. Your session history will appear here.</p></div>}
      </div>
    </section>
  );
}

function ExplorerPage(props: {
  state: AppState | null;
  schema: SchemaInfo;
  onAskTable: (table: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [selectedName, setSelectedName] = useState("");
  const tables = useMemo(() => props.schema.tables.filter((table) =>
    table.name.toLowerCase().includes(search.trim().toLowerCase())
  ), [props.schema.tables, search]);
  useEffect(() => {
    if (!tables.some((table) => table.name === selectedName)) setSelectedName(tables[0]?.name ?? "");
  }, [selectedName, tables]);
  const selectedTable = tables.find((table) => table.name === selectedName);

  return (
    <section className="content-page explorer-page">
      <PageIntro eyebrow="UNDERSTAND YOUR DATA" title="Database explorer"
        subtitle={props.state?.connected
          ? `Inspect ${props.schema.table_count} tables and ${props.schema.relationship_count} relationships.`
          : "Connect a database to inspect its tables and relationships."}>
        {props.state?.connected && <span className="schema-badge"><Database size={13} />{props.state.dialect.toUpperCase()} · {props.schema.table_count} tables</span>}
      </PageIntro>
      {!props.state?.connected ? <div className="empty-state"><Database size={24} /><strong>No database connected</strong>
        <p>Open Settings to connect SQLite, PostgreSQL, or BigQuery.</p></div> : (
        <>
          <div className="schema-metrics">
            <MetricCard icon={<Table2 size={16} />} label="Tables & views" value={props.schema.table_count.toLocaleString()} />
            <MetricCard icon={<ArrowRight size={16} />} label="Relationships" value={props.schema.relationship_count.toLocaleString()} />
            <MetricCard icon={<ShieldCheck size={16} />} label="Access mode" value="Read-only" />
          </div>
          <div className="explorer-toolbar">
            <label className="search-field"><Search size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)}
              placeholder="Filter tables by name…" aria-label="Filter database tables" /></label>
            <span>{tables.length} of {props.schema.table_count} tables</span>
          </div>
          <div className="explorer-layout">
            <div className="table-list panel">
              {tables.map((table) => <button key={table.name} className={`table-list-item ${table.name === selectedName ? "selected" : ""}`}
                onClick={() => setSelectedName(table.name)}>
                <Table2 size={15} /><span>{table.name}</span><small>{table.row_estimate == null ? "—" : table.row_estimate.toLocaleString()}</small>
              </button>)}
              {!tables.length && <p className="empty-state compact">No matching tables.</p>}
            </div>
            {selectedTable && <TableDetails key={selectedTable.name} table={selectedTable}
              dialect={props.schema.dialect} database={props.schema.database}
              onAsk={() => props.onAskTable(selectedTable.name)} />}
          </div>
        </>
      )}
    </section>
  );
}

function TableDetails(props: {
  table: TableInfo;
  dialect: string;
  database: string;
  onAsk: () => void;
}) {
  const [showRows, setShowRows] = useState(false);
  const [sample, setSample] = useState<QueryRecord | null>(null);
  const [busy, setBusy] = useState(false);
  const loadSample = async () => {
    setBusy(true);
    try {
      setSample(await api.execute(
        `SELECT * FROM ${quoteIdentifierPath(props.table.name, props.dialect, props.database)} LIMIT 10`,
      ));
      setShowRows(true);
    } catch (error) {
      setSample({
        id: "error", created_at: new Date().toISOString(), question: "", mode: "agent", sql: null, success: false,
        message: errorMessage(error), result: null, row_count: 0, truncated: false, warnings: [],
        attempts: [], tables: [], duration_ms: 0,
      });
      setShowRows(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="table-details panel">
      <div className="table-detail-header">
        <div><span className="table-kind">{props.table.kind}</span><h2>{props.table.name}</h2>
          <p>{props.table.row_estimate == null ? "Unknown row count" : `${props.table.row_estimate.toLocaleString()} estimated rows`} · {props.table.columns.length} columns</p>
        </div>
        <div className="table-detail-actions">
          <button className="subtle-button" onClick={() => void loadSample()} disabled={busy}>
            {busy ? <LoaderCircle className="spin" size={13} /> : <Eye size={14} />}{showRows ? "Refresh sample" : "Preview rows"}
          </button>
          <button className="small-primary" onClick={props.onAsk}><MessageCircle size={13} />Ask about table</button>
        </div>
      </div>
      {showRows && sample && (
        <div className="sample-preview">
          <div className="sample-title"><strong>Sample rows</strong><button className="icon-button" onClick={() => setShowRows(false)} aria-label="Hide sample rows"><X size={14} /></button></div>
          {sample.success && sample.result ? <DataTable result={sample.result} /> : <p className="sample-error">{sample.message}</p>}
        </div>
      )}
      <div className="schema-table-wrap"><table className="schema-table">
        <thead><tr><th>Column</th><th>Type</th><th>Key</th><th>Nullable</th></tr></thead>
        <tbody>{props.table.columns.map((column) => <tr key={column.name}>
          <td className="schema-column-name">{column.name}</td><td><code>{column.type}</code></td>
          <td>{column.key && <span className={`key-badge ${column.key === "PRIMARY KEY" ? "primary" : ""}`}>{column.key}</span>}</td>
          <td>{column.nullable ? "Yes" : "No"}</td>
        </tr>)}</tbody>
      </table></div>
      <div className="relationship-heading"><div><strong>Relationships</strong><span>Join paths declared or inferred for this table.</span></div>
        <span className="count-badge">{props.table.relationships.length}</span></div>
      {props.table.relationships.length ? <div className="relationship-list">
        {props.table.relationships.map((relationship) => <div className="relationship-row" key={`${relationship.from}-${relationship.to}`}>
          <code>{relationship.from}</code><ArrowRight size={14} /><code>{relationship.to}</code>
          <span className="relationship-source">{relationship.source}</span>
        </div>)}
      </div> : <p className="no-relationships">No relationships are known for this table.</p>}
    </div>
  );
}

function quoteIdentifierPath(name: string, dialect: string, database: string): string {
  const parts = name.split(".");
  if (dialect === "bigquery") {
    return `\`${[database, ...parts].map((part) => part.replaceAll("`", "\\`")).join(".")}\``;
  }
  return parts.map((part) => `"${part.replaceAll('"', '""')}"`).join(".");
}

function DataTable({ result }: { result: { columns: string[]; rows: unknown[][] } }) {
  return <div className="sample-grid"><table><thead><tr>{result.columns.map((column, index) => <th key={`${column}-${index}`}>{column}</th>)}</tr></thead>
    <tbody>{result.rows.map((row, index) => <tr key={index}>{row.map((value, cell) =>
      <td key={cell}>{displayValue(value)}</td>)}</tr>)}</tbody></table></div>;
}

function MetricCard(props: { icon: React.ReactNode; label: string; value: string }) {
  return <div className="metric-card"><span className="metric-icon">{props.icon}</span><span className="metric-label">{props.label}</span><strong>{props.value}</strong></div>;
}

function PageIntro(props: { eyebrow: string; title: string; subtitle: string; children?: React.ReactNode }) {
  return <div className="page-heading"><div className="eyebrow"><span className="eyebrow-dot" />{props.eyebrow}</div>
    <div className="heading-row"><div><h1>{props.title}</h1><p className="page-subtitle">{props.subtitle}</p></div>{props.children}</div></div>;
}

type SettingsTab = "connection" | "model" | "safety";

function SettingsDialog(props: {
  state: AppState;
  onClose: () => void;
  onConnect: (options: ConnectionOptions) => Promise<AppState>;
  onSaveModel: (options: ModelOptions) => Promise<AppState>;
  onSaveSafety: (options: SafetyOptions) => Promise<AppState>;
  onNotice: (message: string) => void;
}) {
  const initialModel = providerModel(props.state.model);
  const [tab, setTab] = useState<SettingsTab>("connection");
  const [engine, setEngine] = useState<Engine>(props.state.engine);
  const [location, setLocation] = useState(props.state.location);
  const [region, setRegion] = useState(props.state.region);
  const [schemas, setSchemas] = useState(props.state.schemas);
  const [provider, setProvider] = useState<Provider>(initialModel.provider);
  const [modelName, setModelName] = useState(initialModel.model);
  const [apiKey, setApiKey] = useState("");
  const [clearApiKey, setClearApiKey] = useState(false);
  const [apiKeyConfigured, setApiKeyConfigured] = useState(props.state.api_key_configured);
  const [rowLimit, setRowLimit] = useState(props.state.row_limit);
  const [timeoutMs, setTimeoutMs] = useState(props.state.statement_timeout_ms);
  const [verifyJoins, setVerifyJoins] = useState(props.state.verify_joins);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [showKey, setShowKey] = useState(false);
  const [error, setError] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    dialogRef.current?.focus();
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") props.onClose();
      if (event.key === "Tab" && dialogRef.current) {
        const focusable = [...dialogRef.current.querySelectorAll<HTMLElement>(
          'button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex="0"]',
        )];
        const first = focusable[0];
        const last = focusable.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      previousFocus?.focus();
    };
  }, [props]);

  const selectedProvider = PROVIDERS.find((item) => item.value === provider) ?? PROVIDERS[0];
  const modelOptions: ModelOptions = { provider, model: modelName.trim(), apiKey, clearApiKey };

  const connectNow = async () => {
    setBusy(true);
    setError("");
    try {
      await props.onConnect({
        engine,
        location: location.trim(),
        region: region.trim(),
        schemas: schemas.trim(),
        rowLimit,
        timeoutMs,
        verifyJoins,
      });
      props.onClose();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  };

  const saveModel = async () => {
    setBusy(true);
    setError("");
    try {
      const nextState = await props.onSaveModel(modelOptions);
      setApiKeyConfigured(nextState.api_key_configured);
      setApiKey("");
      setClearApiKey(false);
      props.onNotice("AI model settings saved for this app session.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  };

  const testModel = async () => {
    setTesting(true);
    setError("");
    try {
      await api.testModel(modelOptions);
      setApiKeyConfigured(Boolean(apiKey) || apiKeyConfigured);
      props.onNotice("Model connection succeeded.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setTesting(false);
    }
  };

  const saveSafety = async () => {
    setBusy(true);
    setError("");
    try {
      await props.onSaveSafety({ rowLimit, timeoutMs, verifyJoins });
      props.onNotice("Safety settings applied.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (tab === "connection") void connectNow();
    else if (tab === "model") void saveModel();
    else void saveSafety();
  };

  return (
    <div className="modal-backdrop" onMouseDown={(event) => {
      if (event.target === event.currentTarget) props.onClose();
    }}>
      <section className="settings-dialog" role="dialog" aria-modal="true" aria-labelledby="settings-title"
        ref={dialogRef} tabIndex={-1}>
        <header className="settings-header">
          <div className="settings-header-icon"><Settings2 size={18} /></div>
          <div><h2 id="settings-title">Workspace settings</h2><p>Manage your connection, model, and query safety.</p></div>
          <button className="icon-button close-settings" onClick={props.onClose} aria-label="Close settings"><X size={17} /></button>
        </header>
        <div className="settings-tabs" role="tablist" aria-label="Settings sections">
          {([
            ["connection", "Database", Database],
            ["model", "AI model", Sparkles],
            ["safety", "Safety", ShieldCheck],
          ] as const).map(([value, label, Icon]) => (
            <button key={value} role="tab" aria-selected={tab === value}
              className={`settings-tab ${tab === value ? "active" : ""}`} onClick={() => { setTab(value); setError(""); }}>
              <Icon size={15} />{label}
              {value === "connection" && props.state.connected && <span className="tab-connected" />}
            </button>
          ))}
        </div>
        <form className="settings-content" onSubmit={handleSubmit}>
          {tab === "connection" && (
            <div className="settings-section">
              <SectionHeading title="Database connection" detail="Credentials stay on the server and are never sent back to the browser." />
              <label className="field-label">Database type
                <select className="form-control" value={engine} onChange={(event) => {
                  const nextEngine = event.target.value as Engine;
                  setEngine(nextEngine);
                  setLocation(nextEngine === props.state.engine ? props.state.location : "");
                  setSchemas(nextEngine === props.state.engine ? props.state.schemas : "");
                  setRegion(nextEngine === props.state.engine ? props.state.region : "");
                  setError("");
                }}>
                  <option value="SQLite">SQLite file</option><option value="PostgreSQL">PostgreSQL / Supabase</option>
                  <option value="BigQuery">Google BigQuery</option>
                </select>
              </label>
              {engine === "SQLite" ? (
                <label className="field-label">Database file
                  <input className="form-control" value={location} onChange={(event) => setLocation(event.target.value)}
                    placeholder="C:\data\analytics.sqlite" autoComplete="off" />
                  <small>Opens the selected SQLite file in read-only mode. Relative paths start at the project folder.</small>
                </label>
              ) : engine === "PostgreSQL" ? (
                <label className="field-label">Connection URI
                  <input className="form-control" type="password" value={location} onChange={(event) => setLocation(event.target.value)}
                    placeholder={props.state.connected && engine === props.state.engine
                      ? "Connected URI retained for this app session"
                      : "postgresql://user:password@host:5432/database"}
                    autoComplete="new-password" />
                  <small>{props.state.using_environment_dsn
                    ? "Leave blank to use NL2SQL_DSN from the server environment."
                    : props.state.connected && engine === props.state.engine
                      ? "Leave blank to reuse the current connection. The URI is not sent back to the browser."
                      : "Use a read-only database role. URI is held in memory and redacted from errors."}</small>
                </label>
              ) : (
                <>
                  <label className="field-label">Google Cloud project ID
                    <input className="form-control" value={location} onChange={(event) => setLocation(event.target.value)}
                      placeholder="my-gcp-project" autoComplete="off" />
                    <small>BigQuery uses Application Default Credentials on the machine running this app (for example, run <code>gcloud auth application-default login</code> there).</small>
                  </label>
                  <label className="field-label">Processing location <span className="optional-label">optional</span>
                    <input className="form-control" value={region} onChange={(event) => setRegion(event.target.value)}
                      placeholder="US, EU, or us-central1" autoComplete="off" />
                    <small>Set this to match your BigQuery datasets’ location. Leave blank for the default.</small>
                  </label>
                </>
              )}
              {engine !== "SQLite" && <label className="field-label">{engine === "BigQuery" ? "Datasets" : "Schemas"}
                <input className="form-control" value={schemas} onChange={(event) => setSchemas(event.target.value)}
                  placeholder={engine === "BigQuery" ? "sales, analytics" : "public, analytics"} autoComplete="off" />
                <small>{engine === "BigQuery"
                  ? "Comma-separated dataset IDs to inspect. Use a read-only identity with BigQuery Data Viewer and Job User access."
                  : "Comma-separated. Leave blank to inspect all accessible user schemas."}</small>
              </label>}
              <div className="connection-summary">
                <span className={`status-dot ${props.state.connected ? "" : "inactive"}`} />
                <span>{props.state.connected
                  ? `Currently connected to ${props.state.database} · ${props.state.table_count} tables`
                  : "No database is connected"}</span>
                {props.state.connected && <span className="read-only-badge"><LockKeyhole size={11} />Read-only</span>}
              </div>
            </div>
          )}
          {tab === "model" && (
            <div className="settings-section">
              <SectionHeading title="AI provider" detail="Choose a model to generate schema-grounded SQL." />
              <div className="provider-grid">
                {PROVIDERS.map((item) => <button type="button" key={item.value}
                  className={`provider-card ${provider === item.value ? "selected" : ""}`}
                  onClick={() => { setProvider(item.value); setError(""); }}>
                  <span className={`provider-symbol ${item.value}`}><Sparkles size={16} /></span>
                  <strong>{item.label}</strong><small>{item.caption}</small>
                  {provider === item.value && <Check size={14} className="provider-check" />}
                </button>)}
              </div>
              <label className="field-label">Model
                <input className="form-control" list="provider-models" value={modelName}
                  onChange={(event) => setModelName(event.target.value)} placeholder="Enter a model name" required />
                <datalist id="provider-models">{selectedProvider.models.map((model) => <option value={model} key={model} />)}</datalist>
                <small>Select a suggestion or enter another model supported by your provider.</small>
              </label>
              <label className="field-label">API key <span className="optional-label">optional</span>
                <div className="secret-input-wrap">
                  <KeyRound size={15} />
                  <input className="secret-input" type={showKey ? "text" : "password"} value={apiKey}
                    onChange={(event) => { setApiKey(event.target.value); setClearApiKey(false); }}
                    placeholder={apiKeyConfigured ? "Saved for this app session · leave blank to keep" : `Enter ${PROVIDER_KEY_NAMES[provider]}`}
                    autoComplete="new-password" maxLength={4096} />
                  <button type="button" className="secret-toggle" onClick={() => setShowKey((value) => !value)}
                    aria-label={showKey ? "Hide API key" : "Show API key"}>{showKey ? <EyeOff size={15} /> : <Eye size={15} />}</button>
                </div>
                <small>Kept in server memory only. It is never saved to disk, returned to the browser, or logged.</small>
              </label>
              <label className="clear-key-option">
                <input type="checkbox" checked={clearApiKey} onChange={(event) => {
                  setClearApiKey(event.target.checked);
                  if (event.target.checked) setApiKey("");
                }} />
                <span>Remove the in-memory key and use the server environment variable instead</span>
              </label>
              <div className="model-status">
                <span className={`status-dot ${apiKeyConfigured || apiKey ? "" : "inactive"}`} />
                <span>{apiKey || apiKeyConfigured ? "Provider credentials configured" : `Set ${PROVIDER_KEY_NAMES[provider]} to enable queries`}</span>
              </div>
              <div className="model-actions">
                <button type="button" className="secondary-button" disabled={testing || !modelName.trim()} onClick={() => void testModel()}>
                  {testing ? <LoaderCircle className="spin" size={14} /> : <Activity size={14} />}Test model
                </button>
                <button type="button" className="primary-button" disabled={busy || !modelName.trim()} onClick={() => void saveModel()}>
                  {busy ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />}Save model
                </button>
              </div>
            </div>
          )}
          {tab === "safety" && (
            <div className="settings-section">
              <SectionHeading title="Query safeguards" detail="These protections apply to generated and manually edited SQL." />
              <div className="safety-card">
                <div className="safety-icon"><ShieldCheck size={17} /></div>
                <div><strong>Read-only execution is always enforced</strong><p>The SQL validator and database adapter reject writes. This setting cannot be disabled.</p></div>
                <span className="always-on">ALWAYS ON</span>
              </div>
              <label className="field-label">Maximum result rows
                <select className="form-control" value={rowLimit} onChange={(event) => setRowLimit(Number(event.target.value))}>
                  {[100, 500, 1000, 2500, 5000].map((rows) => <option key={rows} value={rows}>{rows.toLocaleString()} rows</option>)}
                </select>
                <small>Results are capped by the server before being returned to your browser.</small>
              </label>
              <label className="field-label">Query timeout
                <select className="form-control" value={timeoutMs} onChange={(event) => setTimeoutMs(Number(event.target.value))}>
                  {[[10000, "10 seconds"], [20000, "20 seconds"], [30000, "30 seconds"], [60000, "60 seconds"]].map(([value, label]) =>
                    <option key={value} value={value}>{label}</option>)}
                </select>
                <small>Long-running queries are cancelled automatically.</small>
              </label>
              <label className="toggle-row">
                <span className="toggle-copy"><strong>Verify inferred joins against data</strong>
                  <small>Runs bounded checks while inspecting the schema. Declared foreign keys are always retained.</small></span>
                <input type="checkbox" checked={verifyJoins} onChange={(event) => setVerifyJoins(event.target.checked)} />
              </label>
              <div className="security-checklist">
                <span><Check size={13} />Localhost-only server</span>
                <span><Check size={13} />CSRF / origin checks</span>
                <span><Check size={13} />Content Security Policy</span>
                <span><Check size={13} />Secrets redacted from errors</span>
              </div>
              <div className="model-actions"><button type="button" className="primary-button" disabled={busy} onClick={() => void saveSafety()}>
                {busy ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />}Apply safeguards
              </button></div>
            </div>
          )}
          {error && <div className="settings-error" role="alert"><AlertCircle size={14} />{error}</div>}
          <footer className="settings-footer">
            <span><LockKeyhole size={12} />Local session settings</span>
            <div>
              <button className="secondary-button" type="button" onClick={props.onClose}>Close</button>
              {tab === "connection" && <button className="primary-button" type="button" onClick={() => void connectNow()} disabled={busy}>
                {busy ? <LoaderCircle className="spin" size={14} /> : <Database size={14} />}
                {busy ? "Connecting…" : props.state.connected ? "Save & reconnect" : "Connect database"}
              </button>}
            </div>
          </footer>
        </form>
      </section>
    </div>
  );
}

function SectionHeading(props: { title: string; detail: string }) {
  return <div className="section-heading"><h3>{props.title}</h3><p>{props.detail}</p></div>;
}

export default App;
