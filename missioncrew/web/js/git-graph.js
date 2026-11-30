/* ---- Git Graph DAG 布局与 SVG 渲染(类似 VS Code Git Graph) ----
   纯函数模块:既在浏览器直接加载,也可在 Node 单测中加载验证。
   输入拓扑/日期有序的提交列表,计算每行的泳道列位、颜色与连接边,
   渲染逐行无缝拼接的 inline SVG 曲线图与分支/标签徽标。 */

const GIT_GRAPH_COLORS = [
  "#4f5dd5", "#1f9d57", "#d97706", "#cf4438", "#8b5cf6",
  "#0ea5e9", "#db2777", "#0d9488", "#ca8a04", "#6366f1",
];

const GIT_GRAPH_ROW_H = 28;
const GIT_GRAPH_COL_W = 14;
const GIT_GRAPH_PAD_X = 12;

/**
 * 为一组有序提交(新 -> 旧)计算 Git Graph 泳道布局。
 *
 * 约定:
 * - activeLanes[col] = { sha, color, dashed? } 表示该泳道正向下寻找目标提交 sha
 * - 每行结束后对 nextLanes 做向左紧缩(去空洞),避免分支结束后左侧长期留白
 * - isFiltered=true(搜索/单文件历史)时,不在当前结果集内的父提交不长期占用泳道
 */
function computeGitGraphLayout(commits, options = {}) {
  const list = Array.isArray(commits) ? commits : [];
  if (!list.length) {
    return { rows: [], maxCols: 1, svgWidth: GIT_GRAPH_PAD_X * 2 };
  }
  const isFiltered = Boolean(options.isFiltered);
  const visibleSet = new Set(list.map(c => c.hash));

  let activeLanes = [];   // [{ sha, color, dashed }]
  let nextColor = 0;
  let maxCols = 1;
  const rows = [];

  for (let rowIdx = 0; rowIdx < list.length; rowIdx += 1) {
    const commit = list[rowIdx];
    const hash = commit.hash;
    const isUncommitted = Boolean(commit.isUncommitted);
    const parents = Array.isArray(commit.parents) ? commit.parents : [];

    // 1. 找出所有正在等待当前提交的泳道
    const matching = [];
    for (let i = 0; i < activeLanes.length; i += 1) {
      if (activeLanes[i] && activeLanes[i].sha === hash) matching.push(i);
    }

    let commitCol;
    let commitColor;
    let incomingFromTop = false;
    let incomingDashed = false;
    const incomingCurves = [];

    if (matching.length > 0) {
      commitCol = matching[0];
      commitColor = activeLanes[commitCol].color;
      incomingFromTop = true;
      incomingDashed = Boolean(activeLanes[commitCol].dashed);
      for (let m = 1; m < matching.length; m += 1) {
        const fromCol = matching[m];
        incomingCurves.push({
          fromCol,
          toCol: commitCol,
          color: activeLanes[fromCol].color,
          dashed: Boolean(activeLanes[fromCol].dashed),
        });
      }
    } else {
      // 新分支顶点:复用首个空槽或追加到末尾
      const freeIdx = activeLanes.indexOf(null);
      commitCol = freeIdx >= 0 ? freeIdx : activeLanes.length;
      commitColor = isUncommitted ? -1 : (nextColor++ % GIT_GRAPH_COLORS.length);
      if (commitCol === activeLanes.length) activeLanes.push(null);
    }

    // 2. 构造本行结束后的未紧缩泳道数组 rawNext
    const rawNext = activeLanes.map((lane, i) => {
      if (!lane) return null;
      if (lane.sha === hash) return null;
      return { ...lane, _fromCol: i };
    });

    const usableParents = isFiltered
      ? parents.filter(p => visibleSet.has(p))
      : parents;

    // 确定每个父提交在 rawNext 中的槽位
    const parentTargets = [];   // [{ sha, rawCol, color, dashed }]
    const firstParent = usableParents[0] || null;
    if (firstParent) {
      const existingIdx = rawNext.findIndex(l => l && l.sha === firstParent);
      if (existingIdx >= 0) {
        // 第一父提交已在别的泳道上:向该泳道合拢,释放 commitCol
        parentTargets.push({
          sha: firstParent,
          rawCol: existingIdx,
          color: isUncommitted ? rawNext[existingIdx].color : commitColor,
          dashed: isUncommitted,
        });
      } else {
        // 沿当前泳道直下(若为未提交虚拟行,给 HEAD 分配首个真实颜色)
        const nextLaneColor = isUncommitted
          ? (nextColor++ % GIT_GRAPH_COLORS.length) : commitColor;
        rawNext[commitCol] = {
          sha: firstParent,
          color: nextLaneColor,
          dashed: isUncommitted,
          _fromCol: null,
        };
        parentTargets.push({
          sha: firstParent,
          rawCol: commitCol,
          color: nextLaneColor,
          dashed: isUncommitted,
        });
      }
    }

    // 合并提交的其余父提交(p1, p2...)
    for (let pIdx = 1; pIdx < usableParents.length; pIdx += 1) {
      const pSha = usableParents[pIdx];
      const existingIdx = rawNext.findIndex(l => l && l.sha === pSha);
      if (existingIdx >= 0) {
        parentTargets.push({
          sha: pSha,
          rawCol: existingIdx,
          color: rawNext[existingIdx].color,
          dashed: false,
        });
      } else {
        const freeIdx = rawNext.indexOf(null);
        const targetCol = freeIdx >= 0 ? freeIdx : rawNext.length;
        const branchColor = nextColor++ % GIT_GRAPH_COLORS.length;
        if (targetCol === rawNext.length) rawNext.push(null);
        rawNext[targetCol] = {
          sha: pSha,
          color: branchColor,
          dashed: false,
          _fromCol: null,
        };
        parentTargets.push({
          sha: pSha,
          rawCol: targetCol,
          color: branchColor,
          dashed: false,
        });
      }
    }

    // 3. 向左紧缩 rawNext 中的空洞,并建立 rawCol -> compactedCol 映射
    const compacted = [];
    const rawToCompacted = new Map();
    for (let i = 0; i < rawNext.length; i += 1) {
      if (rawNext[i]) {
        const newIdx = compacted.length;
        rawToCompacted.set(i, newIdx);
        compacted.push(rawNext[i]);
      }
    }

    // 4. 收集穿行边(顶部 -> 底部)和出边(中心 -> 底部)
    const passThrough = [];
    for (let newCol = 0; newCol < compacted.length; newCol += 1) {
      const lane = compacted[newCol];
      if (lane._fromCol !== null && lane._fromCol !== undefined) {
        passThrough.push({
          fromCol: lane._fromCol,
          toCol: newCol,
          color: lane.color,
          dashed: Boolean(lane.dashed),
        });
      }
    }

    const outgoing = parentTargets.map(pt => ({
      fromCol: commitCol,
      toCol: rawToCompacted.get(pt.rawCol),
      color: pt.color,
      dashed: pt.dashed,
    })).filter(edge => edge.toCol !== undefined);

    // 5. 更新下一行的 activeLanes(移除内部 _fromCol 标记)
    const rowCols = Math.max(activeLanes.length, commitCol + 1, compacted.length);
    if (rowCols > maxCols) maxCols = rowCols;

    activeLanes = compacted.map(lane => ({
      sha: lane.sha,
      color: lane.color,
      dashed: lane.dashed,
    }));

    // 若为未提交行,连线使用虚线色;普通行使用对应泳道色
    const colorHex = commitColor >= 0
      ? GIT_GRAPH_COLORS[commitColor % GIT_GRAPH_COLORS.length]
      : "var(--muted)";

    rows.push({
      hash,
      col: commitCol,
      colorIndex: commitColor,
      color: colorHex,
      isUncommitted,
      isMerge: parents.length > 1,
      isRoot: parents.length === 0,
      incomingFromTop,
      incomingDashed,
      incomingCurves,
      passThrough,
      outgoing,
    });
  }

  const svgWidth = Math.max(28, (maxCols - 1) * GIT_GRAPH_COL_W + GIT_GRAPH_PAD_X * 2);
  return { rows, maxCols, svgWidth };
}

function _ggColX(col) {
  return GIT_GRAPH_PAD_X + col * GIT_GRAPH_COL_W;
}

function _ggColorHex(colorIndex) {
  if (colorIndex < 0) return "var(--muted)";
  return GIT_GRAPH_COLORS[colorIndex % GIT_GRAPH_COLORS.length];
}

/** 渲染单行提交图 SVG(高度精确等于 GIT_GRAPH_ROW_H,保证跨行无缝连接)。 */
function renderGitGraphRowSvg(row, svgWidth, isHead = false) {
  const h = GIT_GRAPH_ROW_H;
  const mid = h / 2;
  const parts = [];

  const strokeAttr = (colorIndex, dashed) => {
    const col = _ggColorHex(colorIndex);
    return `stroke="${col}" stroke-width="2" fill="none" stroke-linecap="butt"${
      dashed ? ' stroke-dasharray="3 2.5"' : ""}`;
  };

  // 1. 穿行泳道(从顶到底:直线或平滑 S 曲线紧缩)
  for (const edge of row.passThrough) {
    const x1 = _ggColX(edge.fromCol);
    const x2 = _ggColX(edge.toCol);
    if (x1 === x2) {
      parts.push(`<line x1="${x1}" y1="0" x2="${x2}" y2="${h}" ${strokeAttr(edge.color, edge.dashed)}/>`);
    } else {
      parts.push(`<path d="M ${x1} 0 C ${x1} ${mid}, ${x2} ${mid}, ${x2} ${h}" ${strokeAttr(edge.color, edge.dashed)}/>`);
    }
  }

  // 2. 顶部汇入当前节点的直线与曲线
  const cx = _ggColX(row.col);
  if (row.incomingFromTop) {
    parts.push(`<line x1="${cx}" y1="0" x2="${cx}" y2="${mid}" ${strokeAttr(row.colorIndex, row.incomingDashed)}/>`);
  }
  for (const edge of row.incomingCurves) {
    const x1 = _ggColX(edge.fromCol);
    parts.push(`<path d="M ${x1} 0 C ${x1} ${mid * 0.7}, ${cx} ${mid * 0.3}, ${cx} ${mid}" ${strokeAttr(edge.color, edge.dashed)}/>`);
  }

  // 3. 当前节点向下连往父提交的直线或平滑曲线
  for (const edge of row.outgoing) {
    const x2 = _ggColX(edge.toCol);
    if (cx === x2) {
      parts.push(`<line x1="${cx}" y1="${mid}" x2="${x2}" y2="${h}" ${strokeAttr(edge.color, edge.dashed)}/>`);
    } else {
      parts.push(`<path d="M ${cx} ${mid} C ${cx} ${mid + mid * 0.65}, ${x2} ${mid + mid * 0.35}, ${x2} ${h}" ${strokeAttr(edge.color, edge.dashed)}/>`);
    }
  }

  // 4. 提交节点圆点(置于线条最上层)
  if (row.isUncommitted) {
    parts.push(`<circle cx="${cx}" cy="${mid}" r="4.5" fill="var(--card)" stroke="var(--warn)" stroke-width="1.8" stroke-dasharray="2.5 2"/>`);
  } else if (isHead) {
    parts.push(`<circle cx="${cx}" cy="${mid}" r="5.3" fill="var(--card)" stroke="${row.color}" stroke-width="2.2"/>`);
    parts.push(`<circle cx="${cx}" cy="${mid}" r="2.2" fill="${row.color}"/>`);
  } else if (row.isMerge) {
    parts.push(`<circle cx="${cx}" cy="${mid}" r="4.6" fill="var(--card)" stroke="${row.color}" stroke-width="2"/>`);
  } else {
    parts.push(`<circle cx="${cx}" cy="${mid}" r="3.8" fill="${row.color}"/>`);
  }

  return `<svg class="gg-svg" width="${svgWidth}" height="${h}" viewBox="0 0 ${svgWidth} ${h}" aria-hidden="true">${parts.join("")}</svg>`;
}

/**
 * 合并同一提交上的同名本地与远程分支徽标(如 main + origin/main -> main | origin),
 * 保持与 VS Code Git Graph 一致的清爽展示。
 */
function groupGitGraphRefs(refs) {
  const list = Array.isArray(refs) ? refs : [];
  if (!list.length) return [];

  const locals = new Map();
  const remotes = [];
  const others = [];

  for (const r of list) {
    if (r.kind === "head" || r.kind === "local") {
      locals.set(r.name, { ...r, remotes: [] });
    } else if (r.kind === "remote") {
      remotes.push(r);
    } else {
      others.push(r);
    }
  }

  const standaloneRemotes = [];
  for (const rem of remotes) {
    const shortName = rem.short || rem.name.split("/").slice(1).join("/");
    const remoteName = rem.remote || rem.name.split("/")[0];
    if (shortName && locals.has(shortName)) {
      locals.get(shortName).remotes.push(remoteName);
    } else {
      standaloneRemotes.push(rem);
    }
  }

  // HEAD 排最前,随后其他本地分支、独立远程分支、标签、stash
  const orderedLocals = [...locals.values()].sort((a, b) =>
    Number(Boolean(b.is_head)) - Number(Boolean(a.is_head))
    || a.name.localeCompare(b.name));
  return [...orderedLocals, ...standaloneRemotes, ...others];
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    GIT_GRAPH_COLORS,
    GIT_GRAPH_ROW_H,
    GIT_GRAPH_COL_W,
    GIT_GRAPH_PAD_X,
    computeGitGraphLayout,
    renderGitGraphRowSvg,
    groupGitGraphRefs,
  };
}
