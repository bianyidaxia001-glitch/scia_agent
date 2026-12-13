"""把抓好的 JSON 语料灌进演示库（走 HTTP API，不直接写数据库）。

## 为什么走 API 而不是直接 INSERT

`POST /library/documents/import` 里有一整套业务逻辑，直接写库全都要自己重写一遍：
去重（`build_dedup_key` + 跨用户疑似重复检测）、`tags_text` / `authors_text` 派生列、
`ensure_chunks`（**不建分块这批文献在检索里等于不存在**）、审计日志。

## 三个阶段（可分别执行，中断可续）

    # 1) 建研究方向（幂等：同名已存在则复用）
    ... _import_finance_corpus.py projects
    # 2) 导入文献 + 回填 subject（按方向分批，每批 ≤200）
    ... _import_finance_corpus.py import
    # 3) 删掉非财经方向的旧文献（材料科学 / 增材制造 / 医学）
    ... _import_finance_corpus.py purge --confirm

## 注意

- `--dry-run` 默认开启：不加 `--execute` 只打印将要做什么
- 导入接口**不会**设置 `subject`，只认 `project_id`。所以导入后必须单独回填
  `subject` / `subject_source`，否则按学科筛选会空
- 每篇之间 sleep 0.05s：`ensure_chunks` 是同步的，230 篇一把梭会把 CPU 打满
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
CORPUS = ROOT / "_工作区" / "_corpus" / "finance_corpus.json"
DB = ROOT / "data" / "scia_demo.sqlite3"

BASE = "http://127.0.0.1:8000/api/v1"
ADMIN = ("admin@imut.edu.cn", "Scia2026demo")

#: 与 `PLAN` 一一对应。demo 用「方向名 · 二级说明」的写法，与现有两条方向风格一致。
PROJECT_DESC = {
    "会计": "财务会计 / 管理会计 / 财务管理",
    "审计": "审计质量 / 内部控制 / 审计报告",
    "金融": "资产定价 / 公司金融 / 资本市场",
    "财政税收": "税收政策 / 财政分权 / 税负",
    "统计学": "计量方法 / 经济统计",
    "数字经济": "数字创新 / 平台经济 / IS 管理",
}


def call(method: str, path: str, token: str | None = None, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    # 中文 query 参数必须转义：http.client 的 putrequest() 会 encode('ascii')，
    # 直接把 `?subject=会计` 塞进 URL 会抛 UnicodeEncodeError（2026-12-12 踩过）。
    # 只转义非 ASCII 部分，避免把已有的 %XX 二次编码。
    safe_path = urllib.parse.quote(path, safe="/?=&%")
    req = urllib.request.Request(
        BASE + safe_path,
        data=data,
        method=method,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    try:
        with _OPENER.open(req, timeout=180) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"{method} {path} → {exc.code} {detail}") from exc


def login() -> str:
    r = call("POST", "/auth/login", body={"email": ADMIN[0], "password": ADMIN[1]})
    return r["access_token"]


# ---------------------------------------------------------------- 阶段 1


def ensure_projects(token: str, exercise: bool) -> dict[str, str]:
    """返回 {方向名: project_id}。同名已存在就复用（幂等）。"""
    if not exercise:
        # dry-run 不能调 GET /library/projects —— 它要鉴权，而 dry-run 时没登录
        # （2026-12-12 踩过：dry-run 直接 401 崩掉，看起来像脚本坏了）
        for name in PROJECT_DESC:
            print(f"  [dry-run] 将确保方向存在：{name}（{PROJECT_DESC[name]}）")
        return {}

    existing = {p["name"]: p["id"] for p in call("GET", "/library/projects", token)["items"]}
    out: dict[str, str] = {}
    for name in PROJECT_DESC:
        if name in existing:
            out[name] = existing[name]
            print(f"  复用已有方向：{name}")
            continue
        created = call(
            "POST", "/library/projects", token,
            {"name": name, "subject": name, "description": PROJECT_DESC[name]},
        )
        out[name] = created["id"]
        print(f"  已新建方向：{name} → {created['id'][:8]}")
    return out


# ---------------------------------------------------------------- 阶段 2


def import_direction(
    token: str, name: str, project_id: str, items: list[dict], exercise: bool
) -> int:
    payload_items = [
        {
            "title": it["title"],
            "authors": it["authors"],
            "year": it["year"],
            "venue": it["venue"],
            "doi": it["doi"],
            "abstract": it["abstract"],
            "keywords": it["keywords"],
            "url": it["url"],
        }
        for it in items
    ]
    if not exercise:
        print(f"  [dry-run] 将导入 {name}：{len(payload_items)} 篇 → 方向 {project_id[:8]}")
        return 0

    total = 0
    # 接口限 200 条/次；230 篇按方向拆开本来就小于 200，这里兜一层
    for i in range(0, len(payload_items), 200):
        batch = payload_items[i : i + 200]
        result = call(
            "POST", "/library/documents/import", token,
            {
                "source_type": "manual",
                "items": batch,
                # 枚举只有 private / team / public（models/document.py:50）。
                # 演示库用 team：同组可见、对外不可见。
                # 2026-12-12 踩过：写成 "shared" → 422 VALIDATION_ERROR
                "visibility": "team",
                "tags": [name],
                "project_id": project_id,
            },
        )
        created = len(result.get("created") or [])
        dups = len(result.get("duplicates") or [])
        total += created
        print(f"  {name} 第 {i // 200 + 1} 批：新增 {created}，跳过重复 {dups}")
        time.sleep(0.5)
    return total


def backfill_subject(token: str, mapping: dict[str, str], exercise: bool) -> None:
    """导入接口不设 subject，这里按 project_id 回填。

    用 SQL 直改而不走 API：`PATCH /documents/{id}` 没有 subject 字段
    （前端也没有"改学科"的入口），而 subject 是 M1 的核心产物。
    `subject_source='declared'` 表示"人定的"，与 LLM 判定（`llm`）区分开。
    """
    if not exercise:
        print("  [dry-run] 将把各方向文献的 subject 回填为方向名")
        return
    conn = sqlite3.connect(DB)
    try:
        for name, pid in mapping.items():
            # project_id 在库里存的是无连字符 hex
            pid_hex = pid.replace("-", "")
            cur = conn.execute(
                "update documents set subject=?, subject_source='declared', "
                "subject_confidence=1.0 where project_id=?",
                (name, pid_hex),
            )
            print(f"  {name}: 回填 subject {cur.rowcount} 篇")
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------- 阶段 3


def purge_non_finance(exercise: bool) -> None:
    """删掉材料科学 / 增材制造 / 医学的旧文献。

    走 `DELETE /library/documents/{id}` 而不是 SQL DELETE —— 后者会留下孤儿：
    分块、工艺参数、缺陷标注、笔记、附件、磁盘文件、pdf-images 目录
    （`library.delete_document` 里有完整清单，注释写明"SQLite 默认
    PRAGMA foreign_keys=OFF，级联实际不生效"）。
    """
    conn = sqlite3.connect(DB)
    try:
        rows = conn.execute(
            "select id, title, subject from documents "
            "where subject in ('材料科学','增材制造','医学') order by subject, title"
        ).fetchall()
    finally:
        conn.close()

    print(f"  待删 {len(rows)} 篇：")
    by_subject: dict[str, int] = {}
    for _, _, subj in rows:
        by_subject[subj or "?"] = by_subject.get(subj or "?", 0) + 1
    for s, n in by_subject.items():
        print(f"    {s}: {n}")

    if not exercise:
        print("  [dry-run] 未删除。加 --execute 才真删")
        return

    token = login()
    ok = failed = 0
    for i, (doc_id, title, _) in enumerate(rows, 1):
        # 库里存无连字符 hex，API 要标准 UUID 字符串
        uid = f"{doc_id[0:8]}-{doc_id[8:12]}-{doc_id[12:16]}-{doc_id[16:20]}-{doc_id[20:]}"
        try:
            call("DELETE", f"/library/documents/{uid}", token)
            ok += 1
        except RuntimeError as exc:
            failed += 1
            print(f"    ✗ {title[:40]}: {str(exc)[:120]}")
        if i % 20 == 0:
            print(f"    进度 {i}/{len(rows)}（成功 {ok} / 失败 {failed}）")


# ---------------------------------------------------------------- main


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["projects", "import", "purge", "all"])
    ap.add_argument("--execute", action="store_true", help="真正执行（默认只 dry-run）")
    ap.add_argument("--confirm", action="store_true", help="purge 必须显式确认")
    args = ap.parse_args(argv)

    if not CORPUS.is_file():
        print(f"语料文件不存在：{CORPUS}\n先跑 _fetch_finance_corpus.py")
        return 1
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    directions = corpus["directions"]

    print("=" * 70)
    print(f"语料：{sum(d['count'] for d in directions.values())} 篇 / {len(directions)} 个方向")
    print(f"模式：{'执行' if args.execute else 'dry-run（加 --execute 才真改）'}")
    print("=" * 70)

    if args.stage == "purge" and args.execute and not args.confirm:
        print("purge 会删 95 篇文献，必须加 --confirm 才执行")
        return 2

    token = login() if args.execute else ""
    mapping: dict[str, str] = {}

    if args.stage in ("projects", "import", "all"):
        print("\n[1] 研究方向")
        mapping = ensure_projects(token, args.execute)

    if args.stage in ("import", "all"):
        print("\n[2] 导入文献")
        if args.execute and len(mapping) != len(PROJECT_DESC):
            print(f"方向没建全（{len(mapping)}/{len(PROJECT_DESC)}），先跑 projects")
            return 3
        grand = 0
        for name, info in directions.items():
            pid = mapping.get(name, "")
            if args.execute and not pid:
                print(f"  跳过 {name}：没有 project_id")
                continue
            grand += import_direction(token, name, pid, info["items"], args.execute)
        print(f"  合计新增 {grand} 篇" if args.execute else "  （dry-run）")

        print("\n[3] 回填 subject")
        backfill_subject(token, mapping, args.execute)

    if args.stage in ("purge", "all"):
        print("\n[4] 删除非财经方向")
        purge_non_finance(args.execute and args.confirm)

    print("\n完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
