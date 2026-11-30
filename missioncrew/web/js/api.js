/* ---------------- 通用请求 ---------------- */
async function api(method, url, body) {
  const r = await fetch(url, {
    method, headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    const detail = err.detail || `请求失败 (${r.status})`;
    toast(detail, "error", 8000);   // 非阻塞报错,不打断当前页面
    const error = new Error(detail);
    error.status = r.status;
    error.detail = detail;
    throw error;
  }
  return r.json();
}

let traitMeta = { abilities: {}, tiers: [], effort_options: {} };
async function ensureTraits() {
  if (!Object.keys(traitMeta.abilities).length)
    traitMeta = await (await fetch("/api/traits")).json();
}

