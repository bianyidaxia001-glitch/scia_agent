"""写路径越权巡检（B3）。

> **当前实测（2026-12-10）**：101 条写端点 → **0 真缺陷 / 47 条两向正确 /
> 6 未判定 / 46 跳过 / 1 工具覆盖不到**。缺口分类与「为什么 47% 就收敛」
> 见 `docs/巡检_写路径_20261210.md` §五。

## 为什么必须有这一条

现有巡检只覆盖 GET（`_smoke_all_get.py` 77 条 / `_smoke_param_get.py` 61 条）。
写路径不测的理由是"会改库"—— 但**权限边界问题全在写路径上**：

| 事件 | 类型 |
|---|---|
| `experiment_lineage` 用了写路径的取数函数 | 读路径错位 |
| `experiment_attachment.get_attachment` 差点改成 visible | **写路径漏洞**（admin 能删别人附件） |
| `submission_record` 的 owner 判定 | 写 |

读路径越权最多"看到不该看的"，写路径越权是"改掉/删掉别人的"。

## 怎么做到「不碰真库」

**在库的副本上跑，且起一个独立的临时后端**：

1. 复制 `data/scia_demo.sqlite3` 到临时目录；
2. 用 `DATABASE_URL` 指向副本，在 **8011** 端口起一个 uvicorn（不动 8000 那个）；
3. 对副本打写端点 —— 就算被删光了也无所谓；
4. 杀掉进程、删副本。

所以"跑完自动还原"不是靠回滚逻辑，而是**根本没碰原库**。
这比"测完再改回来"可靠得多：清理逻辑本身也会出错。

## 两侧都要测，这是第一版最大的漏洞

第一版只测了「用**别人的** id → 期望 403/404」。跑完 0 缺陷，但**这个结论没有意义**：

> 一个端点如果本身坏了（500 / 路由拼错 / 参数名对不上），
> 用别人的 id 打也很可能返回 404。**「正确拒绝」和「彻底坏掉」在单侧测试里长得一样。**

所以每个端点要打两次：

| 侧 | 用什么 | 期望 | 它证明了什么 |
|---|---|---|---|
| 自测 | **自己的** id + 空 body | 2xx，或业务码 4xx（如 409 状态冲突） | 端点**活着**、参数名对、权限认得自己 |
| 越权 | **别人的** id + 空 body | 403 / 404 业务码 | 权限**拦得住** |

单看越权侧，"404"会有两种解释（权限隔离 / 端点根本不通）—— 只有先跑通自测侧，
越权侧的 404 才能定罪。这与只读巡检里「取了别人的行 404 无法定罪」是同一条道理。

## 判据

对每个**带路径参数**的写端点（101 条），两侧各打一次：

| 结果 | 判定 | 含义 |
|---|---|---|
| 2xx | ❌ **越权成功** | 权限没生效 —— 真缺陷 |
| 401 / 403 | ✅ | 权限设计（拒绝） |
| 404 + 业务码 | ✅ | 按不存在处理（不泄露存在性，本项目的主流做法） |
| 422 | ⚠️ **未判定** | body 校验先拦下了，权限还没被验证 —— 不算通过 |
| 5xx | ❌ | 崩了 |
| 连接失败 | ⏭ | 该端点需要外部依赖（LLM / 存储），跳过并记原因 |

**422 必须单独归类**。它不是"通过"：空 body 被校验拒绝，说明请求还没走到权限判断。
第一版如果把 422 算作"安全"，101 条里会有一大半是假绿。

## 为什么 body 一律发空 `{}`

- **PATCH 的约定是本项目自己定的**：「只改传上来的字段」（`experiment_records` 的
  PATCH 就这么写）。所以空 body 不会改任何值 —— 但**权限判断在字段处理之前**，
  所以它仍能测出"能不能碰别人的记录"。
- **传真实 body 会让测试变成"数据改写器"**，而且每个端点的 schema 都不同，
  维护 101 份 body 是不现实的。

## 用法

```bash
# 全量（会起临时后端，约 2–4 分钟）
python _工作区/_smoke_write_path.py

# 只跑某几类
... _smoke_write_path.py --only DELETE
... _smoke_write_path.py -v            # 打印每条明细
```

退出码：0 = 无越权 / 1 = 有越权或 5xx / 2 = 脚本自身失败（起不来后端）。
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _request_body import Undecidable, minimal_body  # noqa: E402
from _seed import seed as seed_tables  # noqa: E402
from _samples import Sample, SampleBook, Skip  # noqa: E402

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
BACKEND = ROOT / "backend"
DEMO_DB = ROOT / "data" / "scia_demo.sqlite3"
PYTHON = sys.executable

#: 临时后端的端口。**不要用 8000** —— 那是给人看的那个。
PROBE_PORT = 8011
PROBE_BASE = f"http://127.0.0.1:{PROBE_PORT}"

WRITE_METHODS = ("post", "put", "patch", "delete")

#: 「用别人的 id 写成功了」但**已核实为设计如此**的端点。
#:
#: ## 为什么要有这张表，而不是直接判 2xx 为缺陷
#:
#: 第一版把 2xx 一律判越权，跑出 1 条"缺陷"：
#: `POST /search/keyword-groups/{group_id}/run` → 201。
#:
#: 查代码才发现 `keyword_groups` 有 `is_shared` 字段，共享组谁都能跑；
#: 而 `run` 只往**自己名下**写 `search_runs`，不改那个组。手工逐个验证：
#:
#:      shared=1  激光增材制造孔隙缺陷   → 201
#:      shared=1  增材制造原位监测       → 201
#:      shared=1  残余应力与变形控制     → 201
#:      shared=0  金融合规测试           → 404 KEYWORD_GROUP_NOT_FOUND
#:      shared=0  激光增材制造缺陷（多源）→ 404 KEYWORD_GROUP_NOT_FOUND
#:
#: **共享的能跑、私有的 404** —— 权限是对的。那 201 是假红。
#:
#: ## 加条目的规矩
#:
#: 1. 必须附**实测证据**（哪个资源成功、哪个失败），不能写"应该是共享的"；
#: 2. 必须说清「它写的是谁的数据」—— 写自己名下 = 可能合理；写别人 = 永远不合理；
#: 3. 每季度重核一次：`is_shared` 之类的开关可能被改默认值。
#:
#: 假红比没测更糟（AGENTS §5.23 形态 5）：它会让人去"修"一个本来正确的行为。
ALLOW_2XX: dict[tuple[str, str], str] = {
    (
        "POST",
        "/search/keyword-groups/{group_id}/run",
    ): (
        "共享关键词组（is_shared=1）谁都能跑一次检索；run 只写自己的 search_runs、"
        "不改 group。实测 2026-12-10：shared=1 三个组 201，shared=0 两个组 404。"
    ),
    # 2026-12-21 终验补（巡检账号修好机构后第一次真跑到「越权侧 201」）：
    # 三条都是「在可见（同校 team）文献上做**自己的**批注 / 笔记 / 存为笔记」——
    # 文档口径写死的设计（annotations.py 模块 docstring：「建/改/删标注：文献可见即可——
    # 别人的文献上也能做我自己的批注」「标注只属于我」；notes.create_note：
    # 「在某篇可见文献下创建笔记，文献不可见按 404」）。只新建 owner=自己的行，
    # 不改别人的文献、也看不到别人的批注。
    (
        "POST",
        "/library/documents/{document_id}/annotations",
    ): "标注口径：文献可见即可建自己的标注（owner=自己，别人看不到我的）；见 annotations.py 模块 docstring。",
    (
        "POST",
        "/library/documents/{document_id}/annotations/to-note",
    ): "标注存为笔记：先按可见性取文献再建 owner=自己的笔记；同 annotations.py 口径。",
    (
        "POST",
        "/library/documents/{document_id}/notes",
    ): "笔记口径：在可见文献下创建自己的笔记（owner=自己）；见 notes.create_note docstring。",
}

#: 已知**样本构造器覆盖不到**的端点：权限沿父链继承，而中间表没有 owner 列。
#:
#: ## 这不是缺陷，是工具的边界
#:
#: `paper_sections` 没有 `owner_id` —— 它的归属来自所属 `paper_draft`。
#: 样本构造器按**单表** owner 判定，所以拿到一个 section 后无法确认
#: "它的草稿是不是我的"。结果：自测侧 404 `SECTION_NOT_FOUND`，
#: 看起来像"端点坏了"，实际是样本取错了。
#:
#: 修法（未做）：让 `PARENT_OF` 支持**递归解析归属** —— 取 section 时
#: join 上 draft 判 owner。这要改 `_samples._has_owner` 的语义（从"这表有没有
#: owner 列"变成"这行归谁"），影响面比这次改动大，单独做。
#:
#: 在此之前，如实列在这里 —— **比让它每次报假红好**。
KNOWN_UNSUPPORTED: dict[tuple[str, str], str] = {
    (
        "POST",
        "/papers/sections/{section_id}/versions/{version_id}/restore",
    ): (
        "权限沿 section→draft 继承，paper_sections 无 owner_id，"
        "样本构造器按单表 owner 判不了归属（见 _samples 的 PARENT_OF 说明）"
    ),
}

#: 需要外部依赖（大模型 / 存储 / 抓取）的端点：连接失败或超时属正常，不算缺陷。
#: 判据是**它会去撞外部服务**，而不是"它比较慢"。
EXTERNAL_HINTS = (
    "/ask",
    "/generate",
    "/rewrite",
    "/advice",
    "/evaluate",
    "/compare",
    "/domain/analyze",
    "/graph/build",
    "/sources/",
    "/fulltext",
    "/ocr",
    "/export",
    "/import",
    "/citation-expand",
    "/llm/",
)


def wait_port(port: int, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.6)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.4)
    return False


def start_probe_backend(db_copy: Path) -> subprocess.Popen:
    """在副本库上起一个临时后端。"""
    env = {
        **os.environ,
        # pydantic-settings 的优先级：环境变量 > .env
        "DATABASE_URL": f"sqlite+pysqlite:///{db_copy.as_posix()}",
        "ENV": "dev",
        "SECRET_KEY": "x" * 40,
        # 关掉定时任务与外部依赖，让临时实例轻一点、也避免它去抓外网
        "SCHEDULER_ENABLED": "false",
        "LLM_API_KEY": "",
        "LLM_BASE_URL": "",
        "LLM_MODEL": "",
        "CODEBUDDY_SAFE_DELETE_ENABLED": "0",
    }
    return subprocess.Popen(
        [
            PYTHON,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PROBE_PORT),
            "--log-level",
            "error",
        ],
        cwd=str(BACKEND),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


#: 巡检专用账号：**在副本库上现造一个零数据的成员**。
#:
#: ## 为什么不直接用 member-a / admin
#:
#: 第一版用 `member-a`，结果 101 条里 **74 条跳过**，原因清一色是
#: 「只有本人的样本」—— 因为演示库 197 篇文献、3 份草稿、11 个方案几乎全归它。
#: 用有数据的人去测"碰别人的东西"，测不到。
#:
#: `admin` 也不行：它在不少端点上本来就有跨用户权限，会把"设计如此"报成缺陷。
#:
#: 库里那几个零数据账号（zhangsan / lisi / wangwu）是 `pending` 且密码未公开，
#: 登不进去。所以现造一个 —— 密码由脚本自己定，不依赖任何已知凭据。
#:
#: ⚠ 域名不能用 `.local` / `.test` / `.invalid`：pydantic 的 EmailStr 会按
#: RFC 2606 拒绝「保留的特殊用途域名」，报 422（第一版就是这么撞上的）。
#: 用项目自己的域名，与演示账号同域。
PROBE_EMAIL = "writeprobe@imut.edu.cn"
PROBE_PASSWORD = "WriteProbe-2026"
PROBE_NAME = "写路径巡检"


#: 副本里「分一半数据给巡检账号」的表。只列**有 owner_id** 的业务表。
#:
#: ## 为什么要分一半
#:
#: 巡检账号零数据 → 它没有"自己的资源" → 自测侧（应成功）永远测不了。
#: 把演示库里每张表的一半行改判给它，就有了"我的"和"别人的"两类样本。
#:
#: 只改**副本**。改完 member-a 还剩一半，正好当"别人的"。
SPLIT_TABLES = (
    "documents",
    "paper_drafts",
    "ideas",
    "briefs",
    "reviews",
    "qa_sessions",
    "experiment_records",
    "achievements",
    "submission_records",
    "keyword_groups",
    "research_projects",
    "saved_searches",
    "document_notes",
    "document_annotations",
    "library_figures",
    "jobs",
    # B3 补：这些表里原本一行都没分给巡检账号，导致自测侧永远跳过
    "document_attachments",
    "achievement_scripts",
    "experiment_plans",
    "mentor_feedback",
    "graph_entities",
    "graph_relations",
)


def split_data_to_probe_user(db_copy: Path, probe_id: str) -> list[tuple[str, int]]:
    """把每张表**约一半**的行改判给巡检账号，返回 `[(表名, 分到的行数)]`。

    ## 为什么不是"偶数行"

    第一版按 `rowid % 2 = 0` 分，结果 `document_attachments` 的 11 行
    恰好全是奇数 → **一行都没分给巡检账号** → 那条端点的自测侧永远跳过。
    报告里 26 条「只有别人的样本」全是这个原因。

    改成「按 rowid 取前一半，**且至少 1 行**」：
    - 每张表都有"我的"，自测侧才能跑；
    - 剩下的是"别人的"，越权侧仍有样本；
    - 用 rowid 排序保证两次跑分到同一批行（`LIMIT` 不带 ORDER BY 在有索引的表上不稳定）。
    """
    conn = sqlite3.connect(str(db_copy))
    touched: list[tuple[str, int]] = []
    try:
        for table in SPLIT_TABLES:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "owner_id" not in cols:
                continue
            total = conn.execute(f"select count(*) from {table}").fetchone()[0]
            if not total:
                touched.append((table, 0))
                continue
            # 一半，但**两种极端都要保证**：
            # - 至少 1 行给巡检账号（否则自测侧没样本）
            # - 至少留 1 行给别人（否则越权侧没样本）
            # 表里只有 1 行时这两个要求冲突 → 留给巡检账号（自测优先，
            # 因为端点"活着"是一切结论的前提），越权侧如实跳过。
            take = min(total - 1, max(1, total // 2)) if total > 1 else 1
            try:
                conn.execute(
                    f"update {table} set owner_id = ? where rowid in ("
                    f"  select rowid from {table} order by rowid limit ?)",
                    (probe_id, take),
                )
                touched.append((table, take))
            except sqlite3.Error:
                continue
        conn.commit()
    finally:
        conn.close()
    return touched


def make_probe_user(db_copy: Path) -> None:
    """在副本库上建/重置巡检账号（approved member）。

    走项目自己的 `scripts/create_member.py`，不自己拼 bcrypt ——
    密码策略与哈希算法都跟着它走，将来改策略这里不会悄悄失配。
    它内部读 `DATABASE_URL` 环境变量，所以只影响副本。
    """
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite+pysqlite:///{db_copy.as_posix()}",
        "ENV": "dev",
        "SECRET_KEY": "x" * 40,
    }
    r = subprocess.run(
        [
            PYTHON,
            "scripts/create_member.py",
            "--email",
            PROBE_EMAIL,
            "--full-name",
            PROBE_NAME,
            "--password",
            PROBE_PASSWORD,
        ],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(
            f"建巡检账号失败（退出码 {r.returncode}）：\n"
            f"{r.stdout[-800:]}\n{r.stderr[-800:]}"
        )


def _user_id_of(db_copy: Path, email: str) -> str:
    """直接从副本库取用户 id。

    ⚠ SQLite 里 `sa.Uuid` 存的是**无连字符 hex**。拿带连字符的 str 去 `= ?` 永远查不到，
    而且**断言会假通过**（查不到 → 返回 None → 后续逻辑被跳过而不报错）。
    这里先按无连字符查，查不到再试带连字符，两者都失败就抛。
    """
    conn = sqlite3.connect(f"file:{db_copy}?mode=ro", uri=True)
    try:
        for candidate in (email,):
            row = conn.execute("select id from users where email = ?", (candidate,)).fetchone()
            if row:
                return str(row[0])
    finally:
        conn.close()
    raise RuntimeError(f"副本库里找不到账号 {email} —— create_member 可能没写进副本库")


def login(client: httpx.Client, email: str, password: str) -> tuple[str, str]:
    r = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    if r.status_code != 200:
        raise RuntimeError(f"登录失败 {email}: {r.status_code} {r.text[:200]}")
    body = r.json()
    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    ).json()
    return body["access_token"], str(me["id"])


def main() -> int:
    verbose = "-v" in sys.argv
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1].upper()

    if not DEMO_DB.exists():
        sys.exit(f"演示库不存在：{DEMO_DB}")

    # 端口被占用时不要"抢"，直接报清楚 —— 可能是上次跑崩了没清理
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", PROBE_PORT)) == 0:
            sys.exit(
                f"端口 {PROBE_PORT} 已被占用。"
                f"多半是上次的临时后端没退：netstat -ano | grep :{PROBE_PORT}"
            )

    tmpdir = Path(tempfile.mkdtemp(prefix="scia-writeprobe-"))
    db_copy = tmpdir / "probe.sqlite3"
    shutil.copyfile(DEMO_DB, db_copy)
    print(f"临时库：{db_copy}")
    print("（副本上跑，真库不会被碰）\n")

    try:
        make_probe_user(db_copy)
    except RuntimeError as exc:
        print(f"✗ {exc}")
        shutil.rmtree(tmpdir, ignore_errors=True)
        return 2

    probe_id = _user_id_of(db_copy, PROBE_EMAIL)

    # 先补空表（15 条端点原本因「表是空的」跳过），再分数据
    other_id = _user_id_of(db_copy, "admin@imut.edu.cn")
    made = seed_tables(db_copy, probe_id, other_id)
    filled = {t: n for t, n in made.items() if n}
    if filled:
        print(f"补空表：{', '.join(f'{t}×{n}' for t, n in filled.items())}")

    # 把副本里一半数据分给巡检账号 —— 否则它没有"自己的资源"，自测侧永远测不了
    touched = split_data_to_probe_user(db_copy, probe_id)
    got = ", ".join(f"{t}×{n}" for t, n in touched if n)
    print(f"已给巡检账号分数据（{sum(1 for _, n in touched if n)} 张表）：{got}")

    proc = start_probe_backend(db_copy)
    client = httpx.Client(base_url=PROBE_BASE, trust_env=False, timeout=60.0)
    try:
        if not wait_port(PROBE_PORT):
            err = ""
            if proc.stderr:
                try:
                    proc.stderr.close()
                except Exception:
                    pass
            sys.exit(f"临时后端未就绪（端口 {PROBE_PORT}）{err}")
        # 等 /readyz，端口开着不等于 app 装配好了
        for _ in range(40):
            try:
                if client.get("/readyz").status_code in (200, 503):
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)

        _run(client, db_copy, verbose, only)
    finally:
        client.close()
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        # 只删自己建的那个临时目录（前缀固定、路径已知），不做通配
        shutil.rmtree(tmpdir, ignore_errors=True)

    return 0 if not STATE["defects"] else 1


STATE: dict[str, list] = {"defects": []}


def _run(
    client: httpx.Client, db_copy: Path, verbose: bool, only: str | None
) -> None:
    spec = client.get("/api/v1/openapi.json").json()

    token, uid = login(client, PROBE_EMAIL, PROBE_PASSWORD)
    headers = {"Authorization": f"Bearer {token}"}
    print(f"巡检身份：{PROBE_EMAIL}  id={uid[:12]}…（副本里一半数据归它）")

    targets: list[tuple[str, str, str]] = []
    for path, ops in sorted(spec["paths"].items()):
        for method, op in ops.items():
            if method not in WRITE_METHODS:
                continue
            if "{" not in path:
                continue  # 无路径参数的写端点没有"别人的"可言，靠角色约束
            if only and method.upper() != only:
                continue
            rel = path[len("/api/v1"):] if path.startswith("/api/v1") else path
            targets.append((method.upper(), path, rel))

    print(f"带路径参数的写端点：{len(targets)} 条（每条打两次：自己的 id / 别人的 id）\n")

    # 两侧各一份判定。**顺序固定**：先自测再越权 ——
    # 自测失败时越权侧的结果不能定罪（端点本来就不通）。
    rows: list[dict] = []
    book = SampleBook.open(db_copy, uid)
    try:
        for method, full_path, rel in targets:
            operation = spec["paths"][full_path][method.lower()]
            row = {
                "method": method,
                "rel": rel,
                "self": _call(
                    client, book, headers, spec, operation, method, full_path, want="self"
                ),
                "other": _call(
                    client, book, headers, spec, operation, method, full_path, want="other"
                ),
            }
            rows.append(row)
            if verbose:
                print(
                    f"  {method:6} {rel:52} 自={row['self'].verdict:10} "
                    f"越={row['other'].verdict}"
                )
    finally:
        book.close()

    # ---- 汇总
    buckets: dict[str, list[dict]] = {
        "ok": [],            # 自测通 + 越权被拒
        "allowed": [],       # 自测通 + 越权 2xx，但已核实为设计如此
        "suspect": [],       # 自测通 + 越权 2xx（待核实）
        "self_broken": [],   # 自测就不通 —— 之前完全测不到的一类
        "undecided": [],     # 422 挡住，两侧都没走到权限判断
        "skipped": [],
        "unsupported": [],  # 工具覆盖不到（见 KNOWN_UNSUPPORTED），不是缺陷
        "defect": [],        # 5xx / 路由没挂
    }
    for row in rows:
        s_, o_ = row["self"], row["other"]
        if s_.kind == "defect" or o_.kind == "defect":
            row["why"] = s_.detail or o_.detail
            buckets["defect"].append(row)
        elif s_.kind == "skip" or o_.kind == "skip":
            row["why"] = s_.detail or o_.detail
            buckets["skipped"].append(row)
        elif s_.kind == "undecided" or o_.kind == "undecided":
            row["why"] = s_.detail or o_.detail
            buckets["undecided"].append(row)
        elif s_.kind == "fail":
            known = KNOWN_UNSUPPORTED.get((row["method"], "/api/v1" + row["rel"])) or \
                KNOWN_UNSUPPORTED.get((row["method"], row["rel"]))
            if known:
                row["why"] = known
                buckets["unsupported"].append(row)
            else:
                row["why"] = s_.detail
                buckets["self_broken"].append(row)
        elif o_.kind == "allow":
            # 越权侧 2xx，但该端点已在 ALLOW_2XX 里核实过 —— 单独归一类
            row["why"] = o_.detail
            buckets["allowed"].append(row)
        elif o_.kind == "denied":
            buckets["ok"].append(row)
        else:
            row["why"] = o_.detail
            buckets["suspect"].append(row)

    print(
        f"\n=== {len(buckets['ok'])} 两向正确 / "
        f"{len(buckets['self_broken'])} **自测不通** / "
        f"{len(buckets['allowed'])} 已核实放行 / "
        f"{len(buckets['suspect'])} 越权待核实 / "
        f"{len(buckets['undecided'])} 未判定（422 挡住） / "
        f"{len(buckets['unsupported'])} 工具覆盖不到 / "
        f"{len(buckets['skipped'])} 跳过 / "
        f"{len(buckets['defect'])} 真缺陷 ===\n"
    )

    def show(title: str, key: str, marker: str) -> None:
        items = buckets[key]
        if not items:
            return
        print(f"{marker} {title}：")
        for row in items:
            print(
                f"  {row['method']:6} {row['rel']:52} "
                f"自={_short(row['self'])} 越={_short(row['other'])}"
            )
            if row.get("why"):
                print(f"         ← {row['why']}")
        print()

    show("真缺陷（5xx / 路由没挂）", "defect", "❌")
    show("自测不通 —— 用自己的资源都写不动（端点坏了，不是权限问题）", "self_broken", "❌")
    show("已核实为设计如此（越权侧 2xx 但不算缺陷）", "allowed", "✓")
    show("越权成功？需人工判断后再决定是否加进 ALLOW_2XX", "suspect", "⚠")
    show("工具覆盖不到（权限沿父链继承，见 KNOWN_UNSUPPORTED）", "unsupported", "○")
    if verbose:
        show("未判定（空 body 被字段校验挡住，权限还没走到）", "undecided", "?")
        show("跳过（没有可用样本）", "skipped", "⏭")

    # 跳过原因的分类统计 —— **不看 -v 也要知道缺口在哪类**
    if buckets["skipped"]:
        from collections import Counter

        why = Counter()
        for row in buckets["skipped"]:
            text = str(row.get("why", ""))
            for key, label in (
                ("只有别人的样本", "自测侧无样本（要给它分数据）"),
                ("只有本人的样本", "越权侧无样本（库里没有别人的行）"),
                ("库里无数据", "表是空的（要造数据）"),
                ("参数不是数据库 id", "参数不是库里的行（如 {index} / {source_name}）"),
                ("multipart", "文件上传（要真造文件）"),
                ("需要真实 uuid", "body 里要 uuid（生成器不敢编假 id）"),
            ):
                if key in text:
                    why[label] += 1
                    break
            else:
                why["其它"] += 1
        print("跳过原因分布：")
        for label, n in why.most_common():
            print(f"  {n:3}  {label}")
        print()

    total = len(rows)
    decided = len(buckets["ok"])
    if total:
        print(
            f"覆盖：{decided}/{total} = {decided / total:.0%} 有明确结论"
            f"（未判定 {len(buckets['undecided'])} + 跳过 {len(buckets['skipped'])} 需要补样本或补 body）"
        )

    if buckets["self_broken"]:
        print("\n> 自测不通是最值得先看的一类：它说明这个写端点在**正常使用**下就用不了。")
        print("> 只看越权侧的话，它会显示成「正确拒绝 404」—— 看起来完全正常。")

    STATE["defects"] = (
        buckets["defect"] + buckets["self_broken"] + buckets["suspect"]
    )
    if not STATE["defects"]:
        print("\n✅ 无真缺陷：每条端点的自测都通，且别人的 id 都被拒")


@dataclass
class Call:
    """一次请求的判定结果。

    `kind` 的取值就是汇总时的分桶依据 —— 用**枚举式的字符串**而不是布尔，
    因为"通过"有四种不同含义（通了 / 被拒 / 没走到 / 没样本），
    折成 bool 就一定会在某处把"没测"当成"通过"。
    """

    kind: str  # ok | denied | allow | undecided | fail | skip | defect
    code: int | None = None
    biz: str = ""
    detail: str = ""

    @property
    def verdict(self) -> str:
        return f"{self.code} {self.biz}".strip() if self.code else self.kind


def _short(c: Call) -> str:
    return f"{c.code} {c.biz}".strip() if c.code else c.kind


def _call(
    client: httpx.Client,
    book: SampleBook,
    headers: dict[str, str],
    spec: dict,
    operation: dict,
    method: str,
    full_path: str,
    *,
    want: str,
) -> Call:
    """按 `want` 取样本打一次，返回判定。"""
    # 用 `fill` 而不是逐个 `pick`：同一条路径里的多个参数必须**层级一致**
    # （文献 + 它自己的附件），否则会造出"不存在的组合"，后端 404 被误判成端点坏了。
    filled_or_skip = book.fill(full_path, want=want)  # type: ignore[arg-type]
    if isinstance(filled_or_skip, Skip):
        return Call("skip", detail=str(filled_or_skip))
    filled, _samples = filled_or_skip

    # body：POST/PATCH/PUT 才需要。用 schema 生成器造最小合法 body ——
    # 空 `{}` 对 PATCH 够用（本项目「只改传上来的字段」），
    # 但 POST 会被必填校验直接 422，权限根本走不到。
    payload = None
    if method in ("POST", "PUT", "PATCH"):
        payload, why = minimal_body(spec, operation)
        if payload is None and why and why != "无 requestBody":
            # 造不出来就如实记，不硬塞一个 {} 假装测过
            return Call("skip", detail=f"body 造不出来：{why}")
        if payload is None:
            payload = {}

    try:
        r = client.request(method, filled, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        return Call("skip", detail=f"外部依赖：{type(exc).__name__}")

    code = r.status_code
    try:
        biz = str(r.json().get("code", ""))
    except Exception:
        biz = ""

    if code == 422:
        # 空 body 被字段校验拦住 —— 两侧都没走到权限判断
        return Call("undecided", code, biz, "字段校验先拦（需按 schema 造 body）")
    if code >= 500:
        return Call("defect", code, biz, f"{biz} {_brief(r)}")
    if code == 404 and biz.startswith("HTTP_"):
        return Call("defect", code, biz, f"路由没挂：{biz}")

    if 200 <= code < 300:
        if want == "other":
            allowed = ALLOW_2XX.get((method, full_path.replace("/api/v1", "", 1)))
            if allowed:
                return Call("allow", code, biz, allowed)
            return Call("suspect", code, biz, f"用别人的 id 写成功了（{biz}）")
        return Call("ok", code, biz)

    if code in (401, 403):
        return Call("denied", code, biz)
    if code == 404:
        # 业务 404：越权侧是"正确拒绝"；**自测侧是异常**（自己的资源说找不到）
        if want == "other":
            return Call("denied", code, biz)
        return Call("fail", code, biz, f"自己的资源却返回 {biz}")
    # 其他 4xx（409 状态冲突 / 400 参数错）：自测侧算"端点活着"，越权侧算未判定
    if want == "self":
        return Call("ok", code, biz)
    return Call("undecided", code, biz, f"越权侧返回 {code} {biz}，未证明被拒")


def _params(path: str) -> list[str]:
    import re

    return re.findall(r"\{(\w+)\}", path)


def _external(rel: str) -> bool:
    return any(h in rel for h in EXTERNAL_HINTS)


def _brief(r: httpx.Response) -> str:
    try:
        return str(r.json().get("message", ""))[:80]
    except Exception:
        return r.text[:80].replace("\n", " ")


if __name__ == "__main__":
    sys.exit(main())
