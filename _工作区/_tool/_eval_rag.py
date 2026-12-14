# -*- coding: utf-8 -*-
"""RAG 检索质量评测（A2 · 2026-11-27）。

## 为什么要这个东西

现在没人能回答这个问题：「上次改的检索，效果是变好了还是变差了？」
只能回答"感觉好一点"。这个脚本把"感觉"变成数字。

## 测的是什么

**文档级召回**：给定一条查询，目标文献有没有进入 top-k。
不是测"chunk 找得准不准"，因为用户最终看到的是"哪几篇文献"。

三个指标：
- `recall@5` / `recall@10`：gold 文献是否出现在前 5 / 前 10 个结果（按文献去重后）
- `MRR`：第一个 gold 文献排名的倒数（1.0 = 永远排第一）

为什么用 recall 不用 precision：这个场景下**漏掉好文献比多给两篇严重**。
用户会自己翻前几条，但不会去翻第 3 页。

## 两个集合，各测一件事

| 集合 | 条数 | 查询从哪来 | 测什么 | 预期 |
|---|---|---|---|---|
| `synthetic` | 195 | 从文献标题抽实词，**与文献同语言** | 基础召回（回归基线） | 高 |
| `real` | 10 | 真实历史提问，**中文问、答案多在英文文献** | 跨语言现实 | 低 |

**合成集分数高是设计使然**（查询词与原文同源），它的用途是「改了检索之后
这个数不能掉」，不是对外宣称能力。真正看能力看 real 集。

## 两种模式，能量化查询扩展的贡献

`--mode bare`     直接调 `rag.search_chunks`（无扩展）
`--mode expanded` 调 `query_expansion.search_with_expansion`（默认路径，词表扩展，不调 LLM）
`--mode both`     两种都跑并对比

**`expanded` 才是用户实际走的路径**（`/rag/search` 默认 allow_expansion=True）。
`bare` 是对照组，用来说明"扩展到底贡献了多少"。

## 用法

```bash
# 两个集合 × 两种模式，全跑（约 20 秒）
python _工作区/_tool/_eval_rag.py

# 只跑真实集（快，看的是能力不是基线）
python _工作区/_tool/_eval_rag.py --set real

# 只看失败案例（改检索时用）
python _工作区/_tool/_eval_rag.py --set real --show-misses
```

退出码：0 正常 / 1 有集合缺失 / 2 环境不通
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # _工作区/_tool
WORKSPACE = HERE.parent                          # _工作区
ROOT = WORKSPACE.parent                          # 仓库根
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

# 语料留在 `_工作区/eval/`（它和脚本是两类东西：脚本是工具、语料是数据），
# 所以这里不能再用 HERE / "eval"。
# 2026-12-13 从 `_工作区/_probe/` 移进 `_tool/` 时改的就是这一行 ——
# 原来 `HERE.parent` 正好是 `_工作区`，移一层后变成 `_tool` 的父级就不对了。
EVAL_DIR = WORKSPACE / "eval"

#: 评测用哪个账号的可见范围。选 member-a 因为它的数据集最完整
#: （197 篇文献 / 892 chunk）。换账号会改变可见文献集合，指标不可比。
EVAL_USER_EMAIL = "member-a@imut.edu.cn"


def load_set(name: str) -> list[dict]:
    path = EVAL_DIR / f"queries_{name}.jsonl"
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            items.append(json.loads(line))
    return items


def _norm_id(value) -> str:
    """把文档 id 规范化成「32 位无横线小写」。

    ## 为什么必须有这个函数

    SQLite 里 id 存的是 `CHAR(32)` 无横线形式（`397cd42e4bd4...`），
    而 SQLAlchemy 读出来是 `UUID`、`str()` 之后**带横线**（`397cd42e-4bd4-...`）。

    第一版评测没做归一化，直接拿 `str(hit.document.id)` 和 `gold_doc_id` 比，
    结果 195 条同语言查询全部报「未命中」—— **而实际检索的第一个结果就是目标文献**。

    这是个「假 0%」：看着像"检索完全不可用"，实际是我的比对方式错了。
    如果不 debug 就采信，会得出一条彻底错误的结论（甚至促使别人去"修"一个没坏的东西）。
    """
    if value is None:
        return ""
    raw = value.hex if hasattr(value, "hex") else str(value)
    return raw.replace("-", "").lower()


def _doc_ranking(hits, k: int) -> list[str]:
    """把 chunk 级结果按文献去重、保持首次出现顺序，截前 k 篇。

    为什么先按 chunk 排再按文献去重：用户看到的是"前 5 篇文献"，
    而同一篇文献可能命中 3 个 chunk。如果按 chunk 截断再映射，
    一篇文献占 3 个位置会让实际文献数不足 5 篇 —— 那和用户看到的不一致。
    """
    seen: list[str] = []
    for hit in hits:
        doc_id = _norm_id(hit.document.id)
        if doc_id not in seen:
            seen.append(doc_id)
        if len(seen) >= k:
            break
    return seen


def evaluate(items: list[dict], mode: str, *, db, user, show_misses: bool, allow_llm: bool = False) -> dict:
    from app.services import query_expansion, rag

    hits5 = 0
    hits10 = 0
    mrr_total = 0.0
    misses: list[dict] = []
    expanded_count = 0

    for item in items:
        query = item["query"]
        raw_gold = item["gold_docs"] if "gold_docs" in item else [item["gold_doc_id"]]
        gold = {_norm_id(g) for g in raw_gold}

        if mode == "bare":
            # 与 expanded 同口径（每篇最多 2 段），否则两组对比不公平
            hits = rag.search_chunks(db, user=user, query=query, limit=10, max_per_document=2)
            expansion = None
        else:
            hits, expansion = query_expansion.search_with_expansion(
                db,
                user=user,
                query=query,
                limit=10,
                allow_expansion=True,
                llm_client=None,
                # 默认 False（只走词表，快且可复现）；--llm 打开后走线上默认值
                allow_llm=allow_llm,
                # **与 `/rag/search` 同参数**（2026-12-13）。
                # 评测必须模拟真实用户看到的东西：检索页每篇最多 2 段，
                # 不去重的话评测量的就不是用户看到的结果。
                max_per_document=2,
            )
            if expansion is not None:
                expanded_count += 1

        ranking = _doc_ranking(hits, 10)
        # 命中判定：top-k 里出现了**任意一个** gold 文档就算这条命中
        # （真实集里一条查询往往有 2~3 篇都算对，只认第一篇会低估）
        rank = next((i + 1 for i, doc_id in enumerate(ranking) if doc_id in gold), None)

        if rank is not None:
            if rank <= 5:
                hits5 += 1
            hits10 += 1
            mrr_total += 1.0 / rank
        elif show_misses:
            misses.append(
                {
                    "query": query,
                    "gold_title": item.get("gold_title", "")[:60],
                    "got_titles": [
                        str(h.document.title)[:48] for h in hits[:3]
                    ],
                }
            )

    total = max(len(items), 1)
    return {
        "mode": mode,
        "n": len(items),
        "recall@5": hits5 / total,
        "recall@10": hits10 / total,
        "mrr": mrr_total / total,
        "expanded_queries": expanded_count,
        "misses": misses,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="RAG 检索质量评测")
    ap.add_argument(
        "--set",
        default="all",
        choices=["synthetic", "real", "colloquial", "all"],
        help="synthetic=同语言回归基线 / real=真实提问 / colloquial=口语化提问（A1 靶子）",
    )
    ap.add_argument("--mode", default="both", choices=["bare", "expanded", "both"])
    ap.add_argument("--show-misses", action="store_true", help="打印失败案例（改检索时用）")
    ap.add_argument(
        "--llm",
        action="store_true",
        help="开启大模型改写（deep_rewrite=true，线上默认值）。不加则只走词表扩展",
    )
    args = ap.parse_args()

    # ---- 环境 ----
    try:
        from app.core.config import get_settings
        from app.db.session import SessionLocal
        from app.models.user import User
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 无法导入后端模块：{type(exc).__name__}: {exc}")
        print("  检查：是否在项目根目录运行、后端依赖是否装好")
        return 2

    # ---- 前置检查：`backend/.env` 必须存在 ----
    #
    # 2026-12-13 在**交付包里**实测踩到：包不带 `.env`（含真实 Key，故意排除），
    # 于是 `DATABASE_URL` 回退到默认的 PostgreSQL，`db.query(...)` 挂在
    # `psycopg.errors.ConnectionTimeout` 上 —— 报错是「连接超时」，
    # 完全指不到「缺一个 .env 文件」这个真正原因。
    #
    # 这条检查把 10 秒的误诊变成一行明确指令。
    # （收件人跑过 `start-demo.bat` 就会有 .env —— 它会自动从 .env.example 生成。）
    env_file = BACKEND / ".env"
    if not env_file.exists():
        print("✗ 缺少 backend/.env —— 数据库连接串没有来源，会回退到默认 PostgreSQL 并超时")
        print(f"  当前应存在：{env_file}")
        print("  两种修法（任选）：")
        print("    ① 双击根目录 start-demo.bat（首次运行会自动从 .env.example 生成）")
        print("    ② 手工：cp backend/.env.example backend/.env")
        return 2

    settings = get_settings()
    db = SessionLocal()
    user = db.query(User).filter(User.email == EVAL_USER_EMAIL).one_or_none()
    if user is None:
        print(f"✗ 评测账号不存在：{EVAL_USER_EMAIL}")
        print("  这个账号的可见范围决定了评测口径，换账号指标不可比")
        return 2
    print(f"评测账号：{user.email}   数据库：{settings.database_url.split('///')[-1]}")

    sets = ["synthetic", "real", "colloquial"] if args.set == "all" else [args.set]
    modes = ["bare", "expanded"] if args.mode == "both" else [args.mode]

    missing = [name for name in sets if not load_set(name)]
    if missing:
        print(f"\n✗ 缺少查询集：{', '.join(missing)}")
        print(f"  合成集生成：python _工作区/_tool/_gen_eval_queries.py")
        print(f"  真实集位置：{EVAL_DIR / 'queries_real.jsonl'}")
        db.close()
        return 1

    results: dict[tuple[str, str], dict] = {}
    for name in sets:
        items = load_set(name)
        label = {
            "synthetic": "合成集（同语言，回归基线）",
            "real": "真实集（中文问→英文文献）",
            "colloquial": "口语化集（人话→术语，A1 靶子）",
        }[name]
        print(f"\n{'=' * 76}")
        print(f"{label}   {len(items)} 条")
        print("=" * 76)
        for mode in modes:
            r = evaluate(
                items, mode, db=db, user=user, show_misses=args.show_misses, allow_llm=args.llm
            )
            results[(name, mode)] = r
            tag = (
                "裸检索（无扩展）"
                if mode == "bare"
                else ("带扩展+LLM改写" if args.llm else "带扩展（仅词表）")
            )
            print(
                f"  {tag:16s}  recall@5={r['recall@5']:6.1%}   "
                f"recall@10={r['recall@10']:6.1%}   MRR={r['mrr']:.3f}"
                + (f"   [扩展触发 {r['expanded_queries']}/{r['n']}]" if mode == "expanded" else "")
            )

        if args.show_misses:
            for mode in modes:
                r = results[(name, mode)]
                if not r["misses"]:
                    continue
                print(f"\n  --- {mode} 未命中 {len(r['misses'])} 条 ---")
                for m in r["misses"][:8]:
                    print(f"    查询：{m['query'][:56]}")
                    print(f"    目标：{m['gold_title']}")
                    if m["got_titles"]:
                        print(f"    实得：{', '.join(m['got_titles'][:2])}")
                    print()

    # ---- 扩展带来的提升（有对照才有结论）----
    if len(modes) == 2:
        print(f"\n{'=' * 76}")
        print("查询扩展的贡献（bare → expanded）")
        print("=" * 76)
        for name in sets:
            b = results[(name, "bare")]
            e = results[(name, "expanded")]
            d5 = e["recall@5"] - b["recall@5"]
            d10 = e["recall@10"] - b["recall@10"]
            label = {"synthetic": "合成集", "real": "真实集", "colloquial": "口语化集"}[name]
            arrow = "↑" if d5 > 0 else ("↓" if d5 < 0 else "=")
            print(
                f"  {label}  recall@5 {b['recall@5']:6.1%} → {e['recall@5']:6.1%} "
                f"({arrow}{abs(d5):+.1%})   recall@10 {b['recall@10']:6.1%} → {e['recall@10']:6.1%} "
                f"({d10:+.1%})"
            )

    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
