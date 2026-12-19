"""本地代码仓文件阅览、子目录 Git 识别、Git Graph 与 Worktree 测试。"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from missioncrew.api import create_app


def _client(seeded) -> TestClient:
    return TestClient(create_app())


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_git_repo(path: Path, branch: str = "main") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", branch)
    _git(path, "config", "user.name", "Alice Tester")
    _git(path, "config", "user.email", "alice@example.com")
    return path


def _commit_file(repo: Path, rel: str, content: str, message: str) -> str:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def test_repo_browser_tree_preview_search_and_security(seeded, tmp_path):
    client = _client(seeded)
    repo = tmp_path / "plain-code"
    (repo / "src").mkdir(parents=True)
    (repo / ".github").mkdir()
    (repo / "README.md").write_text("# Hello Repo\n\n![pic](img.png)\n", encoding="utf-8")
    (repo / "src" / "app.py").write_text("def greet(name):\n    return f'hi {name}'\n", encoding="utf-8")
    (repo / "page.html").write_text("<h1>Hi</h1><script>alert(1)</script>", encoding="utf-8")
    (repo / "bin.dat").write_bytes(b"\x00\x01\x02\xffbinary")
    (repo / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    (repo / ".env.example").write_text("KEY=1\n", encoding="utf-8")

    outside = tmp_path / "secret.txt"
    outside.write_text("TOP SECRET", encoding="utf-8")
    (repo / "escape_link.txt").symlink_to(outside)

    res = client.post("/api/projects/webshop/resources", json={"target": str(repo)}).json()
    rid = res["id"]

    # 总览:无 git 仓但识别 README
    ov = client.get(f"/api/projects/webshop/resources/{rid}/overview").json()
    assert ov["path_exists"] is True
    assert ov["remote_only"] is False
    assert ov["git_repos"] == []
    assert ov["readme_path"] == "README.md"

    # 目录树默认显示点文件,目录在前文件在后
    tree = client.get(f"/api/projects/webshop/resources/{rid}/tree").json()
    names = [e["name"] for e in tree["entries"]]
    assert ".github" in names
    assert ".env.example" in names
    assert names.index("src") < names.index("README.md")

    hidden_off = client.get(
        f"/api/projects/webshop/resources/{rid}/tree?show_hidden=false").json()
    hidden_names = [e["name"] for e in hidden_off["entries"]]
    assert ".github" not in hidden_names
    assert ".env.example" not in hidden_names

    # 文件预览分类:Python / Markdown / HTML / Image / Binary
    py = client.get(f"/api/projects/webshop/resources/{rid}/file?path=src/app.py").json()
    assert py["kind"] == "text"
    assert py["language"] == "python"
    assert py["lines"] == 3
    assert "def greet" in py["content"]

    md = client.get(f"/api/projects/webshop/resources/{rid}/file?path=README.md").json()
    assert md["kind"] == "markdown"

    img = client.get(f"/api/projects/webshop/resources/{rid}/file?path=img.png").json()
    assert img["kind"] == "image"
    assert img["content"] is None

    binary = client.get(f"/api/projects/webshop/resources/{rid}/file?path=bin.dat").json()
    assert binary["kind"] == "binary"

    # HTML 内联预览必须带 CSP sandbox 头
    html_resp = client.get(
        f"/api/projects/webshop/resources/{rid}/raw/page.html?inline=1")
    assert html_resp.status_code == 200
    assert "sandbox" in html_resp.headers.get("content-security-policy", "")
    assert html_resp.headers.get("x-content-type-options") == "nosniff"
    # 原文件带内容 ETag + no-cache,刷新时未变化回 304
    assert html_resp.headers.get("cache-control") == "no-cache"
    cached = client.get(
        f"/api/projects/webshop/resources/{rid}/raw/page.html?inline=1",
        headers={"If-None-Match": html_resp.headers["etag"]})
    assert cached.status_code == 304
    assert cached.content == b""

    # 文件搜索
    search = client.get(
        f"/api/projects/webshop/resources/{rid}/search?q=app.py").json()
    assert any(item["path"] == "src/app.py" for item in search["results"])

    # 路径越界与逃逸符号链接拦截
    assert client.get(
        f"/api/projects/webshop/resources/{rid}/file?path=../secret.txt").status_code == 400
    assert client.get(
        f"/api/projects/webshop/resources/{rid}/file?path=/etc/passwd").status_code == 400
    assert client.get(
        f"/api/projects/webshop/resources/{rid}/file?path=escape_link.txt").status_code == 403

    # 纯远程资源返回 remote_only
    remote = client.post("/api/projects/webshop/resources",
                         json={"target": "https://github.com/acme/demo.git"}).json()
    rem_ov = client.get(
        f"/api/projects/webshop/resources/{remote['id']}/overview").json()
    assert rem_ov["remote_only"] is True
    assert client.get(
        f"/api/projects/webshop/resources/{remote['id']}/tree").status_code == 400


def test_repo_browser_git_status_diff_and_unborn_repo(seeded, tmp_path):
    client = _client(seeded)
    repo = _init_git_repo(tmp_path / "status-repo")
    res = client.post("/api/projects/webshop/resources", json={"target": str(repo)}).json()
    rid = res["id"]

    # 空仓库(无任何提交)不能报错
    ov0 = client.get(f"/api/projects/webshop/resources/{rid}/overview").json()
    assert ov0["git_repos"][0]["unborn"] is True
    log0 = client.get(f"/api/projects/webshop/resources/{rid}/git/log").json()
    assert log0["unborn"] is True
    assert log0["commits"] == []

    # 产生初始提交并制造已暂存/未暂存/未跟踪/忽略文件
    (repo / ".gitignore").write_text("*.log\nignored_dir/\n", encoding="utf-8")
    _commit_file(repo, ".gitignore", "*.log\nignored_dir/\n", "init ignore")
    _commit_file(repo, "pkg/core.py", "a = 1\nb = 2\n", "add core")
    _commit_file(repo, "pkg/staged.py", "x = 1\n", "add staged")

    # 未暂存修改
    (repo / "pkg" / "core.py").write_text("a = 1\nb = 20\nc = 30\n", encoding="utf-8")
    # 已暂存修改
    (repo / "pkg" / "staged.py").write_text("x = 2\n", encoding="utf-8")
    _git(repo, "add", "pkg/staged.py")
    # 未跟踪新文件
    (repo / "pkg" / "new_note.txt").write_text("line1\nline2\n", encoding="utf-8")
    # 被 .gitignore 忽略的文件和目录
    (repo / "debug.log").write_text("ignored", encoding="utf-8")
    (repo / "ignored_dir").mkdir()
    (repo / "ignored_dir" / "x.txt").write_text("ignored", encoding="utf-8")

    # 根目录树:pkg 文件夹聚合状态,debug.log 与 ignored_dir 标记为 ignored
    root_tree = client.get(f"/api/projects/webshop/resources/{rid}/tree").json()
    by_name = {e["name"]: e for e in root_tree["entries"]}
    assert by_name["pkg"]["dir_status"] == "M"
    assert by_name["debug.log"]["ignored"] is True
    assert by_name["ignored_dir"]["ignored"] is True

    # 子目录树展示单文件状态
    pkg_tree = client.get(f"/api/projects/webshop/resources/{rid}/tree?path=pkg").json()
    pkg_map = {e["name"]: e for e in pkg_tree["entries"]}
    assert pkg_map["core.py"]["unstaged_status"] == "M"
    assert pkg_map["staged.py"]["staged_status"] == "M"
    assert pkg_map["new_note.txt"]["git_status"] == "?"

    # Git 状态分组
    st = client.get(f"/api/projects/webshop/resources/{rid}/git/status").json()
    assert [i["path"] for i in st["unstaged"]] == ["pkg/core.py"]
    assert [i["path"] for i in st["staged"]] == ["pkg/staged.py"]
    assert [i["path"] for i in st["untracked"]] == ["pkg/new_note.txt"]
    assert st["counts"]["total"] == 3

    # 未暂存 / 已暂存 / 未跟踪 Diff
    d_unstaged = client.get(
        f"/api/projects/webshop/resources/{rid}/git/diff?path=pkg/core.py").json()
    assert d_unstaged["additions"] == 2
    assert d_unstaged["deletions"] == 1
    assert len(d_unstaged["hunks"]) == 1

    d_staged = client.get(
        f"/api/projects/webshop/resources/{rid}/git/diff?path=pkg/staged.py&staged=true").json()
    assert d_staged["additions"] == 1
    assert d_staged["deletions"] == 1

    d_untracked = client.get(
        f"/api/projects/webshop/resources/{rid}/git/diff?path=pkg/new_note.txt&untracked=true").json()
    assert d_untracked["additions"] == 2
    assert d_untracked["hunks"][0]["lines"][0]["text"] == "line1"


def test_repo_browser_subdirectory_git_repos_detection(seeded, tmp_path):
    """支持子目录 Git 识别:根目录本身非 git 仓,子目录包含多个独立 git 仓。"""
    client = _client(seeded)
    workspace = tmp_path / "poly-workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("workspace notes\n", encoding="utf-8")

    backend = _init_git_repo(workspace / "backend", branch="main")
    _commit_file(backend, "server.py", "PORT = 8000\n", "init backend")
    (backend / "server.py").write_text("PORT = 9000\n", encoding="utf-8")

    frontend = _init_git_repo(workspace / "apps" / "frontend", branch="feat/ui")
    _commit_file(frontend, "index.ts", "export const v = 1;\n", "init frontend")

    res = client.post("/api/projects/webshop/resources",
                      json={"target": str(workspace)}).json()
    rid = res["id"]

    ov = client.get(f"/api/projects/webshop/resources/{rid}/overview").json()
    rels = [r["rel_path"] for r in ov["git_repos"]]
    assert rels == ["apps/frontend", "backend"]
    by_rel = {r["rel_path"]: r for r in ov["git_repos"]}
    assert by_rel["backend"]["branch"] == "main"
    assert by_rel["backend"]["dirty"] is True
    assert by_rel["apps/frontend"]["branch"] == "feat/ui"
    assert by_rel["apps/frontend"]["dirty"] is False

    # 根目录树标注 backend 为子目录 git 仓且带脏标记
    root_tree = client.get(f"/api/projects/webshop/resources/{rid}/tree").json()
    root_map = {e["name"]: e for e in root_tree["entries"]}
    assert root_map["backend"]["git_repo"] is True
    assert root_map["backend"]["git_repo_info"]["branch"] == "main"
    assert root_map["backend"]["git_repo_info"]["dirty"] is True
    assert root_map["backend"]["dir_status"] == "M"

    # 可独立查询各子目录 git 仓的状态、提交图与差异
    be_status = client.get(
        f"/api/projects/webshop/resources/{rid}/git/status?git_repo=backend").json()
    assert be_status["unstaged"][0]["path"] == "backend/server.py"

    fe_log = client.get(
        f"/api/projects/webshop/resources/{rid}/git/log?git_repo=apps/frontend").json()
    assert fe_log["head_branch"] == "feat/ui"
    assert fe_log["commits"][0]["subject"] == "init frontend"

    be_diff = client.get(
        f"/api/projects/webshop/resources/{rid}/git/diff?git_repo=backend&path=backend/server.py").json()
    assert be_diff["additions"] == 1 and be_diff["deletions"] == 1


def test_repo_browser_git_graph_log_merge_commit_detail_and_file_history(seeded, tmp_path):
    """验证 Git Graph 后端记录:分支、标签、合并提交、根提交、搜索、分页与历史快照。"""
    client = _client(seeded)
    repo = _init_git_repo(tmp_path / "graph-repo", branch="main")
    c1 = _commit_file(repo, "a.txt", "v1\n", "root commit")
    _git(repo, "tag", "v0.1.0")
    c2 = _commit_file(repo, "a.txt", "v2\n", "main step")

    # 切出特性分支提交再合并回 main
    _git(repo, "checkout", "-q", "-b", "feat/login", c1)
    c_feat = _commit_file(repo, "auth.py", "def login():\n    return True\n", "feat: add login")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "feat/login", "-m", "Merge feat/login into main")
    c_merge = _git(repo, "rev-parse", "HEAD")

    res = client.post("/api/projects/webshop/resources", json={"target": str(repo)}).json()
    rid = res["id"]

    # 全部分支提交记录
    log = client.get(f"/api/projects/webshop/resources/{rid}/git/log?limit=2").json()
    assert log["head"] == c_merge
    assert log["head_branch"] == "main"
    assert len(log["commits"]) == 2
    assert log["has_more"] is True
    assert c_merge == log["commits"][0]["hash"]
    assert len(log["commits"][0]["parents"]) == 2
    assert any(b["name"] == "feat/login" for b in log["branches"]["local"])
    assert any(t["name"] == "v0.1.0" for t in log["branches"]["tags"])

    # 翻页加载剩余提交
    page2 = client.get(f"/api/projects/webshop/resources/{rid}/git/log?limit=10&skip=2").json()
    all_hashes = [c["hash"] for c in log["commits"] + page2["commits"]]
    assert set(all_hashes) == {c1, c2, c_feat, c_merge}

    # 分支筛选
    feat_log = client.get(
        f"/api/projects/webshop/resources/{rid}/git/log?branch=feat/login").json()
    assert [c["hash"] for c in feat_log["commits"]] == [c_feat, c1]

    # 搜索提交(按主题与按 SHA 前缀)
    by_msg = client.get(
        f"/api/projects/webshop/resources/{rid}/git/log?search=add login").json()
    assert [c["hash"] for c in by_msg["commits"]] == [c_feat]
    by_sha = client.get(
        f"/api/projects/webshop/resources/{rid}/git/log?search={c1[:7]}").json()
    assert [c["hash"] for c in by_sha["commits"]] == [c1]

    # 单文件历史筛选
    file_hist = client.get(
        f"/api/projects/webshop/resources/{rid}/git/log?path=auth.py").json()
    assert c_feat in [c["hash"] for c in file_hist["commits"]]
    assert c2 not in [c["hash"] for c in file_hist["commits"]]

    # 合并提交与根提交的变更文件详情 + 提交 diff + 历史版本文件预览
    merge_detail = client.get(
        f"/api/projects/webshop/resources/{rid}/git/commit?sha={c_merge}").json()
    assert merge_detail["parents"] == [c2, c_feat]
    assert any(f["path"] == "auth.py" and f["status"] == "A" for f in merge_detail["files"])

    root_detail = client.get(
        f"/api/projects/webshop/resources/{rid}/git/commit?sha={c1}").json()
    assert root_detail["parents"] == []
    assert root_detail["files"][0]["path"] == "a.txt"
    assert root_detail["files"][0]["additions"] == 1

    commit_diff = client.get(
        f"/api/projects/webshop/resources/{rid}/git/diff?commit={c_feat}&path=auth.py").json()
    assert commit_diff["additions"] == 2
    assert commit_diff["hunks"][0]["lines"][0]["text"] == "def login():"

    rev_file = client.get(
        f"/api/projects/webshop/resources/{rid}/file?path=a.txt&revision={c1}").json()
    assert rev_file["content"] == "v1\n"


def test_repo_browser_git_worktrees_detection_and_switching(seeded, tmp_path):
    """识别列出全部 Git Worktree(含分支/detached/locked/脏状态),并安全切换浏览。"""
    client = _client(seeded)
    main_repo = _init_git_repo(tmp_path / "app-main", branch="main")
    c1 = _commit_file(main_repo, "README.md", "main readme\n", "initial")

    wt_feat = tmp_path / "app-feat"
    _git(main_repo, "worktree", "add", "-q", "-b", "feat/wt-ui", str(wt_feat))
    (wt_feat / "wt_only.py").write_text("WT = True\n", encoding="utf-8")

    wt_detached = tmp_path / "app-detached"
    _git(main_repo, "worktree", "add", "-q", "--detach", str(wt_detached), c1)
    _git(main_repo, "worktree", "lock", "--reason", "CI check", str(wt_detached))

    unrelated = tmp_path / "unrelated-dir"
    unrelated.mkdir()
    (unrelated / "nope.txt").write_text("forbidden", encoding="utf-8")

    res = client.post("/api/projects/webshop/resources",
                      json={"target": str(main_repo)}).json()
    rid = res["id"]

    # Overview 与 /git/worktrees 均列出 3 条 worktree 及准确元数据
    ov = client.get(f"/api/projects/webshop/resources/{rid}/overview").json()
    wts = {Path(w["path"]).resolve(): w for w in ov["worktrees"]}
    assert len(wts) == 3
    assert wts[main_repo.resolve()]["is_main"] is True
    assert wts[main_repo.resolve()]["branch"] == "main"
    assert wts[wt_feat.resolve()]["is_main"] is False
    assert wts[wt_feat.resolve()]["branch"] == "feat/wt-ui"
    assert wts[wt_feat.resolve()]["dirty"] is True
    assert wts[wt_feat.resolve()]["changes_count"] == 1
    assert wts[wt_detached.resolve()]["detached"] is True
    assert wts[wt_detached.resolve()]["locked"] is True
    assert wts[wt_detached.resolve()]["locked_reason"] == "CI check"

    wt_api = client.get(f"/api/projects/webshop/resources/{rid}/git/worktrees").json()
    assert len(wt_api["groups"]) == 1
    assert len(wt_api["groups"][0]["worktrees"]) == 3

    # 切换到关联的 feat worktree 浏览文件、目录树和状态
    wt_ov = client.get(
        f"/api/projects/webshop/resources/{rid}/overview",
        params={"worktree": str(wt_feat)}).json()
    assert wt_ov["is_worktree_view"] is True
    assert wt_ov["git_repos"][0]["branch"] == "feat/wt-ui"

    wt_file = client.get(
        f"/api/projects/webshop/resources/{rid}/file",
        params={"path": "wt_only.py", "worktree": str(wt_feat)}).json()
    assert wt_file["content"] == "WT = True\n"
    assert wt_file["git_status"]["untracked"] is True

    # 拒绝切换到未关联的本地目录(白名单拦截)
    bad = client.get(
        f"/api/projects/webshop/resources/{rid}/overview",
        params={"worktree": str(unrelated)})
    assert bad.status_code == 403


def test_frontend_git_graph_layout_and_code_highlighter():
    """在 Node.js 中验证前端 Git Graph 泳道布局、引用合并与语法高亮/Diff 渲染。"""
    repo_root = Path(__file__).resolve().parent.parent
    gg_path = repo_root / "missioncrew" / "web" / "js" / "git-graph.js"
    hl_path = repo_root / "missioncrew" / "web" / "js" / "code-highlight.js"

    script = f"""
const assert = require("assert");
const gg = require({json.dumps(str(gg_path))});
const hl = require({json.dumps(str(hl_path))});

// 1. 分叉 + 合并 + 根提交 + 顶部未提交虚拟行布局
const commits = [
  {{ hash: "__UNCOMMITTED__", parents: ["c4"], isUncommitted: true }},
  {{ hash: "c4", parents: ["c3", "c2"] }},
  {{ hash: "c3", parents: ["c1"] }},
  {{ hash: "c2", parents: ["c1"] }},
  {{ hash: "c1", parents: [] }},
];
const layout = gg.computeGitGraphLayout(commits);
assert.strictEqual(layout.rows.length, 5);
assert.strictEqual(layout.maxCols, 2);
assert.strictEqual(layout.rows[0].isUncommitted, true);
assert.strictEqual(layout.rows[0].outgoing[0].dashed, true);
assert.strictEqual(layout.rows[1].isMerge, true);
assert.strictEqual(layout.rows[1].outgoing.length, 2);
// c2 (col 1) 合并回 c1 (col 0)
assert.strictEqual(layout.rows[3].col, 1);
assert.strictEqual(layout.rows[3].outgoing[0].toCol, 0);
// c1 (根提交) 无向下连线
assert.strictEqual(layout.rows[4].col, 0);
assert.strictEqual(layout.rows[4].outgoing.length, 0);

// 2. 过滤模式(不连不存在的父提交,列宽不爆炸)
const filtered = gg.computeGitGraphLayout([
  {{ hash: "x1", parents: ["missing1"] }},
  {{ hash: "x2", parents: ["missing2"] }},
  {{ hash: "x3", parents: ["missing3"] }},
], {{ isFiltered: true }});
assert.strictEqual(filtered.maxCols, 1);

// 3. SVG 渲染与 refs 合并
const svg = gg.renderGitGraphRowSvg(layout.rows[1], layout.svgWidth, true);
assert.ok(svg.startsWith("<svg ") && svg.includes("<circle") && svg.includes("<path"));

const grouped = gg.groupGitGraphRefs([
  {{ kind: "remote", name: "origin/main", remote: "origin", short: "main" }},
  {{ kind: "remote", name: "origin/other", remote: "origin", short: "other" }},
  {{ kind: "head", name: "main", label: "main", is_head: true }},
  {{ kind: "tag", name: "v1.0.0", label: "v1.0.0" }},
]);
assert.strictEqual(grouped[0].name, "main");
assert.deepStrictEqual(grouped[0].remotes, ["origin"]);
assert.strictEqual(grouped[1].name, "origin/other");
assert.strictEqual(grouped[2].name, "v1.0.0");

// 4. 语法高亮与 XSS 转义
const pyLine = hl.highlightCodeLine('def f(): return "<script>x</script>" # cmt', "python", {{}});
assert.ok(pyLine.includes('class="tok-keyword">def<'));
assert.ok(pyLine.includes("&lt;script&gt;"));
assert.ok(!pyLine.includes("<script>"));
const jsonLine = hl.highlightCodeLine('{{"a": 1}} <img onerror=1>', "json", {{}});
assert.ok(!jsonLine.includes("<img"));
assert.ok(jsonLine.includes("&lt;img"));

// 5. 行内与并排 Diff 渲染
const sampleDiff = {{
  is_binary: false,
  hunks: [{{
    header: "@@ -1,2 +1,2 @@",
    lines: [
      {{ kind: "context", old_no: 1, new_no: 1, text: "same" }},
      {{ kind: "del", old_no: 2, new_no: null, text: "old <tag>" }},
      {{ kind: "add", old_no: null, new_no: 2, text: "new <tag>" }},
    ],
  }}],
}};
const inlineHtml = hl.renderGitInlineDiffHtml(sampleDiff);
const splitHtml = hl.renderGitSplitDiffHtml(sampleDiff);
assert.ok(inlineHtml.includes("-old &lt;tag&gt;") && inlineHtml.includes("+new &lt;tag&gt;"));
assert.ok(splitHtml.includes("gd-split") && splitHtml.includes("old &lt;tag&gt;") && splitHtml.includes("new &lt;tag&gt;"));
console.log("JS_UNIT_OK");
"""
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    assert "JS_UNIT_OK" in proc.stdout


def test_repo_browser_enclosing_repo_renames_subrepo_worktrees_and_ref_guard(seeded, tmp_path):
    """覆盖上级包含仓、重命名 diff、子目录仓的 worktree 及 Git 参数注入防护。"""
    client = _client(seeded)

    # 1. 上级包含仓:将 monorepo/packages/web 作为代码仓绑定
    mono = _init_git_repo(tmp_path / "monorepo", branch="main")
    _commit_file(mono, "packages/web/index.js", "console.log(1);\n", "init web")
    _commit_file(mono, "packages/other/other.txt", "other\n", "init other")
    (mono / "packages" / "web" / "index.js").write_text("console.log(2);\n", encoding="utf-8")
    (mono / "packages" / "other" / "other.txt").write_text("changed outside\n", encoding="utf-8")

    web_dir = mono / "packages" / "web"
    res = client.post("/api/projects/webshop/resources", json={"target": str(web_dir)}).json()
    rid = res["id"]

    ov = client.get(f"/api/projects/webshop/resources/{rid}/overview").json()
    assert len(ov["git_repos"]) == 1
    assert ov["git_repos"][0]["enclosing"] is True
    assert ov["git_repos"][0]["enclosing_prefix"] == "packages/web"

    st = client.get(f"/api/projects/webshop/resources/{rid}/git/status").json()
    assert [i["path"] for i in st["unstaged"]] == ["index.js"]

    diff = client.get(
        f"/api/projects/webshop/resources/{rid}/git/diff?path=index.js").json()
    assert diff["additions"] == 1 and diff["deletions"] == 1

    # 2. 暂存与提交重命名 + 参数注入拒绝
    _git(mono, "add", "packages/web/index.js")
    _git(mono, "commit", "-q", "-m", "update web")
    _git(mono, "mv", "packages/web/index.js", "packages/web/main.js")
    st_ren = client.get(f"/api/projects/webshop/resources/{rid}/git/status").json()
    assert st_ren["staged"][0]["status"] == "R"
    assert st_ren["staged"][0]["path"] == "main.js"
    assert st_ren["staged"][0]["orig_path"] == "packages/web/index.js"

    _git(mono, "commit", "-q", "-m", "rename index to main")
    ren_sha = _git(mono, "rev-parse", "HEAD")
    ren_detail = client.get(
        f"/api/projects/webshop/resources/{rid}/git/commit?sha={ren_sha}").json()
    assert ren_detail["files"][0]["status"] == "R"
    assert ren_detail["files"][0]["orig_path"] == "packages/web/index.js"
    assert ren_detail["files"][0]["path"] == "packages/web/main.js"

    # 参数注入拦截
    assert client.get(
        f"/api/projects/webshop/resources/{rid}/git/log?branch=--all").status_code == 400
    assert client.get(
        f"/api/projects/webshop/resources/{rid}/git/commit?sha=--help").status_code == 400
    assert client.get(
        f"/api/projects/webshop/resources/{rid}/git/diff?commit=--no-index&path=x").status_code == 400

    # SPA 路由兜底返回 200 HTML
    spa = client.get(f"/webshop/repos/{rid}?mode=graph")
    assert spa.status_code == 200
    assert 'id="repo-view"' in spa.text

    # 3. 子目录 git 仓自己的 worktree 识别与安全切换
    ws = tmp_path / "ws-sub-wt"
    sub = _init_git_repo(ws / "svc", branch="main")
    _commit_file(sub, "svc.py", "V = 1\n", "init svc")
    sub_wt = tmp_path / "svc-hotfix"
    _git(sub, "worktree", "add", "-q", "-b", "hotfix/1", str(sub_wt))
    (sub_wt / "fix.txt").write_text("fixed\n", encoding="utf-8")

    ws_res = client.post("/api/projects/webshop/resources", json={"target": str(ws)}).json()
    ws_id = ws_res["id"]
    ws_ov = client.get(f"/api/projects/webshop/resources/{ws_id}/overview").json()
    wt_paths = {Path(w["path"]).resolve() for w in ws_ov["worktrees"]}
    assert sub.resolve() in wt_paths and sub_wt.resolve() in wt_paths

    wt_file = client.get(
        f"/api/projects/webshop/resources/{ws_id}/file",
        params={"path": "fix.txt", "worktree": str(sub_wt)}).json()
    assert wt_file["content"] == "fixed\n"


def test_repo_resource_url_inspect_and_agent_context(seeded, tmp_path):
    """本地代码仓文件/目录 URL、/inspect 端点与 Agent 提示词/手册引导。"""
    from missioncrew.collab.manual import render_manual
    from missioncrew.collab.project_context import render_project_context
    from missioncrew.collab.documents import library_for
    from missioncrew.collab.resource_urls import repo_resource_url

    assert repo_resource_url("webshop", "app") == "/resources/webshop/repos/app"
    assert repo_resource_url("webshop", "app", "src/中文 文件.py", line=12, end_line=20) == (
        "/resources/webshop/repos/app/src/%E4%B8%AD%E6%96%87%20%E6%96%87%E4%BB%B6.py#L12-L20"
    )
    assert repo_resource_url("webshop", "app", "src/a.py", worktree="/tmp/wt-1") == (
        "/resources/webshop/repos/app/src/a.py?wt=%2Ftmp%2Fwt-1"
    )

    client = _client(seeded)
    repo = _init_git_repo(tmp_path / "demo-app", branch="main")
    _commit_file(repo, "src/main.py", "line1\nline2\nline3\n", "init")
    added = client.post("/api/projects/webshop/resources", json={"target": str(repo)}).json()
    rid = added["id"]
    assert added["resource_url"] == f"/resources/webshop/repos/{rid}"

    # /inspect 一次探测并返回目录或文件预览数据
    ins_dir = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect?path=src").json()
    assert ins_dir["kind"] == "dir"
    assert any(e["name"] == "main.py" for e in ins_dir["tree"]["entries"])

    ins_file = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect?path=src/main.py").json()
    assert ins_file["kind"] == "file"
    assert ins_file["file"]["content"] == "line1\nline2\nline3\n"

    # 直接访问 /resources/<project>/repos/... 返回 SPA 入口
    assert client.get(f"/resources/webshop/repos/{rid}/src/main.py").status_code == 200

    # Agent 公共上下文与手册都引导使用 /resources/<project>/repos/<repo id>/<relative path>
    project = seeded.get_project("webshop")
    ctx_text = render_project_context(project, library_for("webshop"), store=seeded)
    assert f"/resources/webshop/repos/{rid}/<relative path>" in ctx_text
    assert "#L<start>-L<end>" in ctx_text
    manual_text = render_manual(project)
    assert "/repos/<repo id>[/<relative path>]" in manual_text


def test_repo_message_links_open_right_drawer_and_all_link_icons_styled():
    """验证消息里的本地代码仓链接弹出右侧预览栏、修饰键打开完整页、裸链接识别与全类链接图标。"""
    repo_root = Path(__file__).resolve().parent.parent
    web_js = repo_root / "missioncrew" / "web" / "js"
    css = (repo_root / "missioncrew" / "web" / "css" / "app.css").read_text(encoding="utf-8")

    # 各类链接图标 CSS 选择器完整覆盖
    for needle in (
        'a[data-resource-link*="/tasks/"]::before',
        'a[data-resource-link*="/channels/"]::before',
        'a[data-resource-link*="/documents/"]::before',
        'a[data-resource-link*="/repos/"]::before',
        'a[data-resource-link*="/repos/"][data-repo-kind="dir"]::before',
        'a[data-resource-link*="/dashboards"]::before',
        'a[data-resource-link*="/guidelines"]::before',
        'a[data-resource-link*="/skills"]::before',
        'a[data-resource-link*="/automations"]::before',
        'a[data-resource-link*="/recycle-bin"]::before',
        'a[data-resource-link*="/settings"]::before',
        'a[href^="https://github.com" i]::before',
        'a[href^="https://" i]::before',
        'a[href^="mailto:" i]::before',
        ".repo-drawer",
        ".text-line.line-hl",
    ):
        assert needle in css, f"missing CSS rule: {needle}"

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const calls = [];
const context = {
  location: { origin: "http://localhost", pathname: "/resources/webshop/channels/general", search: "", hash: "" },
  window: { addEventListener() {} },
  localStorage: { getItem: () => null },
  history: { pushState: (_, __, url) => calls.push(["push", url]), replaceState() {} },
  toast: message => calls.push(["toast", message]),
  esc: value => String(value ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])),
  overview: { projects: [{ id: "webshop" }] },
  currentProject: "webshop",
  currentTab: "chat",
};
vm.createContext(context);
for (const name of ["markdown.js", "router.js", "code-highlight.js"])
  vm.runInContext(fs.readFileSync(process.argv[1] + "/" + name, "utf8"), context);
context.applyRoute = async () => calls.push(["route"]);
context.openRepoPreviewDrawer = res => calls.push(["drawer", res.projectId, res.segments, res.lines, res.query?.wt || ""]);

// 1. Markdown 与裸链接解析(文件 vs 目录、行号、worktree、GitHub、外部网页)
const md = context.miniMarkdown(
  "文件 [main.py](/resources/webshop/repos/app/src/main.py?wt=%2Ftmp%2Fwt#L10-L20)，" +
  "目录 [src](/resources/webshop/repos/app/src)，" +
  "无扩展名文件 [Makefile](/resources/webshop/repos/app/Makefile)，" +
  "裸外链 https://github.com/org/repo/issues/5，" +
  "裸仓链接 /resources/webshop/repos/app/README.md。"
);
assert.ok(md.includes('data-repo-kind="file"'));
assert.ok(md.includes('data-repo-kind="dir"'));
assert.ok(md.includes('href="https://github.com/org/repo/issues/5"'));
assert.ok(md.includes('data-resource-link="/resources/webshop/repos/app/README.md"'));

// 纯文本消息(人类发送)同样自动识别链接
const plain = context.linkifyPlainText("请看 /resources/webshop/repos/app/src/a.py#L3 和 https://example.com/doc。");
assert.ok(plain.includes('data-resource-link="/resources/webshop/repos/app/src/a.py#L3"'));
assert.ok(plain.includes('href="https://example.com/doc"') && plain.endsWith("。"));

// 2. 在聊天页点击代码仓链接 -> 弹出右侧预览侧栏(不跳转页面)
calls.length = 0;
let prevented = false;
const ret = context.openMissionCrewResourceLink(
  { ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, preventDefault: () => { prevented = true; } },
  "/resources/webshop/repos/app/src/main.py?wt=%2Ftmp%2Fwt#L10-L20"
);
assert.strictEqual(ret, false);
assert.strictEqual(prevented, true);
assert.deepStrictEqual(JSON.parse(JSON.stringify(calls)), [["drawer", "webshop", ["app", "src", "main.py"], { start: 10, end: 20 }, "/tmp/wt"]]);

// 3. 按住 Ctrl/Cmd 点击交还浏览器新标签打开完整页
calls.length = 0;
const modRet = context.openMissionCrewResourceLink(
  { ctrlKey: true, metaKey: false, shiftKey: false, altKey: false, preventDefault() {} },
  "/resources/webshop/repos/app/src/main.py"
);
assert.strictEqual(modRet, true);
assert.deepStrictEqual(calls, []);

// 4. 已在正式代码仓页内点击 -> 走路由切换而非弹窗
calls.length = 0;
context.currentTab = "repos";
context.openMissionCrewResourceLink(
  { ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, preventDefault() {} },
  "/resources/webshop/repos/app/src/main.py#L5"
);
assert.deepStrictEqual(JSON.parse(JSON.stringify(calls)), [["push", "/resources/webshop/repos/app/src/main.py#L5"], ["route"]]);

// 5. parsePath 正确解析带路径、worktree 与行号的正式页面地址
context.location.pathname = "/resources/webshop/repos/app/src/main.py";
context.location.search = "?wt=%2Ftmp%2Fwt";
context.location.hash = "#L12-L18";
const parsed = context.parsePath();
assert.strictEqual(parsed.tab, "repos");
assert.strictEqual(parsed.repo, "app");
assert.strictEqual(parsed.repoPath, "src/main.py");
assert.strictEqual(parsed.repoWorktree, "/tmp/wt");
assert.deepStrictEqual(JSON.parse(JSON.stringify(parsed.repoLines)), { start: 12, end: 18 });

// 6. 代码行高亮标记
const hlHtml = context.highlightedCodeLinesHtml("a\nb\nc\nd", "python", { highlightLines: { start: 2, end: 3 } });
assert.ok(hlHtml.includes('class="text-line line-hl" data-line="2"'));
assert.ok(hlHtml.includes('class="text-line line-hl" data-line="3"'));
assert.ok(hlHtml.includes('class="text-line" data-line="1"'));
console.log("DRAWER_AND_ICONS_OK");
"""
    proc = subprocess.run(["node", "-e", script, str(web_js)], capture_output=True, text=True, check=True)
    assert "DRAWER_AND_ICONS_OK" in proc.stdout


def test_repo_inspect_non_checked_out_branch_and_helpful_404(seeded, tmp_path):
    """未检出分支上的文件/目录支持 ?rev=<分支/提交> 只读预览，工作区缺失时给出当前分支提示。"""
    from missioncrew.collab.documents import library_for
    from missioncrew.collab.manual import render_manual
    from missioncrew.collab.project_context import render_project_context
    from missioncrew.collab.resource_urls import repo_resource_url

    assert repo_resource_url(
        "DigitalMate", "DigitalMate", "digitalmate/entry/TestCloudInspection.ets",
        rev="origin/release_v0.1.14", line=5, end_line=12,
    ) == (
        "/resources/DigitalMate/repos/DigitalMate/digitalmate/entry/TestCloudInspection.ets"
        "?rev=origin%2Frelease_v0.1.14#L5-L12"
    )

    client = _client(seeded)
    repo = _init_git_repo(tmp_path / "dm-repo", branch="main")
    _commit_file(repo, "client/harmonyos/Index.ets", "export const v = 2;\n", "main layout")

    # 另一分支保留旧目录结构 digitalmate/...
    _git(repo, "checkout", "-q", "-b", "release_v0.1.14")
    _commit_file(
        repo,
        "digitalmate/entry/src/main/ets/testability/TestCloudInspection.ets",
        "export function runInspection() { return true; }\n",
        "legacy branch file",
    )
    _git(repo, "checkout", "-q", "main")
    assert not (repo / "digitalmate").exists()

    added = client.post("/api/projects/webshop/resources", json={"target": str(repo)}).json()
    rid = added["id"]
    rel = "digitalmate/entry/src/main/ets/testability/TestCloudInspection.ets"

    # 不带 revision 访问当前 main 分支 -> 404 并明确提示当前分支与 ?rev=
    miss_inspect = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect", params={"path": rel})
    assert miss_inspect.status_code == 404
    assert "main" in miss_inspect.json()["detail"]
    assert "?rev=" in miss_inspect.json()["detail"]

    miss_file = client.get(
        f"/api/projects/webshop/resources/{rid}/file", params={"path": rel})
    assert miss_file.status_code == 404
    assert "main" in miss_file.json()["detail"]
    assert "?rev=" in miss_file.json()["detail"]

    # 带 revision 预览未检出分支上的文件与目录
    ins_file = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect",
        params={"path": rel, "revision": "release_v0.1.14"},
    )
    assert ins_file.status_code == 200
    payload = ins_file.json()
    assert payload["kind"] == "file"
    assert payload["revision"] == "release_v0.1.14"
    assert "runInspection" in payload["file"]["content"]

    ins_dir = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect",
        params={"path": "digitalmate/entry/src/main/ets/testability", "revision": "release_v0.1.14"},
    )
    assert ins_dir.status_code == 200
    dir_payload = ins_dir.json()
    assert dir_payload["kind"] == "dir"
    assert dir_payload["revision"] == "release_v0.1.14"
    assert any(
        e["name"] == "TestCloudInspection.ets" and e["path"] == rel
        for e in dir_payload["tree"]["entries"]
    )

    raw_resp = client.get(
        f"/api/projects/webshop/resources/{rid}/raw/{rel}",
        params={"revision": "release_v0.1.14"},
    )
    assert raw_resp.status_code == 200
    assert b"runInspection" in raw_resp.content

    # 无效 revision 报 404 且完整保留分支名，不截断
    bad_rev = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect",
        params={"path": rel, "revision": "origin/nonexistent_branch_v9"},
    )
    assert bad_rev.status_code == 404
    assert "origin/nonexistent_branch_v9" in bad_rev.json()["detail"]

    # Agent 提示词与手册均引导在引用其他分支文件时附加 ?rev=
    project = seeded.get_project("webshop")
    ctx_text = render_project_context(project, library_for("webshop"), store=seeded)
    assert "?rev=<branch-or-commit>" in ctx_text
    manual_text = render_manual(project)
    assert "rev=<branch or commit>" in manual_text


def test_repo_rev_query_and_copyable_error_toast_js():
    """验证前端 ?rev= 参数解析/透传，以及报错 toast 的直接复制、悬停暂停与选中不误关交互。"""
    repo_root = Path(__file__).resolve().parent.parent
    web_js = repo_root / "missioncrew" / "web" / "js"
    css = (repo_root / "missioncrew" / "web" / "css" / "app.css").read_text(encoding="utf-8")

    for needle in (
        ".toast.error",
        ".toast-head",
        ".toast-btn",
        ".toast-body",
        ".repo-drawer-error-box",
        ".repo-drawer-error-text",
        ".repo-drawer-rev-try",
    ):
        assert needle in css, f"missing CSS rule: {needle}"

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

class FakeEl {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.type = "";
    this.title = "";
    this.textContent = "";
    this.children = [];
    this.parentNode = null;
    this.listeners = {};
    this.attrs = {};
    this.onclick = null;
    this.classList = {
      add: (...names) => {
        const set = new Set(this.className.split(/\s+/).filter(Boolean));
        for (const n of names) set.add(n);
        this.className = [...set].join(" ");
      },
      contains: name => this.className.split(/\s+/).includes(name),
    };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
  append(...items) { for (const item of items) this.appendChild(item); }
  remove() {
    if (!this.parentNode) return;
    this.parentNode.children = this.parentNode.children.filter(c => c !== this);
    this.parentNode = null;
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, ev = {}) {
    ev.stopPropagation ||= () => { ev._stopped = true; };
    if (type === "click" && typeof this.onclick === "function") this.onclick(ev);
    for (const fn of (this.listeners[type] || [])) fn(ev);
  }
  findByClass(cls) {
    if (this.className.split(/\s+/).includes(cls)) return this;
    for (const c of this.children) {
      const hit = c.findByClass(cls);
      if (hit) return hit;
    }
    return null;
  }
}

const toastsRoot = new FakeEl("div");
const copied = [];
const drawerCalls = [];
let selectedText = "";
const timers = new Map();
let nextTimerId = 1;

const context = {
  location: { origin: "http://localhost", pathname: "/resources/DigitalMate/channels/general", search: "", hash: "" },
  window: {
    addEventListener() {},
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    getSelection: () => ({ toString: () => selectedText }),
  },
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  document: {
    documentElement: { dataset: {} },
    addEventListener() {},
    createElement: tag => new FakeEl(tag),
    getElementById: id => (id === "toasts" ? toastsRoot : new FakeEl("div")),
  },
  setTimeout: (fn, ms) => { const id = nextTimerId++; timers.set(id, { fn, ms }); return id; },
  clearTimeout: id => { timers.delete(id); },
  localStorage: { getItem: () => null },
  history: { pushState() {}, replaceState() {} },
  navigator: { clipboard: { writeText: async text => { copied.push(text); } } },
};
vm.createContext(context);
for (const name of ["ui.js", "markdown.js", "router.js"])
  vm.runInContext(fs.readFileSync(process.argv[1] + "/" + name, "utf8"), context);
vm.runInContext('overview.projects = [{ id: "DigitalMate" }]; currentProject = "DigitalMate"; currentTab = "chat";', context);
context.openRepoPreviewDrawer = res => drawerCalls.push([res.projectId, res.segments, res.query?.rev || "", res.lines]);

// 1. ?rev=... 经 markdown.js 解析并透传到抽屉与 parsePath
const url = "/resources/DigitalMate/repos/DigitalMate/digitalmate/entry/TestCloudInspection.ets?rev=origin%2Frelease_v0.1.14#L8-L15";
const ref = context.missionCrewResourceReference(url);
assert.strictEqual(ref.query.rev, "origin/release_v0.1.14");
assert.strictEqual(ref.url, url);
context.openMissionCrewResourceLink(
  { ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, preventDefault() {} },
  url
);
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(drawerCalls)),
  [["DigitalMate", ["DigitalMate", "digitalmate", "entry", "TestCloudInspection.ets"], "origin/release_v0.1.14", { start: 8, end: 15 }]]
);

context.location.pathname = "/resources/DigitalMate/repos/DigitalMate/digitalmate/entry/TestCloudInspection.ets";
context.location.search = "?rev=origin%2Frelease_v0.1.14";
context.location.hash = "#L8-L15";
const parsed = context.parsePath();
assert.strictEqual(parsed.tab, "repos");
assert.strictEqual(parsed.repoRev, "origin/release_v0.1.14");
assert.strictEqual(parsed.repoPath, "digitalmate/entry/TestCloudInspection.ets");

// 2. 报错 toast 支持直接复制、选中文本不误关、悬停暂停、点击关闭按钮关闭
(async () => {
  const errMsg = "当前工作区（分支 main）中找不到路径: digitalmate/TestCloudInspection.ets";
  context.toast(errMsg, "error");
  assert.strictEqual(toastsRoot.children.length, 1);
  const el = toastsRoot.children[0];
  assert.ok(el.className.includes("error"));
  assert.strictEqual(el.findByClass("toast-body").textContent, errMsg);

  // 鼠标悬停暂停自动消失计时器
  assert.ok(timers.size >= 1);
  el.dispatch("mouseenter");
  assert.strictEqual(timers.size, 0);
  el.dispatch("mouseleave");
  assert.ok(timers.size >= 1);

  // 点击复制按钮 -> 写入剪贴板、按钮反馈“已复制”、不关闭 toast
  const copyBtn = el.findByClass("toast-btn");
  assert.ok(copyBtn);
  copyBtn.dispatch("click");
  await new Promise(r => setImmediate(r));
  assert.deepStrictEqual(copied, [errMsg]);
  assert.strictEqual(copyBtn.textContent, "已复制");
  assert.strictEqual(el.classList.contains("out"), false);

  // 普通点击报错文本不误关(方便拖拽选中)
  el.dispatch("click");
  assert.strictEqual(el.classList.contains("out"), false);

  // 点击 ✕ 按钮触发关闭动画并在 190ms 后移除
  const closeBtn = el.findByClass("toast-close");
  closeBtn.dispatch("click");
  assert.strictEqual(el.classList.contains("out"), true);
  for (const [id, t] of [...timers.entries()]) {
    if (t.ms === 190) { timers.delete(id); t.fn(); }
  }
  assert.strictEqual(toastsRoot.children.length, 0);

  // 带 onClick 的错误通知: 选中文字时不触发跳转, 正常点击触发跳转
  let jumped = 0;
  context.toast("任务失败详情", "error", 8000, () => { jumped++; });
  const el2 = toastsRoot.children[0];
  selectedText = "任务失败";
  el2.dispatch("click");
  assert.strictEqual(jumped, 0);
  assert.strictEqual(el2.classList.contains("out"), false);
  selectedText = "";
  el2.dispatch("click");
  assert.strictEqual(jumped, 1);
  assert.strictEqual(el2.classList.contains("out"), true);

  console.log("REV_AND_TOAST_OK");
})().catch(e => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run(["node", "-e", script, str(web_js)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "REV_AND_TOAST_OK" in proc.stdout


def test_repo_browser_git_fetch_updates_remote_refs_and_enables_rev_preview(seeded, tmp_path):
    client = _client(seeded)
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)

    # 另一个克隆推送初始主干
    pusher = tmp_path / "pusher"
    _init_git_repo(pusher, branch="main")
    _git(pusher, "remote", "add", "origin", str(bare))
    _commit_file(pusher, "README.md", "# Init\n", "initial")
    _git(pusher, "push", "-q", "-u", "origin", "main")

    # 本地绑定代码仓从 bare 克隆
    local = tmp_path / "local-repo"
    subprocess.run(["git", "clone", "-q", str(bare), str(local)], check=True)
    _git(local, "config", "user.name", "Alice Tester")
    _git(local, "config", "user.email", "alice@example.com")
    # 制造工作区未提交修改,验证 git fetch 绝不改动工作区
    (local / "dirty.txt").write_text("keep me\n", encoding="utf-8")

    res = client.post("/api/projects/webshop/resources", json={"target": str(local)}).json()
    rid = res["id"]

    # 1. 无远程更新时 fetch 返回 up_to_date=True
    r0 = client.post(f"/api/projects/webshop/resources/{rid}/git/fetch", json={})
    assert r0.status_code == 200
    d0 = r0.json()
    assert d0["ok"] is True
    assert d0["up_to_date"] is True
    assert d0["updated_count"] == 0
    assert d0["remotes"] == ["origin"]

    # 2. 远端推入新提交与新分支 feat/remote-only
    _commit_file(pusher, "README.md", "# Updated on main\n", "main update")
    _git(pusher, "push", "-q", "origin", "main")
    _git(pusher, "checkout", "-q", "-b", "feat/remote-only")
    _commit_file(pusher, "docs/spec.md", "remote branch content\n", "add spec")
    _git(pusher, "push", "-q", "origin", "feat/remote-only")

    # fetch 前无法按 origin/feat/remote-only 预览该文件
    before = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect",
        params={"path": "docs/spec.md", "revision": "origin/feat/remote-only"},
    )
    assert before.status_code == 404

    # 执行 git fetch -> 拉到新分支与主干更新
    r1 = client.post(f"/api/projects/webshop/resources/{rid}/git/fetch", json={})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["ok"] is True
    assert d1["up_to_date"] is False
    assert d1["updated_count"] >= 2
    local_refs = {item["local_ref"] for item in d1["updated_refs"]}
    assert "origin/main" in local_refs
    assert "origin/feat/remote-only" in local_refs

    # fetch 后立刻可以按 origin/feat/remote-only 预览文件,且工作区原样保留
    after = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect",
        params={"path": "docs/spec.md", "revision": "origin/feat/remote-only"},
    )
    assert after.status_code == 200
    assert after.json()["file"]["content"] == "remote branch content\n"
    assert (local / "dirty.txt").read_text(encoding="utf-8") == "keep me\n"

    # overview 立即反映 behind=1
    ov = client.get(f"/api/projects/webshop/resources/{rid}/overview").json()
    assert ov["git_repos"][0]["behind"] == 1

    # 3. 远端删除分支后,默认 prune=True 会清理过期追踪分支
    _git(pusher, "push", "-q", "origin", "--delete", "feat/remote-only")
    r2 = client.post(f"/api/projects/webshop/resources/{rid}/git/fetch", json={})
    assert r2.status_code == 200
    d2 = r2.json()
    assert any(
        item["kind"] == "deleted" and item["local_ref"] == "origin/feat/remote-only"
        for item in d2["updated_refs"]
    )


def test_repo_browser_git_fetch_subrepo_by_path_and_errors(seeded, tmp_path):
    client = _client(seeded)
    workspace = tmp_path / "multi-root"
    workspace.mkdir()

    # 裸仓 + 嵌套子目录 git 仓
    bare = tmp_path / "sub-remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    pusher = tmp_path / "sub-pusher"
    _init_git_repo(pusher, branch="main")
    _git(pusher, "remote", "add", "origin", str(bare))
    _commit_file(pusher, "mod.py", "v = 1\n", "init sub")
    _git(pusher, "push", "-q", "-u", "origin", "main")

    sub = workspace / "services" / "api"
    sub.parent.mkdir(parents=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(sub)], check=True)

    # 另一个没有配置远程的本地仓
    no_remote = _init_git_repo(tmp_path / "no-remote", branch="main")
    _commit_file(no_remote, "a.txt", "hi\n", "init")

    res_multi = client.post("/api/projects/webshop/resources", json={"target": str(workspace)}).json()
    res_norem = client.post("/api/projects/webshop/resources", json={"target": str(no_remote)}).json()
    res_only_rem = client.post(
        "/api/projects/webshop/resources",
        json={"target": "https://github.com/acme/demo.git"},
    ).json()

    # 远端推送新分支后,仅传 path="services/api/new_file.py"(磁盘上还不存在)也能归属到子仓并 fetch
    _git(pusher, "checkout", "-q", "-b", "feat/sub")
    _commit_file(pusher, "new_file.py", "hello = True\n", "add new")
    _git(pusher, "push", "-q", "origin", "feat/sub")

    r_sub = client.post(
        f"/api/projects/webshop/resources/{res_multi['id']}/git/fetch",
        json={"path": "services/api/new_file.py"},
    )
    assert r_sub.status_code == 200
    assert r_sub.json()["git_repo"] == "services/api"
    assert any(u["local_ref"] == "origin/feat/sub" for u in r_sub.json()["updated_refs"])

    # 指定不存在的远程 -> 404
    r_bad_rem = client.post(
        f"/api/projects/webshop/resources/{res_multi['id']}/git/fetch",
        json={"git_repo": "services/api", "remote": "upstream"},
    )
    assert r_bad_rem.status_code == 404

    # 非法远程名 -> 400
    r_inv = client.post(
        f"/api/projects/webshop/resources/{res_multi['id']}/git/fetch",
        json={"git_repo": "services/api", "remote": "--upload-pack=evil"},
    )
    assert r_inv.status_code == 400

    # 无远程仓库 -> 400
    r_norem = client.post(
        f"/api/projects/webshop/resources/{res_norem['id']}/git/fetch", json={})
    assert r_norem.status_code == 400

    # 纯远程资源(无本地路径) -> 400
    r_only = client.post(
        f"/api/projects/webshop/resources/{res_only_rem['id']}/git/fetch", json={})
    assert r_only.status_code == 400


def test_repo_browser_git_fetch_uses_project_github_env_and_redacts_secrets(seeded, tmp_path, monkeypatch):
    from missioncrew.api import resources as resources_api
    from missioncrew.core.models import (Credential, CredentialVariable,
                                         GITHUB_ENVIRONMENT, GITHUB_TOKEN_VARIABLE)

    secret = "ghp_superSecretFetchToken1234567890"
    seeded.put_credential(
        Credential(
            project_id="webshop",
            name=GITHUB_ENVIRONMENT,
            variables=[CredentialVariable(
                name=GITHUB_TOKEN_VARIABLE, secret=True, has_value=True)],
        ),
        secrets={GITHUB_TOKEN_VARIABLE: secret},
    )

    repo = _init_git_repo(tmp_path / "cred-repo", branch="main")
    _commit_file(repo, "a.txt", "1\n", "init")
    _git(repo, "remote", "add", "origin", f"https://oauth2:{secret}@example.invalid/org/repo.git")

    captured_env: dict[str, str] = {}
    orig_fetch = resources_api.fetch_repo_git

    def spy_fetch(*args, **kwargs):
        captured_env.update(kwargs.get("extra_env") or {})
        return orig_fetch(*args, **kwargs)

    monkeypatch.setattr(resources_api, "fetch_repo_git", spy_fetch)
    client = _client(seeded)
    rid = client.post("/api/projects/webshop/resources", json={"target": str(repo)}).json()["id"]

    resp = client.post(f"/api/projects/webshop/resources/{rid}/git/fetch", json={})
    # example.invalid 不可达会返回 502,但凭据已注入且错误信息绝不泄漏 token
    assert resp.status_code == 502
    assert "GH_CONFIG_DIR" in captured_env
    assert "GIT_CONFIG_COUNT" in captured_env
    assert secret not in resp.json()["detail"]

    # /git/remotes 与 /overview 中的远程 URL 同样不能泄漏内嵌 token
    rem_resp = client.get(f"/api/projects/webshop/resources/{rid}/git/remotes")
    assert rem_resp.status_code == 200
    assert secret not in rem_resp.text
    assert "***@" in rem_resp.json()["remotes"][0]["url"]

    ov_resp = client.get(f"/api/projects/webshop/resources/{rid}/overview")
    assert ov_resp.status_code == 200
    assert secret not in ov_resp.text


def test_repo_browser_git_remotes_list_and_single_remote_fetch(seeded, tmp_path):
    client = _client(seeded)

    # 准备两个独立裸仓: origin 与 upstream
    bare_origin = tmp_path / "origin.git"
    bare_upstream = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare_origin)], check=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare_upstream)], check=True)

    pusher = tmp_path / "pusher"
    _init_git_repo(pusher, branch="main")
    _git(pusher, "remote", "add", "origin", str(bare_origin))
    _git(pusher, "remote", "add", "upstream", str(bare_upstream))
    _commit_file(pusher, "README.md", "# Base\n", "base")
    _git(pusher, "push", "-q", "-u", "origin", "main")
    _git(pusher, "push", "-q", "upstream", "main")

    # 本地仓从 origin 克隆,再添加 upstream 并设置不同的 push url
    local = tmp_path / "multi-remote-repo"
    subprocess.run(["git", "clone", "-q", str(bare_origin), str(local)], check=True)
    _git(local, "remote", "add", "upstream", str(bare_upstream))
    _git(local, "remote", "set-url", "--push", "upstream", "git@example.com:push-only/upstream.git")
    _git(local, "fetch", "-q", "upstream")

    rid = client.post("/api/projects/webshop/resources", json={"target": str(local)}).json()["id"]

    # 1. GET /git/remotes 列出全部远端、分支数、上游标记及不同的 push_url
    r_list = client.get(f"/api/projects/webshop/resources/{rid}/git/remotes")
    assert r_list.status_code == 200
    data = r_list.json()
    assert data["branch"] == "main"
    assert data["upstream_remote"] == "origin"
    by_name = {item["name"]: item for item in data["remotes"]}
    assert list(by_name.keys()) == ["origin", "upstream"]
    assert by_name["origin"]["is_upstream"] is True
    assert by_name["origin"]["branch_count"] == 1
    assert by_name["origin"]["push_url"] == ""
    assert by_name["upstream"]["is_upstream"] is False
    assert by_name["upstream"]["branch_count"] == 1
    assert by_name["upstream"]["push_url"] == "git@example.com:push-only/upstream.git"

    # 2. 分别向 origin 和 upstream 推送不同的新分支
    _git(pusher, "checkout", "-q", "-b", "feat/origin-only")
    _commit_file(pusher, "orig.txt", "from origin\n", "origin branch")
    _git(pusher, "push", "-q", "origin", "feat/origin-only")

    _git(pusher, "checkout", "-q", "main")
    _git(pusher, "checkout", "-q", "-b", "feat/upstream-only")
    _commit_file(pusher, "up.txt", "from upstream\n", "upstream branch")
    _git(pusher, "push", "-q", "upstream", "feat/upstream-only")

    # 3. 仅 fetch upstream -> 拉到 upstream/feat/upstream-only,不会拉取 origin/feat/origin-only
    r_up = client.post(
        f"/api/projects/webshop/resources/{rid}/git/fetch",
        json={"remote": "upstream"},
    )
    assert r_up.status_code == 200
    d_up = r_up.json()
    assert d_up["remotes"] == ["upstream"]
    assert any(u["local_ref"] == "upstream/feat/upstream-only" for u in d_up["updated_refs"])

    ok_up = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect",
        params={"path": "up.txt", "revision": "upstream/feat/upstream-only"},
    )
    assert ok_up.status_code == 200
    assert ok_up.json()["file"]["content"] == "from upstream\n"

    missing_orig = client.get(
        f"/api/projects/webshop/resources/{rid}/inspect",
        params={"path": "orig.txt", "revision": "origin/feat/origin-only"},
    )
    assert missing_orig.status_code == 404

    # /git/remotes 的 branch_count 实时更新(upstream 变为 2,origin 仍为 1)
    r_list2 = client.get(f"/api/projects/webshop/resources/{rid}/git/remotes").json()
    by_name2 = {item["name"]: item for item in r_list2["remotes"]}
    assert by_name2["upstream"]["branch_count"] == 2
    assert by_name2["origin"]["branch_count"] == 1

    # 4. 无远程的仓库调用 GET /git/remotes 返回空列表(200)
    no_remote = _init_git_repo(tmp_path / "no-rem-list", branch="main")
    _commit_file(no_remote, "a.txt", "x\n", "init")
    rid_no = client.post("/api/projects/webshop/resources", json={"target": str(no_remote)}).json()["id"]
    r_empty = client.get(f"/api/projects/webshop/resources/{rid_no}/git/remotes")
    assert r_empty.status_code == 200
    assert r_empty.json()["remotes"] == []


def test_repo_browser_fetch_ui_actions_and_drawer_retry():
    web_js = Path(__file__).resolve().parent.parent / "missioncrew" / "web" / "js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const apiCalls = [];
const toasts = [];
const docListeners = {};
let drawerInspectCalls = 0;
const elements = {};
function makeEl(id = "") {
  const attrs = {};
  return {
    id, hidden: false, innerHTML: "", value: "", style: {},
    dataset: {}, disabled: false, textContent: "",
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k] ?? null; },
    getBoundingClientRect() { return { top: 40, bottom: 72, left: 900, right: 1020, width: 120, height: 32 }; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } },
  };
}
elements["repo-view"] = makeEl("repo-view");
elements["repo-drawer"] = makeEl("repo-drawer");
elements["repo-drawer-backdrop"] = makeEl("repo-drawer-backdrop");
elements["repo-remotes-pop"] = makeEl("repo-remotes-pop");
elements["repo-remotes-pop"].hidden = true;

const context = {
  console, setTimeout, clearTimeout, URLSearchParams, Map, Set, Number, Math, Date, JSON, Promise,
  encodeURIComponent, decodeURIComponent,
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  document: {
    body: { style: {} },
    getElementById(id) { return elements[id] || null; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    addEventListener(type, fn) { (docListeners[type] ||= []).push(fn); },
  },
  window: { innerWidth: 1280, innerHeight: 800, addEventListener() {}, removeEventListener() {} },
  history: { pushState() {}, replaceState() {} },
  overview: { projects: [{ id: "webshop", repos: [{ id: "app", name: "app", kind: "git", path: "/tmp/app" }] }] },
  currentProject: "webshop",
  currentTab: "repos",
  GIT_ICON_SVG: "<svg/>",
  esc: s => String(s ?? ""),
  repoIcon: () => "📁",
  projObj() { return context.overview.projects[0]; },
  toast(msg, type) { toasts.push([msg, type]); },
  missionCrewResourceUrl: (pid, kind, ...segs) => `/resources/${pid}/${kind}/${segs.join("/")}`,
  syncUrl() {},
  updateDocumentTitle() {},
  applyRoute() {},
  imeComposing: () => false,
  highlightedCodeLinesHtml: text => `<pre>${text}</pre>`,
  markdownPreviewHtml: text => text,
  renderGitInlineDiffHtml: () => "",
  renderGitSideBySideDiffHtml: () => "",
  groupGitGraphRefs: () => [],
  renderGitGraphSvg: () => "",
  async api(method, url, body) {
    apiCalls.push([method, url, body || null]);
    if (url.includes("/git/remotes")) {
      return {
        git_repo: "",
        repo_name: "app",
        branch: "main",
        upstream_remote: "origin",
        remotes: [
          { name: "origin", url: "https://github.com/acme/app.git", push_url: "", branch_count: 3, is_upstream: true },
          { name: "upstream", url: "https://github.com/upstream/app.git", push_url: "", branch_count: 2, is_upstream: false },
        ],
      };
    }
    if (url.endsWith("/git/fetch")) {
      const target = body && body.remote ? body.remote : "";
      if (target === "upstream") {
        return {
          ok: true, up_to_date: false, updated_count: 1,
          remotes: ["upstream"],
          updated_refs: [{ local_ref: "upstream/feat-x", kind: "new" }],
        };
      }
      if (target === "origin") {
        return {
          ok: true, up_to_date: true, updated_count: 0,
          remotes: ["origin"],
          updated_refs: [],
        };
      }
      return {
        ok: true, up_to_date: false, updated_count: 1,
        remotes: ["origin", "upstream"],
        updated_refs: [{ local_ref: "origin/feat-x", kind: "new" }],
      };
    }
    if (url.includes("/inspect?")) {
      drawerInspectCalls += 1;
      if (drawerInspectCalls === 1) {
        const err = new Error("在分支/提交 upstream/feat-x 中找不到路径: src/a.py");
        err.detail = err.message;
        throw err;
      }
      return {
        kind: "file",
        resource: { id: "app", name: "app", kind: "git", path: "/tmp/app" },
        revision: "upstream/feat-x",
        git_repo: "",
        file: { path: "src/a.py", name: "a.py", kind: "text", content: "print(1)\n", size: 9, lines: 1, language: "python", git_repo: "" },
      };
    }
    if (url.includes("/overview")) {
      return {
        path_exists: true, remote_only: false, browse_root: "/tmp/app", main_root: "/tmp/app",
        git_repos: [{
          rel_path: "", name: "app", branch: "main", upstream: "origin/main", ahead: 0, behind: 1,
          remotes: [
            { name: "origin", url: "https://github.com/acme/app.git" },
            { name: "upstream", url: "https://github.com/upstream/app.git" },
          ],
          status_counts: { total: 0 },
        }],
        worktrees: [], readme_path: null,
      };
    }
    if (url.includes("/tree?")) return { entries: [] };
    return {};
  },
};
vm.createContext(context);
// 字节数格式化是 ui.js 的共用函数:取出真实定义一起装载
const ui = fs.readFileSync(process.argv[1] + "/ui.js", "utf8");
vm.runInContext(ui.match(/function formatBytes\(bytes\) \{[\s\S]*?\n\}/)[0], context);
vm.runInContext(fs.readFileSync(process.argv[1] + "/repo-browser.js", "utf8"), context);

(async () => {
  // 1. 抽屉打开一个本地尚无的远程分支文件 -> 顶栏渲染 Remotes 按钮,错误区仍保留 Fetch 后重试
  await context.openRepoPreviewDrawer({
    projectId: "webshop", repoId: "app", path: "src/a.py", revision: "upstream/feat-x",
  });
  assert.ok(elements["repo-drawer"].innerHTML.includes("toggleRepoRemotesPopover('drawer')"));
  assert.ok(elements["repo-drawer"].innerHTML.includes("Remotes"));
  assert.ok(elements["repo-drawer"].innerHTML.includes("Fetch 后重试"));

  // 打开抽屉的 Remotes 小弹窗 -> 加载并展示所有远端 + Fetch 全部按钮
  await context.toggleRepoRemotesPopover("drawer");
  assert.strictEqual(elements["repo-remotes-pop"].hidden, false);
  assert.ok(elements["repo-remotes-pop"].innerHTML.includes("origin"));
  assert.ok(elements["repo-remotes-pop"].innerHTML.includes("upstream"));
  assert.ok(elements["repo-remotes-pop"].innerHTML.includes("Fetch 全部"));
  assert.ok(apiCalls.some(([m, u]) => m === "GET" && u.includes("/resources/app/git/remotes") && u.includes("path=src%2Fa.py")));

  // 点击 upstream 远端单独 fetch -> 带 remote:"upstream" 发起请求并自动重试打开预览成功
  await context.fetchRepoRemote("upstream");
  assert.ok(apiCalls.some(([m, u, b]) => m === "POST" && u.endsWith("/resources/app/git/fetch") && b.path === "src/a.py" && b.remote === "upstream"));
  assert.ok(toasts.some(([msg, t]) => t === "success" && msg.includes("upstream") && msg.includes("upstream/feat-x")));
  assert.strictEqual(drawerInspectCalls, 2);
  assert.ok(elements["repo-drawer"].innerHTML.includes("print(1)"));
  assert.ok(elements["repo-remotes-pop"].innerHTML.includes("已更新 upstream/feat-x"));

  // 按一次 Escape 只关闭 Remotes 弹窗,不关闭抽屉
  for (const fn of (docListeners.keydown || [])) fn({ key: "Escape" });
  assert.strictEqual(elements["repo-remotes-pop"].hidden, true);
  assert.strictEqual(elements["repo-drawer"].hidden, false);

  // 2. 正式代码仓页顶栏渲染 Remotes 按钮并可在弹窗中按单个远端或全部 fetch
  vm.runInContext('repoState.projectId = "webshop"; repoState.repoId = "app";', context);
  await context.loadRepoBrowserData();
  assert.ok(elements["repo-view"].innerHTML.includes("toggleRepoRemotesPopover('page')"));
  assert.ok(elements["repo-view"].innerHTML.includes("Remotes"));
  assert.ok(!elements["repo-view"].innerHTML.includes("onclick=\"fetchRepoGit()\""));

  await context.toggleRepoRemotesPopover("page");
  assert.strictEqual(elements["repo-remotes-pop"].hidden, false);
  assert.ok(elements["repo-remotes-pop"].innerHTML.includes("https://github.com/acme/app.git"));
  assert.ok(elements["repo-remotes-pop"].innerHTML.includes("https://github.com/upstream/app.git"));

  // 点击 origin 单独 fetch
  await context.fetchRepoRemote("origin");
  assert.ok(apiCalls.some(([m, u, b]) => m === "POST" && u.endsWith("/git/fetch") && b.remote === "origin"));
  assert.ok(elements["repo-remotes-pop"].innerHTML.includes("已是最新"));

  // 点击 Fetch 全部 -> 不带 remote
  await context.fetchRepoRemote("");
  assert.ok(apiCalls.some(([m, u, b]) => m === "POST" && u.endsWith("/git/fetch") && !b.remote));

  // 再次点击 Remotes 按钮收起弹窗
  await context.toggleRepoRemotesPopover("page");
  assert.strictEqual(elements["repo-remotes-pop"].hidden, true);

  console.log("FETCH_UI_OK");
})().catch(e => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run(["node", "-e", script, str(web_js)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "FETCH_UI_OK" in proc.stdout




