"""带路径参数的 GET 全量巡检（判定口径收紧版）。

## 为什么重写第一版

第一版把 13 条「业务性拒绝」报成了缺陷，全是假红：

- `JOB_NOT_FOUND`：那条 job 属于别的用户 —— **权限隔离正确**
- `FILE_NOT_AVAILABLE`：这篇文献本来就没上传 PDF —— 业务提示正确
- `NO_ANNOTATIONS`：这篇没划任何标注 —— 正确
- `NOT_A_MATERIAL`：拿金融实体问材料画像 —— 正确

**假红比没测更糟**：它会让人去"修"一个本来正确的行为（AGENTS §5.23 形态 5）。

## 新判据：看 `code` 而不是看状态码

后端错误响应有统一形状 `{code, message, detail}`。而 `code` 恰好能区分两类 404：

| code | 含义 | 判定 |
|---|---|---|
| `HTTP_404` | **路由没挂上**（本项目的经典症状：旧进程 / prefix 加两次） | ❌ **真缺陷** |
| `XXX_NOT_FOUND` 等 | 业务层"这条你看不到/不存在" | ✅ 正常拒绝 |
| 5xx / 无 code | 崩了 | ❌ 真缺陷 |
| 2xx | — | ✅ |
| 401/403 | 权限设计 | ⏭ 跳过 |

这条判据不是我想的：AGENTS §3 记着「新路由报业务码 `TOKEN_INVALID`，
旧进程报 `{"code":"HTTP_404"}`」—— 正是这个区别。

## 样本怎么填

**按路径前缀选表**，不按参数名。第一版按参数名共用，导致
`/submissions/{record_id}` 拿到了 `experiment_records` 的 id（两张表都叫 record_id），
报了一堆假 404。

用法：
    D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_smoke_param_get.py [-v]
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

import httpx

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
DB = ROOT / "data" / "scia_demo.sqlite3"
BASE = "http://127.0.0.1:8000"

#: 完整路径正则 → (表名, 列名)。**按路径匹配，不按参数名。**
#:
#: 用正则而不是前缀：`/papers/{draft_id}` 与 `/papers/sections/{section_id}`
#: 都以前缀 `/papers/` 开头，前缀匹配会把 section 的 id 塞给 draft。
#: 第一版用前缀，直接导致 15 条「缺样本」被跳过 —— 而跳过的那些正是没测过的。
SAMPLE_BY_REGEX: list[tuple[str, str, str]] = [
    (r"^/api/v1/papers/sections/\{[^}]+\}", "paper_sections", "id"),
    (r"^/api/v1/papers/\{[^}]+\}", "paper_drafts", "id"),
    (r"^/api/v1/qa/sessions/\{[^}]+\}", "qa_sessions", "id"),
    (r"^/api/v1/qa/citations/\{[^}]+\}", "document_chunks", "id"),
    (r"^/api/v1/search/batches/\{[^}]+\}", "search_runs", "id"),
    (r"^/api/v1/search/keyword-groups/\{[^}]+\}", "keyword_groups", "id"),
    (r"^/api/v1/pdf_images/", "documents", "id"),
    (r"^/api/v1/rag/documents/", "documents", "id"),
    (r"^/api/v1/translate/segments/", "documents", "id"),
    (r"^/api/v1/library/documents/", "documents", "id"),
]

#: 路径前缀 → (表名, 列名)。正则没命中时退到这里。
#: 顺序从长到短匹配（`/library/documents` 优先于 `/library`）。
SAMPLE_BY_PREFIX: list[tuple[str, str, str]] = [
    ("/domain/graph/entities/", "graph_entities", "id"),
    ("/domain/plans/", "experiment_plans", "id"),
    ("/experiment-records/", "experiment_records", "id"),
    ("/library/documents/", "documents", "id"),
    ("/library/attachments/", "document_attachments", "id"),
    ("/mentor/attachments/", "document_attachments", "id"),
    ("/mentor/students/", "users", "id"),
    ("/admin/mentor/students/", "users", "id"),
    ("/reviews/", "reviews", "id"),
    ("/papers/drafts/", "paper_drafts", "id"),
    ("/ideas/", "ideas", "id"),
    ("/briefs/", "briefs", "id"),
    ("/jobs/", "jobs", "id"),
    ("/agents/runs/", "agent_runs", "id"),
    ("/search/runs/", "search_runs", "id"),
    ("/submissions/", "submission_records", "id"),
    ("/achievements/scripts/", "achievement_scripts", "id"),
    ("/achievements/", "achievements", "id"),
    ("/demo-samples/", "demo_samples", "id"),
    ("/figures/", "figures", "id"),
]

#: 路由级错误码前缀。**与 `backend/app/core/errors.py` 的 `ROUTE_MISSING_PREFIX` 同源**，
#: 改那边要改这里（这里不 import 后端：探针要能在后端起不来的情况下也能解释自己）。
#: 判据是前缀不是具体值 —— 503（依赖不可用）同样是「不是业务拒绝」，不该被当成权限问题。
ROUTE_MISSING_PREFIX = "HTTP_"


def is_route_missing(code: str) -> bool:
    """这条 code 是「路由没挂」还是「业务拒绝」。"""
    return code.startswith(ROUTE_MISSING_PREFIX)


def _query(db: sqlite3.Connection, table: str, column: str, admin_id: str | None):
    """取一行样本。**优先 admin 自己的**，没有才退回任意行。

    ## 为什么必须优先 admin 的

    第一版取「任意一行」，于是把权限隔离报成了缺陷：
    `qa_sessions` 14 条全属于别的用户 → admin 查详情 404。
    那是**正确行为**（列表也返回 0 条，一致），但脚本判成了 `QA_SESSION_NOT_FOUND` 缺陷。

    取了别人的行，404 永远有两种解释（权限 / 真缺陷），无法区分 ——
    这种测试等于没测。所以优先自己的；退回任意行时明确标注 `own=False`，
    让调用方知道「这条 404 不能定罪」。
    """
    has_owner = False
    if admin_id:
        try:
            cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
            has_owner = "owner_id" in cols
        except sqlite3.Error:
            has_owner = False
    if has_owner:
        row = db.execute(
            f"select {column} from {table} where {column} is not null "
            f"and owner_id = ? limit 1", (admin_id,)
        ).fetchone()
        if row:
            return str(row[0]), table, True
    try:
        row = db.execute(
            f"select {column} from {table} where {column} is not null limit 1"
        ).fetchone()
    except sqlite3.Error:
        return None
    return (str(row[0]), table, False) if row else None


#: 跳过原因（B7）。**必须区分**，因为两者的下一步完全不同：
#: - `no-rows`：规则对上了，只是库里这条表是空的 → 导数据后重跑就有覆盖；
#: - `not-an-id`：这个路径参数不是数据库 id（如 `/llm/prompts/{task}` 的
#:   task 是枚举名、`/demo-samples/{sample_id}` 的样本目录不在库里）→
#:   **无论导多少数据都测不到**，得手工写死样本。
SKIP_NO_ROWS = "库里无数据"
SKIP_NOT_AN_ID = "参数不是数据库 id"


def pick_sample(
    db: sqlite3.Connection, path: str, param: str, admin_id: str | None
) -> tuple[tuple[str, str, bool] | None, str]:
    """按路径（先正则、后前缀）给参数找样本。

    返回 `((值, 表名, 是否本人数据) | None, 跳过原因)`。
    第二项只在第一项为 None 时有意义（见 `SKIP_*` 两个常量）。
    """
    for pattern, table, column in SAMPLE_BY_REGEX:
        if re.search(pattern, path):
            got = _query(db, table, column, admin_id)
            if got:
                return got, ""
            return None, f"{SKIP_NO_ROWS}（{table}.{column} 查询为空）"
    for prefix, table, column in SAMPLE_BY_PREFIX:
        if path.startswith("/api/v1" + prefix) or path.startswith(prefix):
            got = _query(db, table, column, admin_id)
            if got:
                return got, ""
            return None, f"{SKIP_NO_ROWS}（{table}.{column} 查询为空）"
    return None, SKIP_NOT_AN_ID


def main() -> int:
    verbose = "-v" in sys.argv
    if not DB.exists():
        sys.exit(f"演示库不存在：{DB}")
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)

    c = httpx.Client(trust_env=False, timeout=30)
    spec = c.get(f"{BASE}/api/v1/openapi.json").json()
    tok = c.post(
        f"{BASE}/api/v1/auth/login",
        json={"email": "admin@imut.edu.cn", "password": "Scia2026demo"},
    ).json()["access_token"]
    H = {"Authorization": "Bearer " + tok}

    me = c.get(f"{BASE}/api/v1/auth/me", headers=H).json()
    admin_id = str(me.get("id", "")).replace("-", "")
    print(f"当前账号 {me.get('email')} id={admin_id[:12]}…")

    targets: list[tuple[str, str | None, str, bool]] = []
    for path, ops in sorted(spec["paths"].items()):
        if "get" not in ops or "{" not in path:
            continue
        filled, missing, all_own = path, [], True
        for name in re.findall(r"\{(\w+)\}", path):
            got, why = pick_sample(db, path, name, admin_id)
            if got is None:
                # 存 (参数名, 原因) 两段，打印时才拼 —— 报告里要能分开统计（B7）
                missing.append((name, why))
            else:
                filled = filled.replace("{" + name + "}", got[0])
                all_own = all_own and got[2]
        targets.append((path, filled if not missing else None, missing, all_own))
    db.close()

    testable = [t for t in targets if t[1]]
    skipped = [t for t in targets if not t[1]]
    print(f"带参 GET {len(targets)} 条：可测 {len(testable)} / 跳过 {len(skipped)}\n")
    for path, _, missing, _own in skipped:
        detail = "; ".join(f"{n} · {why}" for n, why in missing)
        print(f"  ⏭ {path}  ← {detail}")

    def print_skip_table() -> None:
        """B7：跳过清单出成 markdown，报告直接贴 —— 手抄必漏，而且漏了没人发现。"""
        by_reason: dict[str, list[str]] = {}
        for path, _, missing, _own in skipped:
            for _n, why in missing:
                by_reason.setdefault(why.split("（")[0], []).append(path)
        print("\n<!-- 下面这段直接贴进 docs/巡检_*.md 的「本轮跳过」小节 -->")
        print("\n| 跳过原因 | 条数 | 端点 |")
        print("|---|---:|---|")
        for reason, paths in sorted(by_reason.items()):
            joined = "<br>".join("`" + pth + "`" for pth in paths)
            print(f"| {reason} | {len(paths)} | {joined} |")
        no_rows = len(by_reason.get(SKIP_NO_ROWS, []))
        not_id = len(by_reason.get(SKIP_NOT_AN_ID, []))
        print(
            f"\n> 覆盖口径：{SKIP_NO_ROWS} 的 **{no_rows}** 条，导入数据后重跑即可覆盖；"
            f"{SKIP_NOT_AN_ID} 的 **{not_id}** 条，**导多少数据都测不到**，要手工补样本。\n"
        )

    ok, denied, defects = [], [], []
    for path, filled, _why, own in testable:
        assert filled
        try:
            r = c.get(BASE + filled, headers=H)
        except Exception as ex:
            defects.append((path, "EXC", f"{type(ex).__name__}: {ex}"))
            continue
        code = r.status_code
        if 200 <= code < 300:
            ok.append(path)
            continue
        if code in (401, 403):
            denied.append((path, code))
            continue
        # 看业务 code 而不是只看状态码
        try:
            body = r.json()
            biz = str(body.get("code", ""))
            msg = str(body.get("message", ""))[:90]
        except Exception:
            body, biz, msg = {}, "", r.text[:90].replace("\n", " ")
        if code >= 500 or is_route_missing(biz) or not biz:
            defects.append((path, code, f"{biz} {msg}".strip()))
        elif own:
            # 样本是**自己的**数据还被拒 → 这才可疑，值得人看一眼
            denied.append((path, code, biz, msg + "（本人数据被拒，需确认）"))
        else:
            denied.append((path, code, biz, msg + "（跨用户样本，404 属权限隔离）"))

    print(f"\n=== {len(ok)} 通过 / {len(denied)} 业务拒绝（正常） / {len(defects)} 真缺陷 ===\n")
    if denied and verbose:
        print("业务拒绝明细：")
        for item in denied:
            if len(item) == 4:
                print(f"  [{item[1]}] {item[0]}  {item[2]}: {item[3]}")
            else:
                print(f"  [{item[1]}] {item[0]}")
        print()
    if defects:
        print("❌ 真缺陷：")
        for path, code, body in defects:
            print(f"  [{code}] {path}\n        {body}")
    else:
        print("✅ 无真缺陷")
    if "--skips-md" in sys.argv:
        print_skip_table()
    return 0 if not defects else 1


if __name__ == "__main__":
    sys.exit(main())
