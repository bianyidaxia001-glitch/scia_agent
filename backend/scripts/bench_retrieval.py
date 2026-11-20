"""检索性能基线（知识库页实际使用路径的耗时）。

## 量什么

1. **单次检索**：`POST /api/v1/rag/search`（20 条固定查询 × 3 轮），给 p50 / p95 / max。
2. **一次页面操作**：知识库页按一个查询会并发打两个接口（检索 + 图谱实体），
   用户感知的是这两者都回来的时间 —— 单独量检索会低估。

## 为什么要固定查询集

用随机查询量的数没法对比。这里直接复用 `eval_queries.json`（评测用的同一批 20 条），
改完检索逻辑后「变快还是变慢」与「变准还是变差」用的是同一批输入。

## 用法

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe scripts/bench_retrieval.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe scripts/bench_retrieval.py --rounds 5
```
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

BASE_URL = "http://127.0.0.1:8000"
EMAIL, PASSWORD = "member-a@imut.edu.cn", "Scia-A-2026"
QUERIES = Path(__file__).resolve().parent / "eval_queries.json"


def pct(values: list[float], ratio: float) -> float:
    """分位数（用最近秩法，不插值：样本少时插值会给出不存在的"平均情况"）。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(ratio * (len(ordered) - 1))))
    return ordered[index]


def main() -> int:
    ap = argparse.ArgumentParser(description="检索性能基线")
    ap.add_argument("--rounds", type=int, default=3)
    args = ap.parse_args()

    queries = [item["query"] for item in json.loads(QUERIES.read_text(encoding="utf-8"))]

    with httpx.Client(base_url=BASE_URL, trust_env=False, timeout=120) as client:
        token = client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
            "access_token"
        ]
        headers = {"Authorization": f"Bearer {token}"}

        search_ms: list[float] = []
        per_query: dict[str, list[float]] = {}
        page_ms: list[float] = []
        empty_hits = 0

        for _ in range(args.rounds):
            for query in queries:
                started = time.perf_counter()
                resp = client.post(
                    "/api/v1/rag/search", headers=headers, json={"query": query, "limit": 10}
                )
                cost = (time.perf_counter() - started) * 1000
                search_ms.append(cost)
                per_query.setdefault(query, []).append(cost)
                if resp.status_code == 200 and not resp.json()["items"]:
                    empty_hits += 1

                # 页面一次操作：检索与实体查询并发，取两者都完成的时刻
                started = time.perf_counter()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [
                        pool.submit(
                            client.post,
                            "/api/v1/rag/search",
                            headers=headers,
                            json={"query": query, "limit": 10},
                        ),
                        pool.submit(
                            client.get,
                            "/api/v1/domain/graph/entities",
                            headers=headers,
                            params={"keyword": query.split()[0], "limit": 20},
                        ),
                    ]
                    for future in futures:
                        future.result()
                page_ms.append((time.perf_counter() - started) * 1000)

    total = len(search_ms)
    print(f"查询 {len(queries)} 条 × {args.rounds} 轮 = {total} 次\n")
    print(f"{'指标':<12}{'单次检索':>12}{'页面一次操作':>16}")
    print("-" * 42)
    for label, ratio in (("p50", 0.5), ("p95", 0.95), ("max", 1.0)):
        print(f"{label:<12}{pct(search_ms, ratio):>10.0f}ms{pct(page_ms, ratio):>14.0f}ms")
    print(f"{'均值':<12}{statistics.mean(search_ms):>10.0f}ms{statistics.mean(page_ms):>14.0f}ms")
    print(f"\n空结果次数：{empty_hits}/{total}（衡量这批查询在当前库里还能不能搜到）")

    slowest = sorted(per_query.items(), key=lambda kv: -max(kv[1]))[:5]
    print("\n最慢的 5 条查询（max）：")
    for query, costs in slowest:
        print(f"  {max(costs):>6.0f}ms  {query[:44]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
