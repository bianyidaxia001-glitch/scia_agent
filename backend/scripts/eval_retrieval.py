"""检索效果评测（知识库 v1 的度量口径）。

## 为什么要有这个脚本

「知识库做好了」这句话在验收时没有意义 —— 只有「同一批查询，Hit@8 从 X 到 Y」才有。
本脚本固定 20 条查询（`eval_queries.json`）与判定规则，任何一次检索改动都能立刻复算，
用来回答三个问题：

1. **搜得到吗** —— Hit@8：期望文献是否出现在前 8 条命中里。
2. **排得准吗** —— MRR：期望文献第一次出现的位置倒数的均值（只看前 10）。
3. **能溯源吗** —— 溯源率：返回的片段里带合法 `char_start/char_end` 锚点的比例。

## 查询集怎么来的

| 类型 | 条数 | 构造方式 | 期望 |
|---|---|---|---|
| `title` | 10 | 直接用文献标题（英文）作查询 | 该文献进前 8 |
| `topic` | 10 | 中文主题词组（模拟真实提问） | 指定文献集中任一进前 8 |

`title` 测的是召回上限，`topic` 测的是真实使用场景。分开报数，避免拿标题查询的高分掩盖
中文提问的低分（这正是历史教训：整条标题查询 95%，中文提问一开始是 0 段）。

## 用的是哪条链路

走 `query_expansion.search_with_expansion()` —— 与 `/api/v1/rag/search` 用户实际点的是同一条路，
包含领域词表的跨语言扩展。**不传 llm_client**，保证纯离线、可重复、不烧 token。
（若将来接入 LLM 改写，这里要显式加参数，否则基线与线上会不一致。）

## 用法

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe scripts/eval_retrieval.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe scripts/eval_retrieval.py --json out.json
```

退出码：0 = 跑完（不看指标好坏）；1 = 环境/数据问题。指标本身不设阈值 ——
基线的作用是「下次比这次」，写死阈值只会逼人调参而不改效果。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.db.session import SessionLocal  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import query_expansion  # noqa: E402

QUERIES = Path(__file__).resolve().parent / "eval_queries.json"
EVAL_EMAIL = "member-a@imut.edu.cn"  # 演示库里数据最全的账号，保证可见范围覆盖 198 篇
TOP_K = 10
HIT_AT = 8


def load_queries() -> list[dict]:
    return json.loads(QUERIES.read_text(encoding="utf-8"))


def _norm_id(value: object) -> str:
    """UUID 归一化。

    SQLite 里 `sa.Uuid` 存的是**无连字符的 32 位 hex**，而模型实例返回带连字符的
    `UUID`。直接用 `str()` 比较会永远不等 —— 第一版就是这么写的，
    20 条查询全部 0 命中，但 Top1 标题肉眼全对。比较前一律转成 hex。
    """
    return str(value).replace("-", "").lower()


def evaluate_one(
    db,
    user,
    item: dict,
    *,
    allow_expansion: bool = True,
    allow_graph: bool = True,
) -> dict:
    hits, expansion = query_expansion.search_with_expansion(
        db, user=user, query=item["query"], limit=TOP_K,
        # 与 /api/v1/rag/search 完全一致：只走领域词表，不调大模型改写。
        # 不传这个参数时默认会用真实模型改写未覆盖的中文查询 —— 那样测出来的数字
        # 既不确定（模型每次给的关键词可能不同），也测不到线上真实行为。
        allow_llm=False,
        # 下面两个只用于消融对照（分离各级扩展的贡献）；线上两者都开。
        allow_expansion=allow_expansion,
        allow_graph=allow_graph,
    )
    expected = {_norm_id(x) for x in item["expected"]}
    rank = next(
        (i + 1 for i, h in enumerate(hits) if _norm_id(h.document.id) in expected), 0
    )

    anchored = sum(
        1 for h in hits
        if h.chunk.char_end is not None and h.chunk.char_start is not None
        and h.chunk.char_end > h.chunk.char_start >= 0
    )
    return {
        "n": item["n"],
        "kind": item["kind"],
        "query": item["query"],
        "rank": rank,
        "hit8": rank != 0 and rank <= HIT_AT,
        "rr": round(1.0 / rank, 4) if rank else 0.0,
        "hits": len(hits),
        "anchored": anchored,
        "expansion_mode": getattr(expansion, "mode", "none"),
        "top1": (hits[0].document.title[:48] if hits else ""),
    }


def summarize(rows: list[dict]) -> dict:
    def agg(subset: list[dict]) -> dict:
        n = len(subset) or 1
        hits = sum(1 for r in subset if r["hit8"])
        anchored = sum(r["anchored"] for r in subset)
        returned = sum(r["hits"] for r in subset)
        return {
            "count": len(subset),
            "hit8": hits,
            "hit8_rate": round(hits / n, 4),
            "mrr": round(sum(r["rr"] for r in subset) / n, 4),
            "trace_rate": round(anchored / returned, 4) if returned else 0.0,
        }

    return {
        "all": agg(rows),
        "title": agg([r for r in rows if r["kind"] == "title"]),
        "topic": agg([r for r in rows if r["kind"] == "topic"]),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="知识库检索效果评测")
    ap.add_argument("--json", help="结果另存为 JSON（默认只打印）")
    ap.add_argument(
        "--no-expansion",
        action="store_true",
        help="消融对照：完全不扩展，只用原查询（用于说明扩展带来的增量）",
    )
    ap.add_argument(
        "--no-graph",
        action="store_true",
        help="消融对照：只用领域词表、不用图谱实体扩展",
    )
    args = ap.parse_args()

    items = load_queries()
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == EVAL_EMAIL).one_or_none()
        if user is None:
            print(f"✗ 演示库里找不到 {EVAL_EMAIL}，先跑 start-demo 或 seed 脚本")
            return 1

        rows = [
            evaluate_one(
                db,
                user,
                item,
                allow_expansion=not args.no_expansion,
                allow_graph=not args.no_graph,
            )
            for item in items
        ]
    finally:
        db.close()

    print(f"{'#':>3} {'类型':<6}{'名次':>4}  {'查询':<52}{'Top1':<50}")
    print("-" * 118)
    for r in rows:
        rank = str(r["rank"]) if r["rank"] else "—"
        print(f"{r['n']:>3} {r['kind']:<6}{rank:>4}  {r['query'][:50]:<52}{r['top1']:<50}")

    s = summarize(rows)
    print("\n" + "=" * 60)
    for label, key in (("全部 20 条", "all"), ("标题查询 10 条", "title"), ("中文主题查询 10 条", "topic")):
        a = s[key]
        print(f"{label:<14} Hit@8 {a['hit8']}/{a['count']} = {a['hit8_rate']:.1%}"
              f"   MRR {a['mrr']:.3f}   溯源率 {a['trace_rate']:.1%}")
    print("=" * 60)

    if args.json:
        payload = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "db": "data/scia_demo.sqlite3",
            "pipeline": (
                f"search_with_expansion(allow_expansion={not args.no_expansion}, "
                f"allow_graph={not args.no_graph}, llm=None)"
            ),
            "metrics": s,
            "rows": rows,
        }
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"结果已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
