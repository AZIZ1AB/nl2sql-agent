const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);
const icons = {
  check: '<svg class="i" viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg>',
  play: '<svg class="i" viewBox="0 0 24 24"><path d="M7 4l12 8-12 8z"/></svg>',
  copy: '<svg class="i" viewBox="0 0 24 24"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 012-2h9"/></svg>',
  edit: '<svg class="i" viewBox="0 0 24 24"><path d="M4 20l1-4L17 4l3 3L8 19z"/></svg>',
  terminal: '<svg class="i" viewBox="0 0 24 24"><path d="M4 17l6-6-6-6M12 19h8"/></svg>',
  table: '<svg class="i" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 4v16"/></svg>',
  download: '<svg class="i" viewBox="0 0 24 24"><path d="M12 4v11m-5-4l5 5 5-5M5 20h14"/></svg>',
  arrow: '<svg class="i" viewBox="0 0 24 24"><path d="M5 12h14m-5-5l5 5-5 5"/></svg>',
  send: '<svg class="i" viewBox="0 0 24 24"><path d="M12 19V5m-6 6l6-6 6 6"/></svg>',
};

let appState = { connected: false };
let schema = { tables: [] };
let history = [];
let currentRecord = null;
let currentSql = "";
let editorOpen = false;
let selectedTable = "";
let historyFilter = "all";
let pendingQuestion = "";

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.add("on");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => node.classList.remove("on"), 2400);
}

function formatTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function formatValue(value) {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "number") return value.toLocaleString(undefined, { maximumFractionDigits: 4 });
  return String(value);
}

function highlightSql(sql) {
  return escapeHtml(sql)
    .replace(/\b(SELECT|FROM|WHERE|AND|OR|GROUP BY|ORDER BY|JOIN|LEFT JOIN|RIGHT JOIN|FULL JOIN|ON|AS|LIMIT|OFFSET|IS NULL|IS NOT NULL|DISTINCT|DESC|ASC|WITH|CASE|WHEN|THEN|ELSE|END|UNION|HAVING)\b/gi, '<span class="k">$1</span>')
    .replace(/\b(COUNT|ROUND|SUM|AVG|MIN|MAX|COALESCE|DATE|STRFTIME|CAST)\s*\(/gi, '<span class="f">$1</span>(')
    .replace(/&#39;[^&#]*&#39;/g, (match) => `<span class="s">${match}</span>`);
}

function updateConnectionStatus() {
  const connected = appState.connected;
  const label = connected ? appState.database : "Not connected";
  $("#db-name").textContent = label;
  $("#crumb-db").textContent = label;
  $("#db-meta").textContent = connected
    ? `${appState.dialect.toUpperCase()} · ${appState.table_count} tables`
    : "Connect a database to begin";
  $("#status-text").textContent = connected
    ? `${appState.engine} connected`
    : (appState.error ? "Connection failed" : "Not connected");
  $("#status-dot").style.background = connected ? "var(--ok)" : "var(--t5)";
  $("#db-dot").style.background = connected ? "var(--ok)" : "var(--t5)";
  if (appState.error) toast(appState.error);
}

async function refreshHistory() {
  history = await api("/api/history");
  renderRecent();
  if (route() === "history") renderHistory();
}

async function refreshSchema() {
  schema = appState.connected ? await api("/api/schema") : { tables: [] };
  if (route() === "explorer") renderExplorer();
}

function resultTable(record) {
  const result = record.result;
  if (!result || !result.columns.length) return "";
  const headings = result.columns.map((column, index) =>
    `<th class="${index ? "r" : ""}">${escapeHtml(column)}</th>`).join("");
  const rows = result.rows.map((row, rowIndex) =>
    `<tr><td class="m2">${rowIndex + 1}</td>${row.map((value, index) =>
      `<td class="${typeof value === "number" && index ? "r m" : ""}">${escapeHtml(formatValue(value))}</td>`).join("")}</tr>`
    ).join("");
  return `<div class="tw"><table><thead><tr><th>#</th>${headings}</tr></thead><tbody>${rows}</tbody></table></div>`;
}

function chartMarkup(record) {
  const result = record.result;
  if (!result || result.rows.length < 2 || result.columns.length < 2) {
    return '<div class="empty">A chart is available when results contain categories and numeric values.</div>';
  }
  let numericIndex = -1;
  for (let i = result.columns.length - 1; i >= 0; i--) {
    if (result.rows.some((row) => typeof row[i] === "number" && Number.isFinite(row[i]))) {
      numericIndex = i;
      break;
    }
  }
  if (numericIndex < 0) return '<div class="empty">No numeric result column to chart.</div>';
  const rows = result.rows.slice(0, 12).map((row) => ({
    label: formatValue(row.find((value, index) => index !== numericIndex && value !== null)),
    value: Number(row[numericIndex]),
  })).filter((row) => Number.isFinite(row.value));
  if (rows.length < 2) return '<div class="empty">Not enough numeric rows to chart.</div>';
  const max = Math.max(0, ...rows.map((row) => row.value));
  const min = Math.min(0, ...rows.map((row) => row.value));
  const span = max - min || 1;
  const width = 520;
  const height = 130;
  const left = 54;
  const step = (width - left - 12) / rows.length;
  const barWidth = Math.max(4, Math.min(24, step * 0.62));
  const zeroY = height - ((0 - min) / span) * (height - 24) - 8;
  let svg = `<svg viewBox="0 0 ${width} ${height + 20}" width="100%" role="img" aria-label="${escapeHtml(result.columns[numericIndex])}">`;
  svg += `<line x1="${left}" x2="${width}" y1="${zeroY}" y2="${zeroY}" stroke="var(--line)"/>`;
  rows.forEach((row, index) => {
    const x = left + index * step + (step - barWidth) / 2;
    const yValue = height - ((row.value - min) / span) * (height - 24) - 8;
    const y = Math.min(yValue, zeroY);
    const barHeight = Math.max(1, Math.abs(zeroY - yValue));
    svg += `<rect x="${x}" y="${y}" width="${barWidth}" height="${barHeight}" rx="2" fill="#9f87f2"><title>${escapeHtml(row.label)}: ${escapeHtml(formatValue(row.value))}</title></rect>`;
    svg += `<text x="${x + barWidth / 2}" y="${height + 10}" font-size="9" text-anchor="middle" fill="var(--t4)">${escapeHtml(row.label.slice(0, 10))}</text>`;
  });
  return `${svg}</svg>`;
}

function renderChat() {
  const record = currentRecord;
  const heading = record ? record.question : "Ask your database";
  const content = record
    ? `<div><div class="lbl">YOU<i>${escapeHtml(formatTime(record.created_at))}</i></div><div class="ureq">${escapeHtml(record.question)}</div></div>
       <div><div class="ai"><div class="aib">${icons.terminal}</div><b>QueryAI</b><span>${escapeHtml(record.message)}</span></div>
       <div class="tl">
         <div class="st">${icons.check}<div><b>Schema Analysis</b><small>${appState.table_count} tables inspected</small></div></div>
         <span class="ar">${icons.arrow}</span>
         <div class="st">${icons.check}<div><b>SQL Generation</b><small>${escapeHtml(appState.dialect.toUpperCase())} dialect</small></div></div>
         <span class="ar">${icons.arrow}</span>
         <div class="st">${record.success ? icons.check : "!"}<div><b>Validation</b><small>${record.success ? "Read-only · passed" : "Query failed"}</small></div></div>
         <span class="ar">${icons.arrow}</span>
         <div class="st">${record.success ? icons.check : "!"}<div><b>Execution</b><small>${record.success ? `${record.row_count} rows · ${record.duration_ms} ms` : "No results"}</small></div></div>
       </div>${record.warnings?.length ? `<div class="ins">${record.warnings.map(escapeHtml).join("<br>")}</div>` : ""}</div>
       ${record.sql ? `<div class="card"><div class="ct">${icons.terminal}<b>SQL preview</b><span class="sp">${escapeHtml(appState.dialect.toUpperCase())}</span>
         <button class="btn" id="copy-sql">${icons.copy}Copy</button><button class="btn" id="edit-sql">${icons.edit}${editorOpen ? "Done" : "Edit"}</button><button class="btn pri" id="run-sql">${icons.play}Execute</button></div>
         ${editorOpen ? `<textarea class="code" id="sql-editor" spellcheck="false">${escapeHtml(currentSql)}</textarea>` : `<div class="code">${currentSql.split("\n").map((line, index) => `<span class="n">${index + 1}</span>${highlightSql(line)}`).join("\n")}</div>`}
         <div class="val ${record.success ? "" : "bad"}">${record.success ? `${icons.check}<span>Validated read-only query</span><code>${escapeHtml((record.tables || []).join(", "))}</code>` : `<span>${escapeHtml(record.message)}</span>`}</div></div>` : ""}
       ${record.result ? `<div class="card"><div class="ct">${icons.table}<b>Results</b><span class="sp"><span class="chipc">${record.row_count} rows</span></span><button class="btn" id="export-csv">${icons.download}Export CSV</button></div>
         <div class="split">${resultTable(record)}<div class="chart"><div class="h">${escapeHtml(record.result.columns.at(-1) || "Results")}</div>${chartMarkup(record)}</div></div>
         <div class="meta">${record.row_count} rows ${record.truncated ? "· result limited" : ""}<span class="sp"></span>Executed in ${record.duration_ms} ms</div></div>` : `<div class="card empty">${record.success ? "The query returned no result columns." : escapeHtml(record.message)}</div>`}`
    : `<div class="ai"><div class="aib">${icons.terminal}</div><b>QueryAI</b><span>${appState.connected ? `${appState.table_count} tables inspected · ${escapeHtml(appState.dialect.toUpperCase())} · read-only` : "Connect a database to start querying."}</span></div>
       <div class="card empty">${appState.connected ? "Ask a question to generate, validate, and run a query against your database." : "Open Settings to connect a SQLite or PostgreSQL database."}</div>`;
  $("#v-chat").innerHTML = `<div class="head"><h1>${escapeHtml(heading)}</h1><small>${record ? (record.success ? "Query result" : "Query failed") : (appState.connected ? "Workspace" : "Not connected")}</small></div>
    ${content}
    <div class="comp"><input id="ask" placeholder="Ask anything about your database..." autocomplete="off" ${appState.connected ? "" : "disabled"}>
      <div class="cc"><div class="l">${icons.table}<span class="pill">${escapeHtml(appState.connected ? appState.database : "No database connected")}</span></div>
      <div class="r"><span>Agent</span><button class="send" id="send-question" aria-label="Send query" ${appState.connected ? "" : "disabled"}>${icons.send}</button></div></div></div>
    <div class="hints"><span>↵ Send query</span><span>Generated SQL is validated and executed read-only.</span></div>`;

  $("#send-question").onclick = submitQuestion;
  $("#ask").value = pendingQuestion;
  $("#ask").onkeydown = (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submitQuestion();
    }
  };
  if (pendingQuestion) $("#ask").focus();
  pendingQuestion = "";

  $("#copy-sql")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(currentSql);
      toast("SQL copied");
    } catch {
      toast("Clipboard access is unavailable");
    }
  });
  $("#edit-sql")?.addEventListener("click", () => {
    if (editorOpen) currentSql = $("#sql-editor").value;
    editorOpen = !editorOpen;
    renderChat();
  });
  $("#run-sql")?.addEventListener("click", executeCurrentSql);
  $("#export-csv")?.addEventListener("click", exportCsv);
}

async function submitQuestion() {
  const question = $("#ask").value.trim();
  if (!question) return;
  pendingQuestion = question;
  $("#send-question").disabled = true;
  try {
    currentRecord = await api("/api/ask", {
      method: "POST",
      body: JSON.stringify({ question }),
    });
    currentSql = currentRecord.sql || "";
    editorOpen = false;
    await refreshHistory();
    renderChat();
    if (!currentRecord.success) toast(currentRecord.message);
  } catch (error) {
    toast(error.message);
    $("#send-question").disabled = false;
  }
}

async function executeCurrentSql() {
  const sql = editorOpen ? $("#sql-editor").value : currentSql;
  if (!sql.trim()) return;
  $("#run-sql").disabled = true;
  try {
    currentRecord = await api("/api/execute", {
      method: "POST",
      body: JSON.stringify({ sql }),
    });
    currentSql = currentRecord.sql || sql;
    editorOpen = false;
    await refreshHistory();
    renderChat();
    if (!currentRecord.success) toast(currentRecord.message);
  } catch (error) {
    toast(error.message);
    $("#run-sql").disabled = false;
  }
}

function exportCsv() {
  if (!currentRecord?.result) return;
  const quote = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
  const lines = [currentRecord.result.columns, ...currentRecord.result.rows]
    .map((row) => row.map(quote).join(","));
  const link = document.createElement("a");
  const url = URL.createObjectURL(new Blob([lines.join("\r\n")], { type: "text/csv;charset=utf-8" }));
  link.href = url;
  link.download = "query-results.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderHistory() {
  const search = $("#hsearch").value.trim().toLowerCase();
  const records = history.filter((record) =>
    (historyFilter === "all" || (historyFilter === "ok" ? record.success : !record.success))
    && `${record.question} ${record.sql || ""}`.toLowerCase().includes(search));
  $("#hcount").textContent = `${records.length} of ${history.length} queries`;
  $("#hlist").innerHTML = records.length ? records.map((record) =>
    `<div class="hrow"><div><b>${escapeHtml(record.question)}</b><code>${escapeHtml((record.sql || record.message).replace(/\s+/g, " "))}</code></div>
      <span class="tag ${record.success ? "ok" : "err"}">${record.success ? "Succeeded" : "Failed"}</span>
      <span>${record.success ? `${record.row_count} rows` : "—"}</span>
      <span>${record.duration_ms} ms</span>
      <span style="display:flex;gap:4px;justify-content:flex-end"><button class="btn" data-open="${escapeHtml(record.id)}">${icons.play}Open</button></span></div>
      <div style="padding:0 15px 8px;font-size:9px;color:var(--t5);margin-top:-6px">${escapeHtml(formatTime(record.created_at))}</div>`
  ).join("") : '<div class="empty">No queries match your search.</div>';
  $$("[data-open]").forEach((button) => button.addEventListener("click", () => {
    currentRecord = history.find((record) => record.id === button.dataset.open) || null;
    currentSql = currentRecord?.sql || "";
    editorOpen = false;
    location.hash = "chat";
  }));
}

function renderRecent() {
  const recent = [...new Map(history.map((record) => [record.id, record])).values()].slice(0, 5);
  $("#recent").innerHTML = recent.map((record) =>
    `<button class="rq ${currentRecord?.id === record.id && route() === "chat" ? "on" : ""}" data-recent="${escapeHtml(record.id)}">${escapeHtml(record.question)}</button>`
  ).join("");
  $$("[data-recent]").forEach((button) => button.addEventListener("click", () => {
    currentRecord = history.find((record) => record.id === button.dataset.recent) || null;
    currentSql = currentRecord?.sql || "";
    editorOpen = false;
    location.hash = "chat";
  }));
}

function renderExplorer() {
  $("#v-explorer").querySelector(".head small").textContent = appState.connected
    ? `${appState.dialect.toUpperCase()} · ${schema.table_count} tables · read-only`
    : "Not connected";
  if (!appState.connected) {
    $("#tlist").innerHTML = '<div class="empty">Connect a database to inspect its schema.</div>';
    $("#tdetail").innerHTML = "";
    return;
  }
  const filter = $("#tsearch").value.trim().toLowerCase();
  const tables = schema.tables.filter((table) => table.name.toLowerCase().includes(filter));
  if (!tables.some((table) => table.name === selectedTable)) selectedTable = tables[0]?.name || "";
  $("#tlist").innerHTML = tables.map((table) =>
    `<button class="ti ${table.name === selectedTable ? "on" : ""}" data-table="${escapeHtml(table.name)}">${icons.table}<span>${escapeHtml(table.name)}</span><small>${table.row_estimate == null ? "" : Number(table.row_estimate).toLocaleString()}</small></button>`
  ).join("") || '<div class="empty">No tables found.</div>';
  $$("[data-table]").forEach((button) => button.addEventListener("click", () => {
    selectedTable = button.dataset.table;
    renderExplorer();
  }));
  const table = tables.find((item) => item.name === selectedTable);
  if (!table) {
    $("#tdetail").innerHTML = "";
    return;
  }
  const columns = table.columns.map((column) =>
    `<tr><td class="m">${escapeHtml(column.name)}</td><td class="m2">${escapeHtml(column.type)}</td><td>${column.key ? `<span class="tag ${column.key === "PRIMARY KEY" ? "w" : ""}">${escapeHtml(column.key)}</span>` : ""}</td><td>${column.nullable ? "Yes" : "No"}</td></tr>`
  ).join("");
  const relationships = table.relationships.map((relationship) =>
    `<tr><td class="m">${escapeHtml(relationship.from)}</td><td class="m">${escapeHtml(relationship.to)}</td><td>${escapeHtml(relationship.source)}</td></tr>`
  ).join("");
  $("#tdetail").innerHTML = `<div class="dh"><div><b>${escapeHtml(table.name)}</b><p>${table.row_estimate == null ? "Unknown row count" : `${Number(table.row_estimate).toLocaleString()} estimated rows`} · ${table.columns.length} columns · ${escapeHtml(table.kind)}</p></div><button class="btn pri" id="ask-table">${icons.send}Ask in chat</button></div>
    <div class="tw" style="border:0"><table><thead><tr><th>Column</th><th>Type</th><th>Key</th><th>Nullable</th></tr></thead><tbody>${columns}</tbody></table></div>
    <div class="dh"><div><b>Relationships</b><p>Declared or inferred join paths</p></div></div>
    ${relationships ? `<div class="tw" style="border:0"><table><thead><tr><th>From</th><th>To</th><th>Source</th></tr></thead><tbody>${relationships}</tbody></table></div>` : '<div class="empty">No relationships for this table.</div>'}`;
  $("#ask-table").onclick = () => {
    pendingQuestion = `Show the 10 most recent rows from ${table.name}`;
    currentRecord = null;
    currentSql = "";
    location.hash = "chat";
  };
}

function route() {
  const value = location.hash.slice(1);
  return ["chat", "history", "explorer"].includes(value) ? value : "chat";
}

function navigate() {
  const page = route();
  $$(".view").forEach((view) => view.classList.toggle("on", view.id === `v-${page}`));
  $$("nav a").forEach((link) => link.classList.toggle("on", link.dataset.r === page));
  $("#crumb").textContent = { chat: "Workspace", history: "Query History", explorer: "Database Explorer" }[page];
  if (page === "chat") renderChat();
  if (page === "history") renderHistory();
  if (page === "explorer") renderExplorer();
  renderRecent();
}

function openSettings() {
  $("#engine").value = appState.engine || "SQLite";
  $("#location").value = appState.location || "";
  $("#schemas").value = appState.schemas || "";
  $("#model").value = appState.model || "openai:gpt-4.1";
  $("#settings-error").textContent = appState.error || "";
  updateLocationHint();
  $("#settings-dialog").showModal();
}

function updateLocationHint() {
  const postgres = $("#engine").value === "PostgreSQL";
  $("#location-label").firstChild.textContent = postgres ? "PostgreSQL connection URI" : "SQLite database file";
  $("#location").placeholder = postgres ? "postgresql://user:password@host:5432/database" : "C:\\data\\app.db";
  $("#location").type = postgres ? "password" : "text";
  $("#location-hint").textContent = postgres
    ? (appState.using_environment_dsn
      ? "Leave blank to use the server's NL2SQL_DSN environment variable. Credentials are not sent back to the browser."
      : "Enter a PostgreSQL URI, or leave blank to use NL2SQL_DSN configured on the server.")
    : "The database is opened read-only. Relative SQLite paths are resolved from the project directory.";
}

async function connectDatabase(event) {
  event.preventDefault();
  const submit = $("#settings-form").querySelector('[type="submit"]');
  submit.disabled = true;
  $("#settings-error").textContent = "Connecting and inspecting schema...";
  try {
    appState = await api("/api/connect", {
      method: "POST",
      body: JSON.stringify({
        engine: $("#engine").value,
        location: $("#location").value.trim(),
        schemas: $("#schemas").value.trim(),
        model: $("#model").value.trim(),
        verify_joins: $("#verify-joins").checked,
      }),
    });
    updateConnectionStatus();
    await Promise.all([refreshSchema(), refreshHistory()]);
    $("#settings-dialog").close();
    currentRecord = null;
    currentSql = "";
    location.hash = "chat";
    toast(`Connected to ${appState.database}; inspected ${appState.table_count} tables`);
  } catch (error) {
    $("#settings-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
}

$("#newq").onclick = () => {
  currentRecord = null;
  currentSql = "";
  editorOpen = false;
  pendingQuestion = "";
  location.hash = "chat";
  if (route() === "chat") navigate();
};
$("#open-settings").onclick = openSettings;
$("#close-settings").onclick = () => $("#settings-dialog").close();
$("#cancel-settings").onclick = () => $("#settings-dialog").close();
$("#engine").onchange = updateLocationHint;
$("#settings-form").addEventListener("submit", connectDatabase);
$("#hsearch").oninput = renderHistory;
$("#hfilter").onclick = (event) => {
  const button = event.target.closest("button[data-f]");
  if (!button) return;
  historyFilter = button.dataset.f;
  $$("#hfilter button").forEach((item) => item.classList.toggle("on", item === button));
  renderHistory();
};
$("#tsearch").oninput = renderExplorer;
$("#settings-dialog").addEventListener("click", (event) => {
  if (event.target === $("#settings-dialog")) $("#settings-dialog").close();
});
document.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    $("#newq").click();
  }
});
addEventListener("hashchange", navigate);

async function boot() {
  try {
    appState = await api("/api/state");
    updateConnectionStatus();
    await Promise.all([refreshSchema(), refreshHistory()]);
  } catch (error) {
    toast(error.message);
  }
  navigate();
}

boot();
