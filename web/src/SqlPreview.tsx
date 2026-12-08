import { format as formatSql } from "sql-formatter";

type SqlTokenKind =
  | "keyword"
  | "function"
  | "string"
  | "number"
  | "comment"
  | "identifier"
  | "parameter"
  | "operator"
  | "punctuation";

interface SqlToken {
  text: string;
  kind?: SqlTokenKind;
}

const SQL_KEYWORDS = new Set(
  `ALL AND ANY AS ASC BETWEEN BY CASE CAST CROSS CURRENT_DATE CURRENT_TIMESTAMP DESC DISTINCT
   ELSE END EXCEPT EXISTS FALSE FETCH FILTER FIRST FOLLOWING FOR FROM FULL GROUP HAVING ILIKE IN
   INNER INTERSECT IS JOIN LATERAL LEFT LIKE LIMIT NATURAL NOT NULL NULLS OFFSET ON OR ORDER OUTER
   OVER PARTITION PRECEDING RANGE RECURSIVE RIGHT ROW ROWS SELECT THEN TIES TRUE UNION UNBOUNDED
   UNKNOWN USING WHEN WHERE WINDOW WITH`.split(/\s+/),
);

function formatSqlForPreview(sql: string, dialect: string): string {
  const normalizedDialect = dialect.toLowerCase();
  const language = normalizedDialect.includes("postgres")
    ? "postgresql"
    : normalizedDialect.includes("sqlite")
      ? "sqlite"
      : normalizedDialect.includes("bigquery")
        ? "bigquery"
        : "sql";
  try {
    return formatSql(sql, { language, keywordCase: "upper", tabWidth: 2 }).trim();
  } catch {
    return sql.trim();
  }
}

function tokenizeSql(sql: string): SqlToken[] {
  const tokens: SqlToken[] = [];
  let index = 0;
  const push = (text: string, kind?: SqlTokenKind) => tokens.push({ text, kind });
  const consumeQuoted = (closing: string): string => {
    const start = index++;
    while (index < sql.length) {
      if (sql[index] === closing) {
        if (sql[index + 1] === closing) {
          index += 2;
          continue;
        }
        index++;
        break;
      }
      if (sql[index] === "\\" && index + 1 < sql.length) index++;
      index++;
    }
    return sql.slice(start, index);
  };

  while (index < sql.length) {
    const start = index;
    const char = sql[index];

    if (/\s/.test(char)) {
      while (index < sql.length && /\s/.test(sql[index])) index++;
      push(sql.slice(start, index));
    } else if (sql.startsWith("--", index)) {
      while (index < sql.length && sql[index] !== "\n") index++;
      push(sql.slice(start, index), "comment");
    } else if (sql.startsWith("/*", index)) {
      const end = sql.indexOf("*/", index + 2);
      index = end < 0 ? sql.length : end + 2;
      push(sql.slice(start, index), "comment");
    } else if (char === "'") {
      push(consumeQuoted("'"), "string");
    } else if (char === '"' || char === "`") {
      push(consumeQuoted(char), "identifier");
    } else if (char === "[") {
      push(consumeQuoted("]"), "identifier");
    } else if (char === "$" && /^\$[A-Za-z_][A-Za-z0-9_]*\$|^\$\$/.test(sql.slice(index))) {
      const delimiter = sql.slice(index).match(/^\$[A-Za-z_][A-Za-z0-9_]*\$|^\$\$/)?.[0] ?? "$$";
      const end = sql.indexOf(delimiter, index + delimiter.length);
      index = end < 0 ? sql.length : end + delimiter.length;
      push(sql.slice(start, index), "string");
    } else if (/\d/.test(char)) {
      const number = sql.slice(index).match(/^\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/)?.[0];
      index += number?.length ?? 1;
      push(sql.slice(start, index), "number");
    } else if (/[A-Za-z_]/.test(char)) {
      const word = sql.slice(index).match(/^[A-Za-z_][A-Za-z0-9_$]*/)?.[0] ?? char;
      index += word.length;
      const next = sql.slice(index).match(/^\s*\(/);
      const kind = SQL_KEYWORDS.has(word.toUpperCase())
        ? "keyword"
        : next
          ? "function"
          : undefined;
      push(word, kind);
    } else if (char === "$" && /^\$\d+/.test(sql.slice(index))) {
      index += sql.slice(index).match(/^\$\d+/)?.[0].length ?? 1;
      push(sql.slice(start, index), "parameter");
    } else if ((char === ":" || char === "@") && sql[index + 1] !== char
        && /^[A-Za-z_]/.test(sql[index + 1] ?? "")) {
      index += 2;
      while (index < sql.length && /[\w$]/.test(sql[index])) index++;
      push(sql.slice(start, index), "parameter");
    } else if (char === "?" || sql.startsWith("::", index)) {
      index += sql.startsWith("::", index) ? 2 : 1;
      push(sql.slice(start, index), "operator");
    } else if (/[=<>!+\-*/%|&^~]/.test(char)) {
      index++;
      if (index < sql.length && /^(?:=|>|\|)$/.test(sql[index])) index++;
      push(sql.slice(start, index), "operator");
    } else if (/[(),.;]/.test(char)) {
      index++;
      push(char, "punctuation");
    } else {
      index++;
      push(char);
    }
  }
  return tokens;
}

export default function SqlPreview({ sql, dialect }: { sql: string; dialect: string }) {
  const formattedSql = formatSqlForPreview(sql, dialect).replace(/\r\n?/g, "\n");
  const lines: SqlToken[][] = [[]];

  for (const token of tokenizeSql(formattedSql)) {
    const chunks = token.text.split("\n");
    chunks.forEach((chunk, index) => {
      if (chunk) lines[lines.length - 1].push({ text: chunk, kind: token.kind });
      if (index < chunks.length - 1) lines.push([]);
    });
  }

  return (
    <pre className="sql-code" aria-label="Formatted SQL script"><code>
      {lines.map((line, index) => (
        <span className="sql-line" key={index}>
          <span className="sql-line-number" aria-hidden="true">{index + 1}</span>
          <span className="sql-line-content">{line.length
            ? line.map((token, tokenIndex) => token.kind
              ? <span className={`sql-${token.kind}`} key={tokenIndex}>{token.text}</span>
              : <span key={tokenIndex}>{token.text}</span>)
            : " "}</span>
        </span>
      ))}
    </code></pre>
  );
}
