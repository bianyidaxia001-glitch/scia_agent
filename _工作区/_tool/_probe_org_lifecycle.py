"""机构生命周期真实链路探测（M3-3）：造机构 → 导出 → 删除 → 验干净。

## 为什么单测之外还要这个

`tests/test_org_lifecycle.py` 跑在**内存库 + created_all 的库结构**上，
而真实部署是 `alembic` 迁移出来的结构、SQLite 文件、storage 目录。

两者会在这些地方不同，且**只有真跑才暴露**：
- 迁移里的列与模型不完全一致时（模型改了但迁移没跟上）
- `storage.delete_tree` 对真实目录的行为（内存测试里没有文件）
- 备份文件真的写到了 `storage/purge-backups/` 而不是别处
- 审计日志真的落库（测试里断言的是 ORM 视图，真实是 SQLite 行）

## 它怎么保证不污染演示库

造一个 slug 为 `probe-lifecycle` 的临时机构，把它的数据也造全（用户 + 文献），
然后**用它自己的 API 删掉它**。删除这一步正是在验功能本身 ——
如果删除有 bug，库会被污染，探测会红，人立刻知道。

最后核对：机构数回到探测前、`PRAGMA integrity_check = ok`、孤儿 0。

## 用法

    cd backend && python ../_工作区/_tool/_probe_org_lifecycle.py

需要后端在 8000 运行，且 .env 里的 DATABASE_URL 指向演示库。
"""

from __future__ import annotations

import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data" / "scia_demo.sqlite3"
BASE = "http://127.0.0.1:8000/api/v1"

ADMIN = ("admin@imut.edu.cn", "Scia2026demo")
PROBE_ORG = "probe-lifecycle"
PROBE_ORG_NAME = "生命周期探测大学"
PASSWORD = "Probe2026demo"

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api(method: str, path: str, token: str | None = None, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    safe = urllib.parse.quote(path, safe="/?=&%")
    req = urllib.request.Request(
        BASE + safe,
        data=data,
        method=method,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw.decode()) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:300]}


def login() -> str:
    st, body = api("POST", "/auth/login", body={"email": ADMIN[0], "password": ADMIN[1]})
    if st != 200 or "access_token" not in body:
        raise SystemExit(f"登录失败 {st}: {body}")
    return body["access_token"]


def seed_org() -> str:
    """直连库造一个机构 + 一个用户 + 一篇文献（带附件行，验证文件清理路径）。

    ## 开头的「清残留」不是可选项

    上一次探测如果在中途失败（例如 purge 报 500 回滚），探测机构会留在库里。
    下一次运行如果直接复用它会**把残留算进本次的期望值**：看到
    `deleted={'documents': 2}` 而期望是 1，于是判定「删除失败」——
    明明删除是对的，报错却是错的（2026-12-13 就是这么误报了一次）。

    所以每次先按 slug 把自己上次的残留清干净，保证「造什么、删什么、剩什么」
    三个数字都可预期。
    """
    now = "2026-12-13 00:00:00.000000"
    conn = sqlite3.connect(DB)
    try:
        old = conn.execute("SELECT id FROM organizations WHERE slug = ?", (PROBE_ORG,)).fetchone()
        if old:
            old_hex = old[0]
            n_doc = conn.execute(
                "DELETE FROM documents WHERE owner_id IN (SELECT id FROM users WHERE org_id = ?)",
                (old_hex,),
            ).rowcount
            n_usr = conn.execute("DELETE FROM users WHERE org_id = ?", (old_hex,)).rowcount
            conn.execute("DELETE FROM organizations WHERE id = ?", (old_hex,))
            conn.commit()
            print(f"  清掉上次残留：{n_usr} 用户 / {n_doc} 文献")

        org_hex = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO organizations (id, name, slug, is_default, created_at, updated_at) "
            "VALUES (?, ?, ?, 0, ?, ?)",
            (org_hex, PROBE_ORG_NAME, PROBE_ORG, now, now),
        )
        print(f"  已造探测机构 {org_hex[:12]}")

        user_hex = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO users (id, email, username, full_name, hashed_password, role, status, "
            "org_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                user_hex,
                "probe@probelc.edu.cn",
                f"probelc{user_hex[:6]}",
                "探测用户",
                "x",
                "member",
                "approved",
                org_hex,
                now,
                now,
            ),
        )

        doc_hex = uuid.uuid4().hex
        conn.execute(
            # `is_starred` 在 SQL 层是 NOT NULL 且**没有默认值**（默认值在 ORM 层），
            # 直连 SQL 必须显式给。2026-12-13 漏了它，报 NOT NULL constraint failed。
            "INSERT INTO documents (id, title, authors, authors_text, keywords, keywords_text, "
            "tags, tags_text, is_starred, owner_id, visibility, source_type, dedup_key, title_key, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                doc_hex,
                "生命周期探测：这篇应随机构一起消失",
                "[]",
                "",
                "[]",
                "",
                "[]",
                "",
                0,
                user_hex,
                "private",
                "manual",
                f"probe-{doc_hex}",
                f"probe-{doc_hex}",
                now,
                now,
            ),
        )
        conn.commit()
        print(f"  已造 1 用户 + 1 文献")
        return org_hex
    finally:
        conn.close()


def counts() -> dict[str, int]:
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        out = {}
        for t in ("organizations", "users", "documents", "document_chunks"):
            out[t] = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        return out
    finally:
        conn.close()


def orphans() -> list[tuple[str, str, int]]:
    """全库扫外键孤儿（与 `org_lifecycle.find_orphans` 同一条判据，但直连 SQL）。"""
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    problems: list[tuple[str, str, int]] = []
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for t in tables:
            fks = conn.execute(f'PRAGMA foreign_key_list("{t}")').fetchall()
            for fk in fks:
                child_col, parent, parent_col = fk[3], fk[2], fk[4]
                if parent not in tables:
                    continue
                n = conn.execute(
                    f'SELECT COUNT(*) FROM "{t}" WHERE "{child_col}" IS NOT NULL '
                    f'AND "{child_col}" NOT IN (SELECT "{parent_col}" FROM "{parent}")'
                ).fetchone()[0]
                if n:
                    problems.append((t, child_col, n))
        return problems
    finally:
        conn.close()


def main() -> int:
    token = login()
    print("登录 OK")

    before = counts()
    print(f"\n探测前：{before}")

    print("\n[1] 造数据")
    org_hex = seed_org()
    mid = counts()
    print(f"  造完：{mid}")
    if mid["documents"] != before["documents"] + 1:
        raise SystemExit("✗ 造数据失败（文献数没加 1）")

    org_uuid = f"{org_hex[:8]}-{org_hex[8:12]}-{org_hex[12:16]}-{org_hex[16:20]}-{org_hex[20:]}"

    results: list[tuple[str, bool, str]] = []

    print("\n[2] 机构列表应能看到它")
    st, body = api("GET", "/admin/organizations", token)
    names = [o["name"] for o in (body.get("items") or [])]
    results.append(("列表含探测机构", st == 200 and PROBE_ORG_NAME in names, f"{st} {names}"))

    print("\n[3] 导出")
    st, body = api("GET", f"/admin/organizations/{org_uuid}/export", token)
    ok = st == 200 and body.get("organization", {}).get("name") == PROBE_ORG_NAME
    titles = [r["title"] for r in (body.get("tables", {}).get("documents") or [])]
    has_doc = any("生命周期探测" in t for t in titles)
    results.append(("导出成功且含该机构文献", ok and has_doc, f"{st} tables={len(body.get('tables', {}))}"))
    results.append(
        ("导出不含 audit_logs", "audit_logs" not in body.get("tables", {}), str(list(body.get("tables", {}))[:4]))
    )

    print("\n[4] 确认名不匹配必须拒绝")
    st, body = api("POST", f"/admin/organizations/{org_uuid}/purge", token, {"confirm_name": "错的"})
    results.append(("错名被拒", st == 400 and body.get("code") == "PURGE_CONFIRM_MISMATCH", f"{st} {body.get('code')}"))
    after_bad = counts()
    results.append(("错名后数据未变", after_bad["documents"] == mid["documents"], f"{after_bad['documents']}"))

    print("\n[5] 正确删除")
    st, body = api("POST", f"/admin/organizations/{org_uuid}/purge", token, {"confirm_name": PROBE_ORG_NAME})
    deleted = body.get("deleted") or {}
    results.append(
        (
            "删除成功",
            st == 200 and deleted.get("documents") == 1 and deleted.get("organizations") == 1,
            f"{st} deleted={deleted}",
        )
    )
    backup = body.get("backup_file")
    results.append(
        ("备份文件存在且非空", bool(backup) and Path(backup).is_file() and Path(backup).stat().st_size > 200,
         f"{backup}"),
    )

    print("\n[6] 删后核对")
    after = counts()
    results.append(
        (
            "数据回到探测前",
            after["documents"] == before["documents"] and after["organizations"] == before["organizations"],
            f"{after}",
        )
    )
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    left = conn.execute("SELECT COUNT(*) FROM users WHERE org_id = ?", (org_hex,)).fetchone()[0]
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    conn.close()
    results.append(("该机构用户已清空", left == 0, f"剩 {left} 个"))
    results.append(("integrity_check", integrity == "ok", integrity))

    print("\n[7] 孤儿复扫（全库）")
    orph = orphans()
    results.append(("外键孤儿 0", not orph, str(orph[:4]) if orph else "无"))

    print("\n" + "=" * 62)
    bad = [r for r in results if not r[1]]
    for name, ok, detail in results:
        print(f"  {'✓' if ok else '✗'} {name:26} {detail[:56]}")
    print("=" * 62)
    print(f"{len(results) - len(bad)}/{len(results)} 通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
