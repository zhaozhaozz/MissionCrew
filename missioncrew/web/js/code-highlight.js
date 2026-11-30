/* ---- 零依赖轻量代码高亮与 Git Unified Diff 渲染器 ----
   单遍词法扫描避免嵌套替换破坏 HTML,行号独立列不参与复制选中;
   Diff 渲染同时支持行内(Inline)与并排(Split)两种视图。 */

const CODE_KEYWORDS = {
  python: new Set([
    "and", "as", "assert", "async", "await", "break", "case", "class", "continue",
    "def", "del", "elif", "else", "except", "False", "finally", "for", "from",
    "global", "if", "import", "in", "is", "lambda", "match", "None", "nonlocal",
    "not", "or", "pass", "raise", "return", "True", "try", "while", "with", "yield",
  ]),
  javascript: new Set([
    "async", "await", "break", "case", "catch", "class", "const", "continue",
    "debugger", "default", "delete", "do", "else", "export", "extends", "false",
    "finally", "for", "from", "function", "if", "import", "in", "instanceof",
    "let", "new", "null", "of", "return", "static", "super", "switch", "this",
    "throw", "true", "try", "typeof", "undefined", "var", "void", "while", "yield",
  ]),
  typescript: new Set([
    "abstract", "any", "as", "async", "await", "boolean", "break", "case", "catch",
    "class", "const", "continue", "declare", "default", "delete", "do", "else",
    "enum", "export", "extends", "false", "finally", "for", "from", "function",
    "if", "implements", "import", "in", "infer", "instanceof", "interface", "is",
    "keyof", "let", "module", "namespace", "never", "new", "null", "number",
    "object", "of", "private", "protected", "public", "readonly", "return", "static",
    "string", "super", "switch", "symbol", "this", "throw", "true", "try", "type",
    "typeof", "undefined", "unique", "unknown", "var", "void", "while", "yield",
  ]),
  go: new Set([
    "break", "case", "chan", "const", "continue", "default", "defer", "else",
    "fallthrough", "false", "for", "func", "go", "goto", "if", "import", "interface",
    "iota", "map", "nil", "package", "range", "return", "select", "struct", "switch",
    "true", "type", "var",
  ]),
  rust: new Set([
    "as", "async", "await", "break", "const", "continue", "crate", "dyn", "else",
    "enum", "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop",
    "match", "mod", "move", "mut", "pub", "ref", "return", "self", "Self", "static",
    "struct", "super", "trait", "true", "type", "unsafe", "use", "where", "while",
  ]),
  java: new Set([
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
    "class", "continue", "default", "do", "double", "else", "enum", "extends",
    "false", "final", "finally", "float", "for", "if", "implements", "import",
    "instanceof", "int", "interface", "long", "new", "null", "package", "private",
    "protected", "public", "record", "return", "sealed", "short", "static", "super",
    "switch", "synchronized", "this", "throw", "throws", "true", "try", "var", "void", "while",
  ]),
  c: new Set([
    "auto", "break", "case", "char", "const", "continue", "default", "do", "double",
    "else", "enum", "extern", "false", "float", "for", "goto", "if", "inline", "int",
    "long", "NULL", "register", "return", "short", "signed", "sizeof", "static",
    "struct", "switch", "true", "typedef", "union", "unsigned", "void", "volatile", "while",
  ]),
  cpp: new Set([
    "alignas", "auto", "bool", "break", "case", "catch", "char", "class", "const",
    "constexpr", "continue", "default", "delete", "do", "double", "else", "enum",
    "explicit", "export", "extern", "false", "float", "for", "friend", "goto", "if",
    "inline", "int", "long", "mutable", "namespace", "new", "noexcept", "nullptr",
    "operator", "override", "private", "protected", "public", "return", "short",
    "signed", "sizeof", "static", "struct", "switch", "template", "this", "throw",
    "true", "try", "typedef", "typename", "union", "unsigned", "using", "virtual",
    "void", "volatile", "while",
  ]),
  csharp: new Set([
    "abstract", "as", "async", "await", "base", "bool", "break", "byte", "case",
    "catch", "char", "class", "const", "continue", "decimal", "default", "delegate",
    "do", "double", "else", "enum", "event", "false", "finally", "float", "for",
    "foreach", "if", "in", "int", "interface", "internal", "is", "lock", "long",
    "namespace", "new", "null", "object", "override", "params", "private", "protected",
    "public", "readonly", "record", "ref", "return", "sealed", "short", "static",
    "string", "struct", "switch", "this", "throw", "true", "try", "typeof", "using",
    "var", "virtual", "void", "while",
  ]),
  bash: new Set([
    "case", "do", "done", "elif", "else", "esac", "export", "fi", "for", "function",
    "if", "in", "local", "readonly", "return", "select", "set", "then", "unset",
    "until", "while", "true", "false",
  ]),
  sql: new Set([
    "SELECT", "FROM", "WHERE", "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE",
    "CREATE", "TABLE", "INDEX", "VIEW", "DROP", "ALTER", "ADD", "JOIN", "LEFT",
    "RIGHT", "INNER", "OUTER", "ON", "AS", "AND", "OR", "NOT", "NULL", "IS", "IN",
    "ORDER", "BY", "GROUP", "HAVING", "LIMIT", "OFFSET", "UNION", "ALL", "DISTINCT",
    "PRIMARY", "KEY", "FOREIGN", "REFERENCES", "CASE", "WHEN", "THEN", "ELSE", "END",
  ]),
  dockerfile: new Set([
    "FROM", "RUN", "CMD", "LABEL", "EXPOSE", "ENV", "ADD", "COPY", "ENTRYPOINT",
    "VOLUME", "USER", "WORKDIR", "ARG", "ONBUILD", "STOPSIGNAL", "HEALTHCHECK", "SHELL", "AS",
  ]),
};
CODE_KEYWORDS.kotlin = CODE_KEYWORDS.java;
CODE_KEYWORDS.ruby = CODE_KEYWORDS.python;
CODE_KEYWORDS.php = CODE_KEYWORDS.javascript;
CODE_KEYWORDS.swift = CODE_KEYWORDS.rust;
CODE_KEYWORDS.lua = CODE_KEYWORDS.python;

const _HASH_COMMENT_LANGS = new Set(["python", "bash", "yaml", "toml", "ini", "ruby", "dockerfile", "makefile", "cmake"]);
const _SLASH_COMMENT_LANGS = new Set(["javascript", "typescript", "go", "rust", "java", "kotlin", "c", "cpp", "csharp", "css", "php", "swift", "json"]);
const _SQL_COMMENT_LANGS = new Set(["sql", "lua"]);

function _hlEsc(s) {
  return String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

/** 高亮单行源代码(超长行或未知语言安全退回转义纯文本)。 */
function highlightCodeLine(line, lang, state) {
  if (!line || line.length > 2000) return _hlEsc(line);
  const language = String(lang || "").toLowerCase();
  if (!language || language === "text") return _hlEsc(line);

  if (language === "diff") {
    if (line.startsWith("+++") || line.startsWith("---")) return `<span class="tok-keyword">${_hlEsc(line)}</span>`;
    if (line.startsWith("@@")) return `<span class="tok-type">${_hlEsc(line)}</span>`;
    if (line.startsWith("+")) return `<span class="tok-string">${_hlEsc(line)}</span>`;
    if (line.startsWith("-")) return `<span class="tok-attr">${_hlEsc(line)}</span>`;
    return _hlEsc(line);
  }

  if (language === "html" || language === "xml") {
    return _highlightMarkupLine(line);
  }
  if (language === "json") {
    return _highlightJsonLine(line);
  }
  if (language === "yaml" || language === "toml" || language === "ini") {
    return _highlightConfigLine(line);
  }

  const kwSet = CODE_KEYWORDS[language] || null;
  const allowHash = _HASH_COMMENT_LANGS.has(language);
  const allowSlash = _SLASH_COMMENT_LANGS.has(language);
  const allowSql = _SQL_COMMENT_LANGS.has(language);
  const isSql = language === "sql";

  let out = "";
  let i = 0;
  const n = line.length;

  while (i < n) {
    // 跨行块注释延续(/* ... */)
    if (state?.inBlockComment) {
      const end = line.indexOf("*/", i);
      if (end < 0) {
        out += `<span class="tok-comment">${_hlEsc(line.slice(i))}</span>`;
        return out;
      }
      out += `<span class="tok-comment">${_hlEsc(line.slice(i, end + 2))}</span>`;
      state.inBlockComment = false;
      i = end + 2;
      continue;
    }

    const ch = line[i];
    const next = i + 1 < n ? line[i + 1] : "";

    // 行注释与块注释
    if (allowSlash && ch === "/" && next === "/") {
      out += `<span class="tok-comment">${_hlEsc(line.slice(i))}</span>`;
      return out;
    }
    if (allowSlash && ch === "/" && next === "*") {
      const end = line.indexOf("*/", i + 2);
      if (end < 0) {
        if (state) state.inBlockComment = true;
        out += `<span class="tok-comment">${_hlEsc(line.slice(i))}</span>`;
        return out;
      }
      out += `<span class="tok-comment">${_hlEsc(line.slice(i, end + 2))}</span>`;
      i = end + 2;
      continue;
    }
    if (allowHash && ch === "#") {
      out += `<span class="tok-comment">${_hlEsc(line.slice(i))}</span>`;
      return out;
    }
    if (allowSql && ch === "-" && next === "-") {
      out += `<span class="tok-comment">${_hlEsc(line.slice(i))}</span>`;
      return out;
    }

    // 装饰器 / 预处理指令
    if ((language === "python" || language === "java" || language === "typescript") && ch === "@") {
      let j = i + 1;
      while (j < n && /[\w.]/.test(line[j])) j += 1;
      if (j > i + 1) {
        out += `<span class="tok-attr">${_hlEsc(line.slice(i, j))}</span>`;
        i = j;
        continue;
      }
    }
    if ((language === "c" || language === "cpp") && ch === "#" && !line.slice(0, i).trim()) {
      let j = i + 1;
      while (j < n && /[a-zA-Z_]/.test(line[j])) j += 1;
      out += `<span class="tok-keyword">${_hlEsc(line.slice(i, j))}</span>`;
      i = j;
      continue;
    }

    // 字符串字面量
    if (ch === '"' || ch === "'" || ch === "`") {
      const quote = ch;
      let j = i + 1;
      while (j < n) {
        if (line[j] === "\\") { j += 2; continue; }
        if (line[j] === quote) { j += 1; break; }
        j += 1;
      }
      out += `<span class="tok-string">${_hlEsc(line.slice(i, j))}</span>`;
      i = j;
      continue;
    }

    // 数字
    if (/[0-9]/.test(ch) && (i === 0 || !/[\w$]/.test(line[i - 1]))) {
      let j = i + 1;
      while (j < n && /[0-9a-fA-FxXoObB._eE]/.test(line[j])) j += 1;
      out += `<span class="tok-number">${_hlEsc(line.slice(i, j))}</span>`;
      i = j;
      continue;
    }

    // 标识符 / 关键字 / 类型 / 函数调用
    if (/[a-zA-Z_$]/.test(ch)) {
      let j = i + 1;
      while (j < n && /[\w$]/.test(line[j])) j += 1;
      const word = line.slice(i, j);
      const lookup = isSql ? word.toUpperCase() : word;
      if (kwSet && kwSet.has(lookup)) {
        out += `<span class="tok-keyword">${_hlEsc(word)}</span>`;
      } else if (j < n && line[j] === "(") {
        out += `<span class="tok-func">${_hlEsc(word)}</span>`;
      } else if (/^[A-Z][a-zA-Z0-9_]*$/.test(word) && word.length > 1) {
        out += `<span class="tok-type">${_hlEsc(word)}</span>`;
      } else {
        out += _hlEsc(word);
      }
      i = j;
      continue;
    }

    out += _hlEsc(ch);
    i += 1;
  }
  return out;
}

function _highlightJsonLine(line) {
  const re = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  let out = "";
  let last = 0;
  let match;
  while ((match = re.exec(line)) !== null) {
    if (match.index > last) out += _hlEsc(line.slice(last, match.index));
    const [full, str, colon, lit] = match;
    if (str && colon) out += `<span class="tok-attr">${_hlEsc(str)}</span>${_hlEsc(colon)}`;
    else if (str) out += `<span class="tok-string">${_hlEsc(str)}</span>`;
    else if (lit) out += `<span class="tok-keyword">${_hlEsc(lit)}</span>`;
    else out += `<span class="tok-number">${_hlEsc(full)}</span>`;
    last = re.lastIndex;
  }
  if (last < line.length) out += _hlEsc(line.slice(last));
  return out;
}

function _highlightConfigLine(line) {
  const trimmed = line.trimStart();
  if (trimmed.startsWith("#") || trimmed.startsWith(";")) {
    return `<span class="tok-comment">${_hlEsc(line)}</span>`;
  }
  if (/^\[[^\]]+\]\s*$/.test(trimmed)) {
    return `<span class="tok-type">${_hlEsc(line)}</span>`;
  }
  const kv = line.match(/^(\s*(?:-\s+)?)([^:=\s][^:=]*?)(\s*[:=]\s*)(.*)$/);
  if (!kv) return _hlEsc(line);
  const [, indent, key, sep, val] = kv;
  let valHtml;
  const vt = val.trim();
  if (!vt) valHtml = _hlEsc(val);
  else if (vt.startsWith("#")) valHtml = `<span class="tok-comment">${_hlEsc(val)}</span>`;
  else if (/^(true|false|null|yes|no|on|off)$/i.test(vt)) valHtml = `<span class="tok-keyword">${_hlEsc(val)}</span>`;
  else if (/^-?\d+(?:\.\d+)?$/.test(vt)) valHtml = `<span class="tok-number">${_hlEsc(val)}</span>`;
  else if ((vt.startsWith('"') && vt.endsWith('"')) || (vt.startsWith("'") && vt.endsWith("'")))
    valHtml = `<span class="tok-string">${_hlEsc(val)}</span>`;
  else valHtml = _hlEsc(val);
  return `${_hlEsc(indent)}<span class="tok-attr">${_hlEsc(key)}</span>${_hlEsc(sep)}${valHtml}`;
}

function _highlightMarkupLine(line) {
  const tokens = [];
  let i = 0;
  while (i < line.length) {
    if (line.startsWith("<!--", i)) {
      const end = line.indexOf("-->", i + 4);
      const slice = end < 0 ? line.slice(i) : line.slice(i, end + 3);
      tokens.push(`<span class="tok-comment">${_hlEsc(slice)}</span>`);
      i += slice.length;
      continue;
    }
    if (line[i] === "<") {
      const end = line.indexOf(">", i + 1);
      if (end > i) {
        const rawTag = line.slice(i, end + 1);
        const m = rawTag.match(/^(<\/?)([\w:-]+)([\s\S]*?)(\/?>)$/);
        if (m) {
          const attrRe = /([\w:-]+)(\s*=\s*)("[^"]*"|'[^']*'|[^\s>]+)/g;
          let attrs = "";
          let aLast = 0;
          let aMatch;
          while ((aMatch = attrRe.exec(m[3])) !== null) {
            if (aMatch.index > aLast) attrs += _hlEsc(m[3].slice(aLast, aMatch.index));
            attrs += `<span class="tok-attr">${_hlEsc(aMatch[1])}</span>${_hlEsc(aMatch[2])}<span class="tok-string">${_hlEsc(aMatch[3])}</span>`;
            aLast = attrRe.lastIndex;
          }
          if (aLast < m[3].length) attrs += _hlEsc(m[3].slice(aLast));
          tokens.push(`${_hlEsc(m[1])}<span class="tok-keyword">${_hlEsc(m[2])}</span>${attrs}${_hlEsc(m[4])}`);
          i = end + 1;
          continue;
        }
      }
    }
    const nextLt = line.indexOf("<", i + 1);
    const slice = nextLt < 0 ? line.slice(i) : line.slice(i, nextLt);
    tokens.push(_hlEsc(slice));
    i += slice.length;
  }
  return tokens.join("");
}

/** 渲染带行号与语法高亮的代码视图;超过 4000 行时自动退回纯文本加速渲染。 */
function highlightedCodeLinesHtml(text, language = "", { wrap = false, highlightLines = null } = {}) {
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");
  const useHighlight = Boolean(language) && lines.length <= 4000;
  const state = { inBlockComment: false };
  const hlStart = Number(highlightLines?.start) || 0;
  const hlEnd = Number(highlightLines?.end) || hlStart;
  const rows = lines.map((line, index) => {
    const lineNo = index + 1;
    const isHl = hlStart > 0 && lineNo >= hlStart && lineNo <= hlEnd;
    const html = useHighlight ? highlightCodeLine(line, language, state) : _hlEsc(line);
    return `<div class="text-line${isHl ? " line-hl" : ""}" data-line="${lineNo}">` +
      `<span class="line-no">${lineNo}</span>` +
      `<span class="line-text">${html || "&#8203;"}</span></div>`;
  }).join("");
  return `<div class="text-lines repo-code-lines${wrap ? " wrap" : ""}">${rows}</div>`;
}

/** 将后端解析的 Git Unified Diff hunks 渲染为行内(Inline)差异视图。 */
function renderGitInlineDiffHtml(diff) {
  if (!diff) return `<div class="empty">暂无差异内容</div>`;
  if (diff.is_binary) return `<div class="empty">二进制文件变更,无法按文本对比显示。</div>`;
  const hunks = diff.hunks || [];
  if (!hunks.length) return `<div class="empty">没有文本行变更（可能仅文件权限或空文件变更）。</div>`;

  const rows = [];
  for (const hunk of hunks) {
    rows.push(`<tr class="gd-hunk"><td colspan="3">${_hlEsc(hunk.header)}</td></tr>`);
    for (const line of hunk.lines || []) {
      const cls = line.kind === "add" ? "added"
        : line.kind === "del" ? "removed"
        : line.kind === "meta" ? "meta" : "";
      const prefix = line.kind === "add" ? "+"
        : line.kind === "del" ? "-"
        : line.kind === "context" ? " " : "";
      rows.push(`<tr class="gd-row ${cls}">` +
        `<td class="gd-no">${line.old_no ?? ""}</td>` +
        `<td class="gd-no">${line.new_no ?? ""}</td>` +
        `<td class="gd-code">${prefix}${_hlEsc(line.text) || "&#8203;"}</td></tr>`);
    }
  }
  return `<div class="gd-wrap"><table class="gd-table gd-inline"><tbody>${rows.join("")}</tbody></table></div>`;
}

/** 将 Git Unified Diff hunks 配对渲染为左右并排(Split)差异视图。 */
function renderGitSplitDiffHtml(diff) {
  if (!diff) return `<div class="empty">暂无差异内容</div>`;
  if (diff.is_binary) return `<div class="empty">二进制文件变更,无法按文本对比显示。</div>`;
  const hunks = diff.hunks || [];
  if (!hunks.length) return `<div class="empty">没有文本行变更（可能仅文件权限或空文件变更）。</div>`;

  const rows = [];
  const pushRow = (left, right) => {
    const lCls = left ? (left.kind === "del" ? "removed" : left.kind === "meta" ? "meta" : "") : "empty-cell";
    const rCls = right ? (right.kind === "add" ? "added" : right.kind === "meta" ? "meta" : "") : "empty-cell";
    rows.push(`<tr class="gd-row">` +
      `<td class="gd-no">${left?.old_no ?? ""}</td>` +
      `<td class="gd-code ${lCls}">${left ? (_hlEsc(left.text) || "&#8203;") : ""}</td>` +
      `<td class="gd-no">${right?.new_no ?? ""}</td>` +
      `<td class="gd-code ${rCls}">${right ? (_hlEsc(right.text) || "&#8203;") : ""}</td></tr>`);
  };

  for (const hunk of hunks) {
    rows.push(`<tr class="gd-hunk"><td colspan="4">${_hlEsc(hunk.header)}</td></tr>`);
    const lines = hunk.lines || [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (line.kind === "context" || line.kind === "meta") {
        pushRow(line, line);
        i += 1;
        continue;
      }
      // 连续的 del 与 add 块配对并排对齐
      const dels = [];
      const adds = [];
      while (i < lines.length && lines[i].kind === "del") { dels.push(lines[i]); i += 1; }
      while (i < lines.length && lines[i].kind === "add") { adds.push(lines[i]); i += 1; }
      const count = Math.max(dels.length, adds.length);
      for (let k = 0; k < count; k += 1) {
        pushRow(dels[k] || null, adds[k] || null);
      }
    }
  }
  return `<div class="gd-wrap"><table class="gd-table gd-split"><tbody>${rows.join("")}</tbody></table></div>`;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    highlightCodeLine,
    highlightedCodeLinesHtml,
    renderGitInlineDiffHtml,
    renderGitSplitDiffHtml,
  };
}
