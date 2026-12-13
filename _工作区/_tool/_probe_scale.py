"""量「数据量涨上去之后哪些接口会变慢」。

## 为什么要这一份

2026-12-08 实测：本地演示库（199 篇）下，全部 21 个页面的数据等待都在
50–110ms，只有 /domain 是 300ms。按「>200ms 才值得做骨架屏」的业界阈值，
**一页都不该做**。

但演示库只有 199 篇文献。真实用户的库可能是几千篇。所以真正该问的不是
「现在多慢」，而是「哪个接口会随数据量线性变慢」—— 那种接口现在 50ms、
两年后 800ms，而骨架屏是给那时的。

## 口径

拿**演示库的副本**（不动原库），把 documents 用 SQL 复制到 N 篇，
然后测同一批接口。**只复制不新增内容**：文件名与 title 加前缀便于识别清理。

关键：`document_chunks` 也要按比例放大吗？不。分块是 1 篇约 4.5 块，
但复制分块会让 FTS/检索耗时暴涨且不真实（真实用户的文献内容各不相同）。
所以只放 documents 行 —— 这测的是「列表/统计类查询的索引效率」，
正是骨架屏相关的那些页面依赖的东西。
"""
from __future__ import annotations

import io
import shutil
import sqlite3
import statistics
import time
from pathlib import Path

import httpx

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
SRC = ROOT / "data" / "scia_demo.sqlite3"
WORK = ROOT / "data" / "_perf_probe.sqlite3"
BASE = "http://127.0.0.1:8000/api/v1"

TOKEN = ""


def login() -> str:
    c = httpx.Client(trust_env=False, timeout=30)
    r = c.post(f"{BASE}/auth/login", json={"email": "member-a@imut.edu.cn", "password": "Scia-A-2026"})
    r.raise_for_status()
    return r.json()["access_token"]


# 只测骨架屏关心的「列表/统计类」接口
CASES = [
    ("文献库首页列表", "GET", "/library/documents?page=1&page_size=6", None),
    ("文献库统计", "GET", "/library/documents/stats", None),
    ("文献库全量(100条)", "GET", "/library/documents?page=1&page_size=100", None),
    ("文献库搜索", "GET", "/library/documents?page=1&page_size=6&keyword=audit", None),
    ("工作台概览(导师)", "GET", "/admin/mentor/overview", None),
    ("选题列表", "GET", "/topics/plans?page=1&page_size=10", None),
    ("检索历史", "GET", "/search/runs?page=1&page_size=10", None),
    ("综述列表", "GET", "/reviews?page=1&page_size=10", None),
    ("简报列表", "GET", "/briefs?page=1&page_size=10", None),
    ("成果看板", "GET", "/achievements/board", None),
    ("图库列表", "GET", "/figures?page=1&page_size=20", None),
    ("领域参数表", "GET", "/domain/parameters/quality", None),
    ("全局搜索", "GET", "/global-search?q=audit&limit=20", None),
]


def measure(client: httpx.Client, path: str, method: str = "GET", n: int = 5) -> dict:
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        r = client.request(method, f"{BASE}{path}", headers={"Authorization": f"Bearer {TOKEN}"})
        ts.append((time.perf_counter() - t0) * 1000)
        if r.status_code >= 400:
            # 4xx 不是「慢」，是「测错了对象或没权限」。返回 nan 会让它在倍数表里
            # 显示成 `×nan`，一眼扫过去容易当成"没问题"（2026-12-13 实测两条 404 就是这样）。
            return {"status": r.status_code, "median": float("nan"), "error": True}
    return {"status": 200, "median": round(statistics.median(ts), 1), "min": round(min(ts), 1)}


def grow_documents(target: int) -> int:
    """把 documents 复制到 target 篇。返回实际篇数。"""
    conn = sqlite3.connect(WORK)
    have = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if have >= target:
        conn.close()
        return have
    cols = [r[1] for r in conn.execute("PRAGMA table_info(documents)")]

    # `uq_documents_owner_dedup` 是 (owner_id, dedup_key) 唯一索引，直接复制必撞。
    # 所以显式给三列换值：id 用 uuid4（SQLite 存 32 位 hex）、dedup_key 加后缀、
    # title / title_key 加前缀（便于清理，也让「按标题搜索」不至于全命中）。
    # `file_key` 置 NULL：多行指向同一文件会让「文件真实存在」的断言失去意义。
    def expr(col: str, tag: str) -> str:
        if col == "id":
            return f"lower(hex(randomblob(16)))"
        if col == "dedup_key":
            return f"dedup_key || '-{tag}'"
        if col == "title_key":
            return f"title_key || '-{tag}'"
        if col == "title":
            return f"'【压测{tag}】' || title"
        if col == "file_key":
            return "NULL"
        if col in ("doi", "url", "file_sha256", "file_name"):
            return "NULL"
        return col

    while have < target:
        batch = min(have, target - have)
        tag = str(have)
        select_sql = ", ".join(expr(c, "''||''") if False else expr(c, tag) for c in cols)
        conn.execute(
            f"""
            INSERT INTO documents ({", ".join(cols)})
            SELECT {select_sql} FROM documents
            WHERE dedup_key NOT LIKE '%-%' OR dedup_key NOT LIKE '%--%'
            LIMIT ?
            """,
            (batch,),
        )
        conn.commit()
        have = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    conn.close()
    return have


if __name__ == "__main__":
    print("== 准备副本 ==")
    shutil.copy(SRC, WORK)
    TOKEN = login()
    client = httpx.Client(trust_env=False, timeout=60)

    conn = sqlite3.connect(WORK)
    print("副本篇数:", conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0])
    conn.close()

    # 基线篇数**自动读**，不写死。M1 换库后从 199 变成 337，
    # 写死的话这一行会打印出错误的规模，人看到会以为脚本没生效。
    _conn = sqlite3.connect(f"file:{WORK}?mode=ro", uri=True)
    baseline_n = _conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    _conn.close()
    print(f"\n== {baseline_n} 篇（= 当前演示库规模）==")
    base = {}
    for name, method, path, _ in CASES:
        r = measure(client, path, method)
        base[name] = r
        print(f"  {name:18} {r['median']:>7} ms  (status {r['status']})")

    # 2000 是 M4 的目标规模；20000 是"再涨一个数量级还撑不撑得住"的余量。
    # 若基线已超过某档，grow_documents 会直接返回（不多复制），那档的数字等于基线，无意义。
    for target in (2000, 20000):
        if target <= baseline_n:
            print(f"\n== 跳过 {target} 篇（基线 {baseline_n} 已达到）==")
            continue
        print(f"\n== 放大到 {target} 篇（基线 {baseline_n}）==")
        n = grow_documents(target)
        print(f"  实际篇数 {n}")
        for name, method, path, _ in CASES:
            r = measure(client, path, method)
            b = base[name]["median"]
            ratio = r["median"] / b if b and b == b and b > 0 else float("nan")
            flag = "  <<< 放大 5x 以上" if ratio > 5 else ""
            print(f"  {name:18} {r['median']:>7} ms  (×{ratio:.1f}){flag}")

    client.close()
    print(f"\n副本保留在 {WORK}（测完手动删）")
