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


