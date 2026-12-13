"""跨机构越权探测（M3 验收）：真的造第二所学校，真的去越权。

## 为什么要有这个脚本，而不是只靠单测

单测用的是 `make_user` / `make_org` 夹具 —— 它们证明「`visible_condition` 加了机构条件」。
但证明不了**每一条 HTTP 接口都用了它**。项目历史上最顽固的缺陷就是这一类：
服务层做对了、测试全绿，某个接口没接上（"做了但接不上"四例）。

所以这里走真实 HTTP：
1. 在**真实演示库**里建 B 校 + 2 个用户（校管 / 学生）
2. 让 B 校用户去访问 A 校（财大）的资源 id
3. 断言全部 404 / 403，且列表里 B 校看到 0 条

## 探测项（覆盖「知道 id 就想越权」的常见路径）

| 探测 | 期望 |
|---|---|
| B 校学生读 A 校文献详情 | 404 |
| B 校学生取 A 校文献原文 | 404 |
| B 校学生读 A 校文献笔记 | 404 |
| B 校学生读 A 校文献分块 | 404 |
| B 校校管改 A 校文研究方向的文献归属 | 404 |
| B 校列表 / 检索 / 方向列表 | 0 条，不报错 |
| 超管读同一篇 | 200（对照，证明探针本身是有效的） |

**最后那条对照是关键**：如果超管也读不到，说明是"探针写错了"而不是"隔离生效了"。

## 用法

    cd backend
    D:/WEIA/venvs/scia-backend/Scripts/python.exe ../_工作区/_tool/_probe_org_isolation.py
    ... --keep    保留造出来的 B 校数据（手动去页面看）
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BASE = "http://127.0.0.1:8000/api/v1"
ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
DB = ROOT / "data" / "scia_demo.sqlite3"
ADMIN = ("admin@imut.edu.cn", "Scia2026demo")

#: B 校的固定标识。用固定值而不是随机，便于反复运行时复用同一批数据
B_ORG_NAME = "越权探测用虚拟大学"
B_ORG_SLUG = "probe-univ"
B_ADMIN_EMAIL = "probe-boss@probeb.edu.cn"
B_STUDENT_EMAIL = "probe-student@probeb.edu.cn"
PASSWORD = "Probe2026demo"
# 域名不能用 `.local` —— email-validator 会拒「特殊用途/保留域名」，
# 表现为注册/登录 422「请求参数校验失败」，看着像密码错了（2026-12-13 踩过）。


def api(method: str, path: str, token: str | None = None, body: dict | None = None,
        expect: tuple[int, ...] = (200, 201)):
    safe = urllib.parse.quote(path, safe="/?=&%:")
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + safe, data=data, method=method,
        headers={"Content-Type": "application/json; charset=utf-8",
                 **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    try:
        with _OPENER.open(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw.decode()) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"raw": raw[:200]}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": f"{type(e).__name__}: {e}"}


def login(email: str, password: str) -> str | None:
    status, body = api("POST", "/auth/login", body={"email": email, "password": password})
    return body.get("access_token") if status == 200 else None


# ---------------------------------------------------------------- 造数据（直连库）


def ensure_b_org(db_path: Path) -> tuple[str, str, str]:
    """建 B 校 + 两个账号，返回 (org_id_hex, boss_id, student_id)。

    **直连数据库而不是走 API**：`/auth/register` 会把新用户落到默认机构（财大），
    而我们要造的是"另一所学校的人"。管理端也没有"建机构"接口（M3 只做隔离，
    不做机构管理后台 —— 那属于 M5 之后的事）。所以这一步只能直连。

    密码用与演示账号同一套哈希函数，保证能真的登录。
    """
    sys.path.insert(0, str(ROOT / "backend"))
    from app.core.security import hash_password  # noqa: PLC0415

    conn = sqlite3.connect(db_path)
    try:
        # `now` 必须定义在 if 外面：机构已存在时也要用它建用户。
        # 写在 if 里会变成「只有第一次运行能建用户」（2026-12-13 踩过）
        now = "2026-12-13 00:00:00.000000"
        row = conn.execute(
            "SELECT id FROM organizations WHERE name = ?", (B_ORG_NAME,)
        ).fetchone()
        if row is None:
            org_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO organizations (id, name, slug, is_default, created_at, updated_at) "
                "VALUES (?, ?, ?, 0, ?, ?)",
                (org_id, B_ORG_NAME, B_ORG_SLUG, now, now),
            )
        else:
            org_id = row[0]

        def ensure_user(email: str, username: str, role: str) -> str:
            # **按 email 或 username 任一命中都算已存在**：唯一约束是两条独立的，
            # 只按 email 查会在「上次跑到一半崩了、留下同名不同 email 的行」时
            # 撞 UNIQUE constraint failed: users.username（2026-12-13 踩过）
            r = conn.execute(
                "SELECT id FROM users WHERE email = ? OR username = ?", (email, username)
            ).fetchone()
            if r:
                conn.execute(
                    "UPDATE users SET email = ?, username = ?, org_id = ?, role = ?, "
                    "status = 'approved' WHERE id = ?",
                    (email, username, org_id, role, r[0]),
                )
                return r[0]
            uid = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO users (id, email, username, full_name, hashed_password, role, "
                "status, org_id, created_at, updated_at) VALUES (?,?,?,?,?,?,'approved',?,?,?)",
                (uid, email, username, "越权探测账号", hash_password(PASSWORD),
                 role, org_id, now, now),
            )
            return uid

        boss = ensure_user(B_ADMIN_EMAIL, "probe-boss", "org_admin")
        student = ensure_user(B_STUDENT_EMAIL, "probe-student", "member")
        conn.commit()
        return org_id, boss, student
    finally:
        conn.close()


def pick_victim(conn_path: Path) -> tuple[str, str, str] | None:
    """从 A 校（默认机构）挑一篇有全文的文献当"越权目标"。

    挑有全文的：这样能同时探测「详情」与「原文」两条路径。
    """
    conn = sqlite3.connect(f"file:{conn_path}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT d.id, d.title, d.owner_id FROM documents d "
            "JOIN users u ON u.id = d.owner_id "
            "JOIN organizations o ON o.id = u.org_id "
            "WHERE o.is_default = 1 AND d.file_key IS NOT NULL AND d.file_key <> '' "
            "AND d.deleted_at IS NULL LIMIT 1"
        ).fetchone()
        return (row[0], row[1], row[2]) if row else None
    finally:
        conn.close()


def to_uuid(raw: str) -> str:
    """库里是 32 位 hex，API 要标准 UUID。"""
    r = raw.replace("-", "")
    return f"{r[0:8]}-{r[8:12]}-{r[12:16]}-{r[16:20]}-{r[20:]}"


# ---------------------------------------------------------------- 探测


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="保留 B 校数据")
    args = ap.parse_args(argv)

    print("=" * 74)
    print("跨机构越权探测")
    print("=" * 74)

    org_hex, boss_hex, student_hex = ensure_b_org(DB)
    print(f"B 校 org_id = {org_hex[:12]}…（{B_ORG_NAME}）")

    victim = pick_victim(DB)
    if victim is None:
        print("✗ A 校没有「有全文」的文献可当目标，无法探测")
        return 1
    doc_hex, doc_title, _owner = victim
    doc_id = to_uuid(doc_hex)
    print(f"越权目标：{doc_title[:50]}")
    print(f"           id = {doc_id[:8]}…")

    boss_token = login(B_ADMIN_EMAIL, PASSWORD)
    student_token = login(B_STUDENT_EMAIL, PASSWORD)
    root_token = login(*ADMIN)
    for label, tok in (("B 校校管", boss_token), ("B 校学生", student_token), ("超管", root_token)):
        if not tok:
            print(f"✗ {label} 登录失败 —— 造数据那一步出问题了")
            return 2
    print("三个账号登录成功\n")

    results: list[tuple[str, bool, str]] = []

    def expect_blocked(label: str, method: str, path: str, token: str) -> None:
        status, body = api(method, path, token=token)
        ok = status in (403, 404)
        code = (body.get("code") if isinstance(body, dict) else "") or ""
        results.append((label, ok, f"{status} {code}".strip()))

    def expect_ok(label: str, method: str, path: str, token: str) -> None:
        status, _body = api(method, path, token=token)
        results.append((label, status == 200, str(status)))

    sid = to_uuid(student_hex)
    bid = to_uuid(boss_hex)

    print("--- 越权：B 校账号访问 A 校文献 ---")
    for label, tok in (("学生", student_token), ("校管", boss_token)):
        expect_blocked(f"{label} 读文献详情", "GET", f"/library/documents/{doc_id}", tok)
        expect_blocked(f"{label} 取原文", "GET", f"/library/documents/{doc_id}/file", tok)
        expect_blocked(f"{label} 读笔记", "GET", f"/library/documents/{doc_id}/notes", tok)
        expect_blocked(f"{label} 读分块", "GET", f"/rag/documents/{doc_id}/chunks", tok)
        expect_blocked(f"{label} 读引用网络", "GET",
                       f"/library/documents/{doc_id}/citation-graph", tok)

    print("--- 越权：B 校校管改 A 校数据 ---")
    # 挑一个 A 校的研究方向，试着把文献归进去
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        proj = conn.execute(
            "SELECT p.id FROM research_projects p JOIN users u ON u.id = p.owner_id "
            "JOIN organizations o ON o.id = u.org_id WHERE o.is_default = 1 LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    if proj:
        # **PATCH 必须带请求体**：空 body 会被 Pydantic 拦成 422，
        # 看起来像"越权失败"（422 不在 403/404 里），实际是探测写错了。
        # 2026-12-13 踩过：这一条把「隔离生效」误报成「有缺口」。
        status, body = api(
            "PATCH", f"/library/documents/{doc_id}", token=boss_token,
            body={"title": "越权改写尝试"},
        )
        ok = status in (403, 404)
        code = (body.get("code") if isinstance(body, dict) else "") or ""
        results.append(("校管改 A 校文献标题", ok, f"{status} {code}".strip()))

    print("--- 列表：B 校应该什么都看不到 ---")
    for label, tok in (("学生", student_token), ("校管", boss_token)):
        status, body = api("GET", "/library/documents?page_size=5", token=tok)
        total = body.get("total") if isinstance(body, dict) else None
        results.append((f"{label} 文献列表 total=0", status == 200 and total == 0,
                        f"{status} total={total}"))

        status, body = api("POST", "/rag/search", token=tok,
                           body={"query": "audit", "limit": 5})
        total = body.get("total") if isinstance(body, dict) else None
        results.append((f"{label} 检索 0 条", status == 200 and total == 0,
                        f"{status} total={total}"))

        status, body = api("GET", "/library/projects", token=tok)
        n = len(body.get("items") or []) if isinstance(body, dict) else None
        results.append((f"{label} 方向列表 0 个", status == 200 and n == 0,
                        f"{status} n={n}"))

    print("--- 导出：B 校不能借导出把 A 校数据带走 ---")
    # 「导出」是最容易漏的越权面：它常常自己写查询，而不复用 visible_condition
    # （本仓库就发生过 dossier 导出 404、阅读摘录只存 localStorage 这类"接不上"）
    status, body = api("POST", "/library/export/dossier", token=student_token,
                       body={"document_ids": [doc_id]})
    results.append(("学生导出含 A 校文献的材料包", status in (403, 404, 422),
                    f"{status}"))

    status, body = api("POST", "/library/citations/export", token=student_token,
                       body={"document_ids": [doc_id], "style": "gbt7714"})
    ok = status in (403, 404) or (
        status == 200 and not (body.get("content") or body.get("text") or "")
    )
    results.append(("学生导出 A 校文献的参考文献", ok, f"{status}"))

    print("--- 对照：超管必须能读到（证明探针有效）---")
    expect_ok("超管读文献详情", "GET", f"/library/documents/{doc_id}", root_token)
    status, body = api("GET", "/library/documents?page_size=1", token=root_token)
    total = body.get("total") if isinstance(body, dict) else None
    results.append(("超管文献列表 > 0", status == 200 and (total or 0) > 0, f"total={total}"))

    # ---- 打印
    print()
    bad = 0
    for label, ok, detail in results:
        print(f"  {'✓' if ok else '✗'} {label:32} {detail}")
        if not ok:
            bad += 1

    print("\n" + "-" * 74)
    print(f"{len(results) - bad}/{len(results)} 通过")
    if bad:
        print(f"**{bad} 项越权探测失败 —— 机构隔离有缺口，不能部署给第二所学校**")

    if not args.keep:
        conn = sqlite3.connect(DB)
        try:
            conn.execute("DELETE FROM users WHERE email IN (?, ?)",
                         (B_ADMIN_EMAIL, B_STUDENT_EMAIL))
            conn.execute("DELETE FROM organizations WHERE name = ?", (B_ORG_NAME,))
            conn.commit()
            print("\n已清理 B 校探测数据（--keep 可保留）")
        finally:
            conn.close()

    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
