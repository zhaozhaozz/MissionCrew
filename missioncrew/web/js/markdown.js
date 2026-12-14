/* ---- 统一 Markdown 阅读组件 ----
   所有文档型预览共用安全正文渲染和 YAML front matter 属性表。 */
const MISSIONCREW_RESOURCE_TYPES = new Set([
  "documents", "channels", "tasks", "dashboards", "guidelines", "skills",
  "automations", "recycle-bin", "settings", "repos",
]);

const REPO_EXTENSIONLESS_FILES = new Set([
  "makefile", "gnumakefile", "dockerfile", "license", "licence", "readme",
  "gemfile", "rakefile", "procfile", "jenkinsfile", "vagrantfile", "brewfile",
  "authors", "changelog", "contributing", "copying", "notice", "owners",
  "codeowners", "justfile", "taskfile", "caddyfile", "podfile", "fastfile",
]);

function parseMarkdownQuery(queryStr) {
  const out = {};
  const raw = String(queryStr || "").replace(/^\?/, "");
  if (!raw) return out;
  for (const part of raw.split("&")) {
    if (!part) continue;
    const eq = part.indexOf("=");
    const k = eq >= 0 ? part.slice(0, eq) : part;
    const v = eq >= 0 ? part.slice(eq + 1) : "";
    try { out[decodeURIComponent(k.replace(/\+/g, " "))] = decodeURIComponent(v.replace(/\+/g, " ")); }
    catch (_) { out[k] = v; }
  }
  return out;
}

function parseMarkdownLineAnchor(hashStr) {
  const match = String(hashStr || "").match(/^#L(\d+)(?:-L?(\d+))?$/i);
  if (!match) return null;
  const start = parseInt(match[1], 10);
  const end = match[2] ? parseInt(match[2], 10) : start;
  if (!Number.isFinite(start) || start < 1) return null;
  return { start, end: Number.isFinite(end) && end >= start ? end : start };
}

function guessRepoResourceKind(segments, trailingSlash, lines) {
  if (segments.length <= 1 || trailingSlash) return "dir";
  if (lines) return "file";
  const last = String(segments[segments.length - 1] || "");
  if (!last) return "dir";
  if (last.includes(".") || REPO_EXTENSIONLESS_FILES.has(last.toLowerCase())) return "file";
  return "dir";
}

/* 页面地址(地址栏里的 /<项目>/<页面>,如 /acme-shop/proj):没有 /resources 形式的页面
   只有这种地址,人从地址栏复制、旧消息里也有。只按形状识别成站内页面链接,项目是否
   存在留到点击时判断;不识别的话它会被当成文档库路径,点开只会报找不到文档。 */
const MISSIONCREW_PAGE_LINK = /^\/([\w-]+)\/(proj|settings|runtime-status)\/?$/;

function missionCrewPageReference(target) {
  const raw = String(target || "").trim().split(/[?#]/, 1)[0];
  let pathname = raw;
  if (/^https?:\/\//i.test(raw)) {
    try {
      const parsed = new URL(raw);
      if (parsed.origin !== location.origin) return null;
      pathname = parsed.pathname;
    } catch (_) { return null; }
  }
  const match = pathname.match(MISSIONCREW_PAGE_LINK);
  return match ? { projectId: match[1], tab: match[2],
                   url: `/${match[1]}/${match[2]}` } : null;
}

function canonicalMissionCrewResourceType(type) {
  return ({ boards: "dashboards", dashboard: "dashboards", panels: "dashboards" })[type]
    || type;
}

function missionCrewResourceUrl(projectId, type, ...segments) {
  const resourceType = canonicalMissionCrewResourceType(String(type || ""));
  if (!projectId || !MISSIONCREW_RESOURCE_TYPES.has(resourceType)) return "";
  const parts = ["resources", projectId, resourceType, ...segments.filter(Boolean)];
  return "/" + parts.map(value => encodeURIComponent(String(value))).join("/");
}

function missionCrewDocumentUrl(projectId, path = "") {
  return missionCrewResourceUrl(
    projectId, "documents", ...String(path).split("/").filter(Boolean));
}

function missionCrewResourceReference(target) {
  const raw = String(target || "").trim();
  const hashIdx = raw.indexOf("#");
  const hashStr = hashIdx >= 0 ? raw.slice(hashIdx) : "";
  const withoutHash = hashIdx >= 0 ? raw.slice(0, hashIdx) : raw;
  const queryIdx = withoutHash.indexOf("?");
  const queryStr = queryIdx >= 0 ? withoutHash.slice(queryIdx + 1) : "";
  let pathname = (queryIdx >= 0 ? withoutHash.slice(0, queryIdx) : withoutHash).replace(/\\/g, "/");
  if (/^https?:\/\//i.test(pathname)) {
    try {
      const parsed = new URL(pathname);
      if (parsed.origin !== location.origin) return null;
      pathname = parsed.pathname;
    } catch (_) { return null; }
  }
  const trailingSlash = pathname.length > 1 && pathname.endsWith("/");
  const rawParts = pathname.replace(/^\/+/, "").split("/");
  const decode = value => {
    try { return decodeURIComponent(value); } catch (_) { return value; }
  };
  if (rawParts[0] === "resources" && rawParts[1] && rawParts[2]) {
    const projectId = decode(rawParts[1]);
    const type = canonicalMissionCrewResourceType(decode(rawParts[2]));
    const segments = rawParts.slice(3).filter(Boolean).map(decode);
    if (MISSIONCREW_RESOURCE_TYPES.has(type)) {
      let url = missionCrewResourceUrl(projectId, type, ...segments);
      const query = type === "repos" ? parseMarkdownQuery(queryStr) : {};
      const lines = type === "repos" ? parseMarkdownLineAnchor(hashStr) : null;
      if (type === "repos") {
        if (trailingSlash && segments.length > 1) url += "/";
        const qsParts = [];
        if (query.wt) qsParts.push(`wt=${encodeURIComponent(query.wt)}`);
        if (query.rev) qsParts.push(`rev=${encodeURIComponent(query.rev)}`);
        if (query.mode) qsParts.push(`mode=${encodeURIComponent(query.mode)}`);
        if (query.git) qsParts.push(`git=${encodeURIComponent(query.git)}`);
        if (qsParts.length) url += `?${qsParts.join("&")}`;
        if (lines) url += lines.end > lines.start ? `#L${lines.start}-L${lines.end}` : `#L${lines.start}`;
      }
      const ref = { projectId, type, segments, url };
      if (type === "repos") {
        ref.query = query;
        ref.hash = lines ? (lines.end > lines.start ? `#L${lines.start}-L${lines.end}` : `#L${lines.start}`) : "";
        ref.lines = lines;
        ref.repoKind = guessRepoResourceKind(segments, trailingSlash, lines);
      }
      return ref;
    }
  }
  // 历史消息曾发布平台真实路径。只识别 MissionCrew 自有文档入口，
  // 立即转换成资源 URL；任意其他绝对路径仍不会成为可点击链接。
  let decoded = pathname;
  try { decoded = decodeURIComponent(pathname); } catch (_) { /* 保留原值 */ }
  let match = decoded.match(/(?:^|\/)\.missioncrew\/projects\/([^/]+)\/documents\/(.+)$/);
  if (!match)
    match = decoded.match(/(?:^|\/)\.missioncrew\/agent-workspaces\/([^/]+)\/.*?\/\.missioncrew\/documents\/(.+)$/);
  if (match) {
    const projectId = match[1], path = match[2];
    const segments = path.split("/").filter(Boolean);
    return { projectId, type: "documents", segments,
             url: missionCrewResourceUrl(projectId, "documents", ...segments) };
  }
  return null;
}

function missionCrewDocumentReference(target) {
  const resource = missionCrewResourceReference(target);
  if (!resource || resource.type !== "documents") return null;
  return { ...resource, path: resource.segments.join("/") };
}

/* Markdown 图片：只允许 http(s)、MissionCrew 文档库文件与宿主提供的
   imageResolver 解析结果；其他 scheme（data:、javascript: 等）一律不渲染。 */
let markdownImageResolver = null;

function missionCrewDocumentInlineUrl(projectId, path) {
  const encoded = String(path).split("/").filter(Boolean)
    .map(encodeURIComponent).join("/");
  return `/api/projects/${encodeURIComponent(projectId)}/documents/download/${encoded}?inline=1`;
}

function resolveMarkdownImageSource(target) {
  const src = String(target || "").trim();
  if (!src) return null;
  if (/^https?:\/\//i.test(src)) return src;
  const resource = missionCrewDocumentReference(src);
  if (resource) return missionCrewDocumentInlineUrl(resource.projectId, resource.path);
  if (/^[a-z][a-z0-9+.-]*:/i.test(src) || src.startsWith("#")) return null;
  return markdownImageResolver?.(src) || null;
}

/* ---- 复制按钮 ----
   围栏代码块与行内代码都带一个复制按钮。按钮是空元素,图标由 CSS 绘制,长文里成百个
   行内代码也不会撑大 DOM;点击统一由文件末尾挂在 document 上的委托处理,聊天、文档、
   任务、看板、角色卡等宿主只要经本组件渲染就自动生效,不需要各自挂钩子。 */
function markdownCopyButton({ inline = false, title = "复制" } = {}) {
  // 行内按钮只在悬停时浮现,不进 Tab 焦点序列,键盘用户不必在长文里逐个跳过
  return `<button type="button" class="markdown-copy"${inline ? ' tabindex="-1"' : ""}` +
    ` title="${title}"></button>`;
}

const MARKDOWN_BARE_URL_RE =
  /(^|[^\w/.-])((?:https?:\/\/|\/resources\/)[^\s<>'"\uE000\uE001，。；：！？、（）【】《》「」『』]+)/g;

function _replaceBareUrls(value, hold) {
  return value.replace(MARKDOWN_BARE_URL_RE, (full, prefix, rawUrl) => {
    const [url, tail] = _trimBareUrlTail(rawUrl);
    if (!url || url === "http://" || url === "https://") return full;
    const resource = missionCrewResourceReference(url);
    if (resource) return prefix + hold(_resourceLinkHtml(resource, esc(url))) + tail;
    if (/^https?:\/\//i.test(url)) {
      const page = missionCrewPageReference(url);
      if (page) {
        return prefix + hold(`<a href="${esc(page.url)}" data-page-link="${esc(page.url)}" ` +
          `onclick="return openMissionCrewPageLink(event,this.dataset.pageLink)">${esc(url)}</a>`) + tail;
      }
      return prefix + hold(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>`) + tail;
    }
    return full;
  });
}

function markdownInline(source) {
  return markdownInlineWithTokens(source, []);
}

/* 纯文本消息(如人类发送的聊天消息):保留原样换行与普通字符,只把显式 [文字](URL) 与
   裸 http(s)://、/resources/... 转成可点击链接,共用同一套图标与点击路由。 */
function linkifyPlainText(source) {
  const tokens = [];
  const hold = html => `\uE000${tokens.push(html) - 1}\uE001`;
  let value = String(source ?? "");
  value = value.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (full, label, target) => {
    const href = target.trim();
    const resource = missionCrewResourceReference(href);
    if (resource) return hold(_resourceLinkHtml(resource, esc(label)));
    const page = missionCrewPageReference(href);
    if (page) {
      return hold(`<a href="${esc(page.url)}" data-page-link="${esc(page.url)}" ` +
        `onclick="return openMissionCrewPageLink(event,this.dataset.pageLink)">${esc(label)}</a>`);
    }
    if (/^(https?:\/\/|mailto:)/i.test(href)) {
      return hold(`<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`);
    }
    return full;
  });
  value = _replaceBareUrls(value, hold);
  return esc(value).replace(/\uE000(\d+)\uE001/g, (_, index) => tokens[Number(index)]);
}

/* CommonMark 反斜杠转义与 LaTeX 数学公式:
   反斜杠后面的 ASCII 标点按字面输出,且不再参与链接、强调等标记匹配(Agent 常把 Issue
   标题里的 [Bug] 写成 \[Bug\] 放进链接文字)。行内代码段、数学公式($...$ / $$...$$ /
   \(...\))与反斜杠转义在同一次从左到右的扫描里识别:代码段与数学公式内的反斜杠、下划线、
   星号均原样保留,\` / \$ 则是字面字符而不开启代码或公式。被转义的字符先编成只含码位
   数字的占位符,链接目标与图片 alt 取值时还原成原字符,正文最后统一还原并做 HTML 转义。 */
const MARKDOWN_ASCII_PUNCT = /^[!-/:-@\[-`{-~]$/;
const MARKDOWN_ESCAPED_CHAR = /\uE002(\d+)\uE003/g;

function markdownMathBlockHtml(source) {
  return `<div class="markdown-math markdown-math-block" data-math-display="block">` +
    markdownCopyButton({ title: "复制源码" }) +
    `<pre class="markdown-math-source"><code class="language-math">${esc(source)}</code></pre></div>`;
}

function markdownMathInlineHtml(source, display = false) {
  const kind = display ? "block" : "inline";
  const cls = display ? "markdown-math markdown-math-display" : "markdown-math markdown-math-inline";
  return `<span class="${cls}" data-math-display="${kind}">` +
    `<code class="markdown-math-source">${esc(source)}</code></span>`;
}

function _hasEvenBackslashesBefore(text, pos) {
  let count = 0;
  for (let k = pos - 1; k >= 0 && text[k] === "\\"; k -= 1) count += 1;
  return count % 2 === 0;
}

function _isInsideLinkOrUrl(text, pos) {
  let k = pos - 1;
  while (k >= 0 && !/\s/.test(text[k])) {
    if (text[k] === ")") return false;
    if (text[k] === "(" && k > 0 && text[k - 1] === "]") return true;
    k -= 1;
  }
  return /^https?:\/\//i.test(text.slice(k + 1, pos));
}

function _findInlineParenMathEnd(text, start) {
  for (let j = start; j < text.length - 1; j += 1) {
    if (text[j] === "\n") return -1;
    if (text[j] === "\\") {
      if (text[j + 1] === ")") return j;
      j += 1;
    }
  }
  return -1;
}

function _findInlineDoubleDollarEnd(text, start) {
  for (let j = start; j < text.length - 1; j += 1) {
    if (text[j] === "\n") return -1;
    if (text[j] === "\\") { j += 1; continue; }
    if (text[j] === "$" && text[j + 1] === "$") return j;
  }
  return -1;
}

function _findInlineSingleDollarEnd(text, start) {
  for (let j = start; j < text.length; j += 1) {
    if (text[j] === "\n") return -1;
    if (text[j] === "\\") { j += 1; continue; }
    if (text[j] === "$") {
      if (text[j + 1] === "$") return -1;
      if (j === start || /\s/.test(text[j - 1])) return -1;
      const after = j + 1 < text.length ? text[j + 1] : "";
      if (/[A-Za-z0-9]/.test(after)) return -1;
      return j;
    }
  }
  return -1;
}

function tokenizeMarkdownInline(value, hold) {
  let out = "";
  for (let i = 0; i < value.length;) {
    const ch = value[i];
    if (ch === "`") {
      if (value[i + 1] !== "`") {
        const close = value.indexOf("`", i + 1);
        const nl = value.indexOf("\n", i + 1);
        if (close > i + 1 && (nl < 0 || close < nl)) {
          const code = value.slice(i + 1, close);
          out += hold(`<code>${esc(code)}${markdownCopyButton({ inline: true })}</code>`);
          i = close + 1;
          continue;
        }
      }
      out += ch;
      i += 1;
      continue;
    }
    if (ch === "\\" && i + 1 < value.length) {
      const next = value[i + 1];
      if (next === "(") {
        const prev = i > 0 ? value[i - 1] : "";
        if (!/[A-Za-z0-9_/]/.test(prev) && !_isInsideLinkOrUrl(value, i)) {
          const end = _findInlineParenMathEnd(value, i + 2);
          if (end > i + 2) {
            const body = value.slice(i + 2, end).trim();
            if (body) {
              out += hold(markdownMathInlineHtml(body, false));
              i = end + 2;
              continue;
            }
          }
        }
      }
      if (MARKDOWN_ASCII_PUNCT.test(next)) {
        out += `\uE002${next.charCodeAt(0)}\uE003`;
        i += 2;
        continue;
      }
      out += ch;
      i += 1;
      continue;
    }
    if (ch === "$" && !_isInsideLinkOrUrl(value, i)) {
      if (value[i + 1] === "$") {
        const end = _findInlineDoubleDollarEnd(value, i + 2);
        if (end > i + 2) {
          const body = value.slice(i + 2, end).trim();
          if (body) {
            out += hold(markdownMathInlineHtml(body, true));
            i = end + 2;
            continue;
          }
        }
        out += "$$";
        i += 2;
        continue;
      }
      const prev = i > 0 ? value[i - 1] : "";
      const next = i + 1 < value.length ? value[i + 1] : "";
      if (next && !/\s/.test(next) && !/[A-Za-z0-9]/.test(prev)) {
        const end = _findInlineSingleDollarEnd(value, i + 1);
        if (end > i + 1) {
          const body = value.slice(i + 1, end);
          out += hold(markdownMathInlineHtml(body, false));
          i = end + 1;
          continue;
        }
      }
      out += ch;
      i += 1;
      continue;
    }
    out += ch;
    i += 1;
  }
  return out;
}

function markdownUnescape(value) {
  return String(value).replace(MARKDOWN_ESCAPED_CHAR, (_, code) => String.fromCharCode(Number(code)));
}

function _trimBareUrlTail(raw) {
  let url = raw;
  let tail = "";
  while (url.length) {
    const ch = url[url.length - 1];
    if (/[.,;:!?。，；：！？、】》」』'"`]/.test(ch)) {
      tail = ch + tail;
      url = url.slice(0, -1);
      continue;
    }
    if (ch === ")" && (url.match(/\(/g) || []).length < (url.match(/\)/g) || []).length) {
      tail = ch + tail;
      url = url.slice(0, -1);
      continue;
    }
    if (ch === "]" && (url.match(/\[/g) || []).length < (url.match(/\]/g) || []).length) {
      tail = ch + tail;
      url = url.slice(0, -1);
      continue;
    }
    break;
  }
  return [url, tail];
}

function _resourceLinkHtml(resource, labelHtml) {
  const kindAttr = resource.type === "repos"
    ? ` data-repo-kind="${esc(resource.repoKind || "file")}"` : "";
  return `<a href="${esc(resource.url)}" data-resource-link="${esc(resource.url)}"${kindAttr} ` +
    `onclick="return openMissionCrewResourceLink(event,this.dataset.resourceLink)">${labelHtml}</a>`;
}

// 链接标题可以包含代码等行内标记；递归解析时必须复用占位符表。
function markdownInlineWithTokens(source, tokens, insideLink = false) {
  const hold = html => `\uE000${tokens.push(html) - 1}\uE001`;
  let value = tokenizeMarkdownInline(String(source ?? ""), hold);
  // 表格单元格写不了多行,GFM 惯例用 <br> 分行:只放行这一个标签(在代码段与反斜杠转义
  // 之后识别,`<br>` 与 \<br> 仍按字面输出),其余 HTML 照旧整体转义成文本。
  value = value.replace(/<br\s*\/?>/gi, () => hold("<br>"));
  value = value.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g,
    (_, alt, target) => {
      const src = resolveMarkdownImageSource(markdownUnescape(target));
      if (!src) return alt;   // 无法安全解析：按普通文本处理（后续统一转义）
      const attrs = `class="markdown-image" src="${esc(src)}" ` +
        `alt="${esc(markdownUnescape(alt))}" loading="lazy"`;
      // 独立图片点击放大预览(挂在 img 上兼顾 iOS Safari 点击触发);包在链接里的徽章/图片保持跳转
      return hold(inLink => inLink
        ? `<img ${attrs}>`
        : `<img ${attrs} title="点击预览" onclick="openMarkdownImagePreview(this)">`);
    });
  if (!insideLink) {
    value = value.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g,
      (_, label, target) => {
        const safeLabel = markdownInlineWithTokens(label, tokens, true);
        const href = markdownUnescape(target).trim();
        const resource = missionCrewResourceReference(href);
        if (resource) return hold(_resourceLinkHtml(resource, safeLabel));
        const page = missionCrewPageReference(href);
        if (page)
          return hold(`<a href="${esc(page.url)}" data-page-link="${esc(page.url)}" ` +
            `onclick="return openMissionCrewPageLink(event,this.dataset.pageLink)">${safeLabel}</a>`);
        if (/^(https?:\/\/|mailto:)/i.test(href))
          return hold(`<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${safeLabel}</a>`);
        if (href.startsWith("#")) return hold(`<a href="${esc(href)}">${safeLabel}</a>`);
        if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return hold(safeLabel);
        return hold(`<a href="#" data-doc-link="${esc(href)}" ` +
          `onclick="return openMarkdownDocumentLink(event,this.dataset.docLink)">${safeLabel}</a>`);
      });
    // 裸 URL 自动识别:站内 /resources/... 与外部 http(s)://(代码段和显式链接已被占位保护)
    value = _replaceBareUrls(value, hold);
  }
  // `_`/`__` 按 CommonMark:两侧都是字母或数字的下划线不是强调定界符(snake_case 标识符、
  // nullius_main_adapter 这类路径保持原样),定界符内侧也不能是空白;`*` 允许词内强调,不受此限
  let html = esc(value)
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^\p{L}\p{N}_])__([^_\s](?:[^_]*[^_\s])?)__(?![\p{L}\p{N}_])/gu,
      "$1<strong>$2</strong>")
    .replace(/~~([^~]+)~~/g, "<del>$1</del>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
    .replace(/(^|[^\p{L}\p{N}_])_([^_\s](?:[^_\n]*[^_\s])?)_(?![\p{L}\p{N}_])/gu,
      "$1<em>$2</em>")
    .replace(MARKDOWN_ESCAPED_CHAR, (_, code) => esc(String.fromCharCode(Number(code))));
  return html.replace(/\uE000(\d+)\uE001/g, (_, index) => {
    const token = tokens[Number(index)];
    return typeof token === "function" ? token(insideLink) : token;
  });
}

function markdownTableCells(line) {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  const cells = [];
  let cell = "";
  for (let index = 0; index < trimmed.length;) {
    if (trimmed[index] === "`") {
      const opening = trimmed.slice(index).match(/^`+/)[0];
      let closing = index + opening.length;
      while (closing < trimmed.length) {
        closing = trimmed.indexOf("`", closing);
        if (closing < 0) break;
        const candidate = trimmed.slice(closing).match(/^`+/)[0];
        if (candidate.length === opening.length) break;
        closing += candidate.length;
      }
      if (closing >= 0 && closing < trimmed.length) {
        const end = closing + opening.length;
        cell += trimmed.slice(index, end);
        index = end;
        continue;
      }
    }
    if (trimmed[index] === "|" && trimmed[index - 1] !== "\\") {
      cells.push(cell.trim().replace(/\\\|/g, "|"));
      cell = "";
    } else {
      cell += trimmed[index];
    }
    index += 1;
  }
  cells.push(cell.trim().replace(/\\\|/g, "|"));
  return cells;
}

/* ---- 围栏代码块 ----
   按 CommonMark:3 个以上反引号或波浪号开栏,其后整行都是信息串(反引号围栏的信息串不得
   含反引号,否则那是行内代码),首个词是语言。Agent 引用代码常写 ```14:29:src/a.ts 这类
   「起行:止行:路径」信息串,只认 [\w+-] 会把开栏行当正文,之后围栏内外整体颠倒。 */
function markdownFenceOpen(line) {
  const match = String(line ?? "").match(/^\s*(`{3,}|~{3,})(.*)$/);
  if (!match || (match[1][0] === "`" && match[2].includes("`"))) return null;
  const info = match[2].trim();
  const cited = info.match(/^(\d+):(\d+):(\S.*)$/);
  return {
    marker: match[1],
    language: cited ? "" : info.split(/\s+/)[0],
    citation: cited ? { start: Number(cited[1]), end: Number(cited[2]), path: cited[3] } : null,
  };
}

// 闭栏须是同种字符且不短于开栏(```` 围栏内可嵌 ```),其后多余文字从宽忽略,仍算闭栏
function markdownFenceClose(line, marker) {
  return new RegExp(`^\\s*${marker[0]}{${marker.length},}`).test(line);
}

function _hasUnescapedDoubleDollar(text) {
  for (let i = 0; i < text.length - 1; i += 1) {
    if (text[i] === "$" && text[i + 1] === "$" && _hasEvenBackslashesBefore(text, i)) return true;
  }
  return false;
}

function _hasUnescapedCloseBracketMath(text) {
  for (let i = 0; i < text.length - 1; i += 1) {
    if (text[i] === "\\" && text[i + 1] === "]" && _hasEvenBackslashesBefore(text, i)) return true;
  }
  return false;
}

/* 块级数学公式:支持 $$...$$(单行或多行)与独立行 \[...\]。必须找到对应闭界才成块,
   避免流式输出尚未闭合或孤立 $$ 吞掉后文;行内链接里的 \[Bug\] 不在行首独立成行,不受影响。 */
function markdownMathBlock(lines, index) {
  const line = lines[index] || "";
  const dollarOpen = line.match(/^\s*\$\$(.*)$/);
  if (dollarOpen) {
    const rest = dollarOpen[1];
    const singleClose = rest.match(/^(.*?)\$\$\s*$/);
    if (singleClose && _hasEvenBackslashesBefore(rest, singleClose[1].length)) {
      const body = singleClose[1].trim();
      if (body && !_hasUnescapedDoubleDollar(body)) {
        return { html: markdownMathBlockHtml(body), next: index + 1 };
      }
      return null;
    }
    // 同行已出现未转义 $$ 但后面还有正文(如 "$$E=mc^2$$ 是质能方程"),按行内公式处理而非跨行吞并
    if (_hasUnescapedDoubleDollar(rest)) return null;
    const body = rest.trim() ? [rest] : [];
    for (let end = index + 1; end < lines.length; end += 1) {
      const candidate = lines[end];
      const close = candidate.match(/^(.*?)\$\$\s*$/);
      if (close && _hasEvenBackslashesBefore(candidate, close[1].length)) {
        if (close[1].trim()) body.push(close[1]);
        const source = body.join("\n").trim();
        if (!source) return null;
        return { html: markdownMathBlockHtml(source), next: end + 1 };
      }
      body.push(candidate);
    }
    return null;
  }

  const bracketOpen = line.match(/^\s*\\\[(.*)$/);
  if (bracketOpen) {
    const rest = bracketOpen[1];
    const singleClose = rest.match(/^(.*)\\\]\s*$/);
    if (singleClose && _hasEvenBackslashesBefore(rest, singleClose[1].length)) {
      const body = singleClose[1].trim();
      if (body && !_hasUnescapedCloseBracketMath(body)) {
        return { html: markdownMathBlockHtml(body), next: index + 1 };
      }
      return null;
    }
    if (_hasUnescapedCloseBracketMath(rest)) return null;
    const body = rest.trim() ? [rest] : [];
    for (let end = index + 1; end < lines.length; end += 1) {
      const candidate = lines[end];
      const close = candidate.match(/^(.*)\\\]\s*$/);
      if (close && _hasEvenBackslashesBefore(candidate, close[1].length)) {
        if (close[1].trim()) body.push(close[1]);
        const source = body.join("\n").trim();
        if (!source) return null;
        return { html: markdownMathBlockHtml(source), next: end + 1 };
      }
      body.push(candidate);
    }
    return null;
  }

  return null;
}

function markdownBlockStart(lines, index) {
  const line = lines[index] || "";
  return Boolean(markdownFenceOpen(line)) || Boolean(markdownMathBlock(lines, index))
    || /^(#{1,6})\s+/.test(line)
    || /^\s*(?:[-*+] |\d+[.)] )/.test(line) || /^\s*>/.test(line)
    || /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)
    || (line.includes("|") && /^\s*\|?\s*:?-{3,}:?/.test(lines[index + 1] || ""));
}

/* ---- 列表解析 ----
   列表按缩进递归解析：记录每项的「内容起始列」，缩进不小于它的后续行都属于
   该项正文，交给 miniMarkdown 递归渲染，从而支持子列表、多段落等嵌套块。 */
function markdownListItem(line) {
  const match = String(line ?? "").match(/^([ \t]*)([-*+]|\d+[.)])([ \t]+)(.*)$/);
  if (!match) return null;
  const [, indent, marker, gap, text] = match;
  return {
    indent: indent.length,
    ordered: /^\d/.test(marker),
    number: parseInt(marker, 10),
    contentIndent: indent.length + marker.length + gap.length,
    text,
  };
}

// 紧凑列表项不显示段落间距：去掉首段的 <p> 包裹，子块保持原样。
function markdownTightItem(html) {
  return html.replace(/^<p>([\s\S]*?)<\/p>(?:\n|$)/, "$1");
}

function markdownList(lines, start) {
  const first = markdownListItem(lines[start]);
  const ordered = first.ordered;
  const items = [];
  let current = null;
  let loose = false;
  let blanks = 0;
  let index = start;

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) { blanks += 1; index += 1; continue; }

    const item = markdownListItem(line);
    const indent = line.length - line.replace(/^[ \t]*/, "").length;
    if (item && item.indent < (current ? current.contentIndent : Infinity)) {
      // 同级新项；标记类型不同说明是另一个列表，留给外层重新解析
      if (item.ordered !== ordered) break;
      if (blanks) loose = true;
      current = { contentIndent: item.contentIndent, lines: [item.text] };
      items.push(current);
    } else if (current && indent >= current.contentIndent) {
      if (blanks) { current.lines.push(""); loose = true; }
      current.lines.push(line.slice(current.contentIndent));
    } else if (current && !blanks && !markdownBlockStart(lines, index)) {
      current.lines.push(line.trim());   // 懒续行：缩进不足的段落后续行
    } else {
      break;
    }
    blanks = 0;
    index += 1;
  }

  const body = items.map(item => {
    const html = miniMarkdown(item.lines.join("\n"));
    return `<li>${loose ? html : markdownTightItem(html)}</li>`;
  }).join("");
  const tag = ordered ? "ol" : "ul";
  // 起始序号只由首项决定，显式的 3./5. 才能接着上文继续编号
  const attribute = ordered && Number.isFinite(first.number) && first.number !== 1
    ? ` start="${first.number}"` : "";
  return { html: `<${tag}${attribute}>${body}</${tag}>`, next: index };
}

function miniMarkdown(text) {
  // 项目内容来自用户和 Agent，先按块解析并逐段转义，避免 Markdown 预览注入 HTML。
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");
  const output = [];
  for (let index = 0; index < lines.length;) {
    const line = lines[index];
    if (!line.trim()) { index += 1; continue; }

    const fence = markdownFenceOpen(line);
    if (fence) {
      const body = [];
      index += 1;
      while (index < lines.length && !markdownFenceClose(lines[index], fence.marker))
        body.push(lines[index++]);
      if (index < lines.length) index += 1;
      const source = esc(body.join("\n"));
      if (fence.language.toLowerCase() === "mermaid") {
        // 图表围栏输出待渲染容器并保留源码:diagrams.js 按需加载 Mermaid 渲染成 SVG,
        // 渲染库缺失或语法错误时读者仍能看到原文。
        output.push(`<div class="markdown-diagram" data-diagram="mermaid">` +
          markdownCopyButton({ title: "复制源码" }) +
          `<pre class="markdown-diagram-source"><code class="language-mermaid">${source}</code></pre></div>`);
        continue;
      }
      if (fence.language.toLowerCase() === "math") {
        // 数学围栏输出待渲染容器并保留源码:math.js 按需加载 KaTeX 渲染,失败时回退源码。
        output.push(markdownMathBlockHtml(body.join("\n")));
        continue;
      }
      // 代码块套一层容器:复制按钮定位在容器上,pre 横向滚动时按钮不跟着滚走
      // 引用块把「路径:行号」作为标题条显示,读者能知道这段代码出自哪里
      const { citation } = fence;
      const title = citation ? `<div class="markdown-code-title">${esc(citation.path)}:` +
        `${citation.start}${citation.end !== citation.start ? `-${citation.end}` : ""}</div>` : "";
      const language = fence.language ? ` class="language-${esc(fence.language)}"` : "";
      output.push(`<div class="markdown-code">${title}${markdownCopyButton()}` +
        `<pre><code${language}>${source}</code></pre></div>`);
      continue;
    }

    const mathBlock = markdownMathBlock(lines, index);
    if (mathBlock) {
      output.push(mathBlock.html);
      index = mathBlock.next;
      continue;
    }

    const heading = line.match(/^(#{1,6})\s+(.+?)\s*#*$/);
    if (heading) {
      const level = heading[1].length;
      const slug = heading[2].replace(/[^\p{L}\p{N}\s-]/gu, "").trim()
        .replace(/\s+/g, "-").toLowerCase();
      output.push(`<h${level}${slug ? ` id="${esc(slug)}"` : ""}>${markdownInline(heading[2])}</h${level}>`);
      index += 1;
      continue;
    }

    if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      output.push("<hr>");
      index += 1;
      continue;
    }

    if (/^\s*>/.test(line)) {
      const quote = [];
      while (index < lines.length && /^\s*>/.test(lines[index]))
        quote.push(lines[index++].replace(/^\s*>\s?/, ""));
      output.push(`<blockquote>${miniMarkdown(quote.join("\n"))}</blockquote>`);
      continue;
    }

    if (markdownListItem(line)) {
      const list = markdownList(lines, index);
      output.push(list.html);
      index = list.next;
      continue;
    }

    if (line.includes("|") && /^\s*\|?\s*:?-{3,}:?(?:\s*\|\s*:?-{3,}:?)+\s*\|?\s*$/.test(lines[index + 1] || "")) {
      const headers = markdownTableCells(line);
      index += 2;
      const rows = [];
      while (index < lines.length && lines[index].includes("|") && lines[index].trim())
        rows.push(markdownTableCells(lines[index++]));
      output.push(`<div class="markdown-table-wrap"><table><thead><tr>${headers.map(cell =>
        `<th>${markdownInline(cell)}</th>`).join("")}</tr></thead><tbody>${rows.map(row =>
        `<tr>${headers.map((_, column) => `<td>${markdownInline(row[column] || "")}</td>`).join("")}</tr>`
      ).join("")}</tbody></table></div>`);
      continue;
    }

    const paragraph = [line];
    index += 1;
    while (index < lines.length && lines[index].trim() && !markdownBlockStart(lines, index))
      paragraph.push(lines[index++]);
    output.push(`<p>${paragraph.map(markdownInline).join("<br>")}</p>`);
  }
  return output.join("\n");
}

function splitMarkdownFrontmatter(markdown) {
  const normalized = String(markdown ?? "").replace(/\r\n?/g, "\n");
  if (!normalized.startsWith("---\n"))
    return { frontmatter: null, content: normalized };
  const remainder = normalized.slice(4);
  const closing = remainder.match(/^---[ \t]*$/m);
  if (!closing) return { frontmatter: null, content: normalized };
  return {
    frontmatter: remainder.slice(0, closing.index).replace(/\n$/, ""),
    content: remainder.slice(closing.index + closing[0].length).replace(/^\n/, ""),
  };
}

function markdownFrontmatterTableHtml(source) {
  const rows = [];
  let current = null;
  for (const line of String(source ?? "").replace(/\r\n?/g, "\n").split("\n")) {
    const property = line.match(/^([A-Za-z_][\w.-]*):(?:[ \t]*(.*))?$/);
    if (property) {
      current = { key: property[1], value: property[2] || "" };
      rows.push(current);
    } else if (current) {
      const continuation = line.replace(/^(?: {2}|\t)/, "");
      current.value += `${current.value ? "\n" : ""}${continuation}`;
    } else if (line.trim()) {
      current = { key: "YAML", value: line };
      rows.push(current);
    }
  }
  return `<div class="markdown-table-wrap"><table class="markdown-frontmatter-table">
    <thead><tr><th>属性</th><th>值</th></tr></thead>
    <tbody>${rows.map(row => `<tr><th scope="row">${esc(row.key)}</th>
      <td><code class="markdown-frontmatter-value">${esc(row.value)}</code></td></tr>`).join("")}</tbody>
  </table></div>`;
}

function markdownPreviewHtml(markdown, { showFrontmatter = true, imageResolver = null } = {}) {
  const parsed = splitMarkdownFrontmatter(markdown);
  const properties = showFrontmatter && parsed.frontmatter !== null
    ? markdownFrontmatterTableHtml(parsed.frontmatter) : "";
  const previousResolver = markdownImageResolver;
  markdownImageResolver = imageResolver;
  try {
    return `${properties}${miniMarkdown(parsed.content)}`;
  } finally {
    markdownImageResolver = previousResolver;
  }
}

/* ---- 复制按钮的点击委托 ----
   行内按钮的父元素就是那个 code;块级按钮与 pre 同在 .markdown-code / .markdown-diagram
   容器里。用捕获阶段监听:行内代码可能出现在链接文字里,要抢在链接自身的 onclick 之前
   吃掉这次点击。渲染器也在无 DOM 的测试环境里执行,挂监听前先确认 document 存在。 */
function markdownCopySource(button) {
  if (button.copySource !== undefined) return button.copySource;
  const code = button.parentElement?.matches("code") ? button.parentElement
    : button.closest(".markdown-code, .markdown-diagram, .markdown-math-block")?.querySelector("pre > code");
  if (!code) return "";
  const clone = code.cloneNode(true);
  clone.querySelectorAll(".markdown-copy").forEach(node => node.remove());
  return clone.textContent;
}

const markdownCopyTimers = new WeakMap();   // 按钮 → 恢复图标的定时器

async function handleMarkdownCopyClick(button) {
  const copied = await copyTextToClipboard(markdownCopySource(button));
  if (!copied) {
    if (typeof toast === "function") toast("复制失败,请手动选中后复制", "error");
    return;
  }
  const restore = button.dataset.copyTitle || (button.dataset.copyTitle = button.title);
  button.classList.add("copied");
  button.title = "已复制";
  clearTimeout(markdownCopyTimers.get(button));
  markdownCopyTimers.set(button, setTimeout(() => {
    button.classList.remove("copied");
    button.title = restore;
  }, 1500));
}

function openMarkdownImagePreview(img) {
  if (!img || img.closest?.("a[href]")) return;
  const selection = globalThis.getSelection?.();
  if (selection && !selection.isCollapsed) return;
  if (typeof openImagePreview !== "function") return;
  const src = img.currentSrc || img.getAttribute?.("src") || img.src;
  if (!src) return;
  openImagePreview(src, img.getAttribute?.("alt") || img.alt || "");
}

if (typeof document !== "undefined") {
  document.addEventListener("click", event => {
    const button = event.target.closest?.(".markdown-copy");
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    handleMarkdownCopyClick(button);
  }, true);
}
