# -*- coding: utf-8 -*-
"""生成中文查询评测集：真实集 + 口语化集（M4，2026-12-13）。

## 为什么要重写，而不是修旧的

旧的两份是**手写 gold_doc_id**（增材制造语料）。M1 换库后它们全部指向不存在的文档，
评测算出 recall = 0 —— 那不是"检索坏了"，是**标答丢了**。
`docs/eval.md` 里那句「本节数字不可复跑」记的就是这件事。

修旧集的唯一办法是逐条重新对 id，而下次换库又会全部失效。
所以改成：**gold 由「主题正则」定义，脚本运行时从库里的标题现查**。
换库后重跑一次就得到新的标答，不用人工对 id。

## 这个集合测什么

| 集合 | 形态 | 测什么 | 预期 |
|---|---|---|---|
| `real` | 中文提问、术语准确（研究生真会这么问） | **跨语言检索**：中文问 → 英文顶刊答 | 中（暴露真短板） |
| `colloquial` | 中文、口语化、不带术语 | 同上，但更接近"不懂行的人怎么问" | 低 |

**合成集（同语言）分数高是设计使然**，它只用来做回归基线。
真正看能力的是这两份 —— 财大研究生读的是英文顶刊，但问的时候用中文。

## gold 的判定规则（写在这里，别凭记忆）

1. 主题正则命中**标题**即算 gold（不含摘要，避免"顺带提了一句"的文献被判为标答）
2. 一个查询可以有多篇 gold，**任一命中即算答对**（同主题的代表作不止一篇）
3. 每组 gold 数量落在 1–6 篇之间。少于 1 说明正则写错了；多于 6 说明正则太宽
4. 正则写在 `GROUPS` 里，人工可读、可改

## 用法

    python _工作区/_tool/_gen_eval_zh.py            # 生成两份
    python _工作区/_tool/_gen_eval_zh.py --dry-run  # 只打印，不写文件
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # _工作区/_tool
WORKSPACE = HERE.parent                          # _工作区
ROOT = WORKSPACE.parent                          # 仓库根
DB = ROOT / "data" / "scia_demo.sqlite3"
OUT_DIR = WORKSPACE / "eval"

#: 主题 → 标题正则 + 该主题下的一组中文问法。
#:
#: 正则只匹**标题**：标题是作者自己写的主题概括，用它判"这篇是不是讲这个的"最稳。
#: 摘要里常出现"已有研究表明…"这类顺带提及，拿它判 gold 会把不相关的文献也算进来。
GROUPS: dict[str, dict] = {
    "audit-rotation": {
        "pattern": r"rotation",
        "queries": [
            "审计合伙人轮换有什么成本",
            "强制轮换审计合伙人会提高审计质量吗",
        ],
    },
    "audit-fee": {
        "pattern": r"audit fee|auditor fee|audit pricing",
        "queries": [
            "哪些因素会影响审计收费",
            "审计费用和审计质量是什么关系",
        ],
    },
    "audit-quality": {
        "pattern": r"audit quality|audit committee|auditor independence",
        "queries": [
            "审计委员会的特征怎么影响审计质量",
            "审计师的独立性受什么影响",
        ],
    },
    "internal-control": {
        "pattern": r"internal control",
        "queries": [
            "内部控制存在缺陷会导致财务报告舞弊吗",
            "内部控制薄弱的企业有什么特征",
        ],
    },
    "earnings-management": {
        "pattern": r"earnings management|earnings manipulation|real activities",
        "queries": [
            "企业怎么做盈余管理",
            "真实活动盈余管理和应计盈余管理有什么区别",
            "盈余管理的手段有哪些",
        ],
    },
    "tax-avoidance": {
        "pattern": r"tax avoid|tax aggress|tax shelter",
        "queries": [
            "机构投资者持股会促进企业避税吗",
            "企业避税的原因是什么",
        ],
    },
    "taxation": {
        "pattern": r"tax polic|tax reform|taxation and|tax structure",
        "queries": [
            "税收政策怎么影响企业决策",
            "税制改革对企业有什么影响",
        ],
    },
    "corporate-governance": {
        "pattern": r"corporate governance",
        "queries": [
            "公司治理结构怎么影响企业绩效",
            "股权结构对代理成本有什么影响",
        ],
    },
    "esg": {
        "pattern": r"\bESG\b|environmental, social|sustainable corporate",
        "queries": [
            "ESG 表现好的公司融资成本更低吗",
            "ESG 投资和公司可持续发展是什么关系",
        ],
    },
    "crash-risk": {
        "pattern": r"crash risk|stock price crash",
        "queries": [
            "股价崩盘风险受什么影响",
            "分析师跟踪会降低股价崩盘风险吗",
        ],
    },
    "bank": {
        "pattern": r"bank risk|banking|bank information|bank loan",
        "queries": [
            "银行的信息披露和风险承担有什么关系",
            "银行监管对风险有什么影响",
        ],
    },
    "digital": {
        "pattern": r"digital transform|digitali[sz]ation|digital technolog",
        "queries": [
            "数字化转型对企业绩效有什么影响",
            "绿色金融政策会推动企业数字化转型吗",
        ],
    },
    "supply-chain": {
        "pattern": r"supply chain",
        "queries": [
            "供应链金融怎么缓解企业融资约束",
            "供应链上的企业融资约束怎么传导",
        ],
    },
    "innovation": {
        "pattern": r"innovation (disclosur|strateg|performance|invest)|corporate innovation|innovation and",
        "queries": [
            "政府透明度对企业创新信息披露有什么影响",
            "什么因素会影响企业创新",
        ],
    },
    "fraud": {
        "pattern": r"financial fraud|fraud detection|misreport|misconduct",
        "queries": [
            "怎么识别企业财务舞弊",
            "企业造假有什么征兆",
        ],
    },
}

#: 口语化集：**故意不用术语**，模拟"不懂行的人怎么问"。
#: 这些是真实用户最常见的形态 —— 他们不会说"盈余管理"，会说"公司怎么美化的报表"。
COLLOQUIAL: dict[str, dict] = {
    "coll-earnings": {
        "pattern": r"earnings management|earnings manipulation",
        "queries": ["公司怎么把利润做好看"],
    },
    "coll-audit": {
        "pattern": r"audit quality|audit fee",
        "queries": ["怎么看审计报告靠不靠谱"],
    },
    "coll-fraud": {
        "pattern": r"financial fraud|fraud detection|misreport",
        "queries": ["公司做假账能提前看出来吗"],
    },
    "coll-tax": {
        "pattern": r"tax avoid|taxation",
        "queries": ["大公司怎么少交税"],
    },
    "coll-esg": {
        "pattern": r"\bESG\b|sustainable corporate",
        "queries": ["环保做得好的公司是不是更值钱"],
    },
    "coll-governance": {
        "pattern": r"corporate governance|board of directors",
        # 2026-12-18 修：脚本里写的是「需求方」（弄错了），jsonl 里一直是「老板」——
        # 脚本与数据不一致，重跑生成就会把这条查询悄悄换掉。以 jsonl 的「老板」为准。
        "queries": ["公司老板一个人说了算会有什么问题"],
    },
    "coll-crash": {
        "pattern": r"crash risk|stock price crash",
        "queries": ["股价突然暴跌是怎么回事"],
    },
    "coll-innovation": {
        "pattern": r"innovation (invest|performance|strateg)|corporate innovation",
        "queries": ["什么样的公司更愿意搞研发"],
    },
    "coll-digital": {
        "pattern": r"digital transform|digitali[sz]ation",
        "queries": ["企业搞数字化到底有没有用"],
    },
    "coll-supply": {
        "pattern": r"supply chain",
        "queries": ["上游供应商卡钱怎么办"],
    },
    # ---------------- 2026-12-18（R2）：10 → 30 条 ----------------
    #
    # 为什么补：原来只有 10 条，**单条波动 10 个百分点**（答对/答错一条就差 10%），
    # 60% 这个数字没法拿来判断「改词表有没有用」。补到 30 条后单条 ≈ 3.3%。
    #
    # 选材原则和上面 10 条一致：**故意不说术语**，模拟没入门的本科生/跨专业学生怎么问。
    # 每条都是「生活化问法 → 某个学术概念」，gold 仍由标题正则现查（不写死 id）。
    # gold 数量控制在 1–8 篇：1 篇的组（分红 / 举报）答错就是 0，是故意留的难组。
    "coll-audit-fee": {
        "pattern": r"audit fee|auditor fee|audit pricing",
        "queries": ["找会计师事务所查一次账要花多少钱"],
    },
    "coll-internal-control": {
        "pattern": r"internal control",
        "queries": ["公司内部管理乱七八糟是不是更容易出事"],
    },
    "coll-csr": {
        "pattern": r"corporate social responsibility|\bCSR\b|socially responsible",
        "queries": ["公司捐钱做慈善是真心的吗"],
    },
    "coll-green-finance": {
        "pattern": r"green finance|green innovation|green credit|green polic",
        "queries": ["给绿色项目的贷款优惠真的能推动企业创新吗"],
    },
    "coll-public-debt": {
        "pattern": r"public debt|government debt|fiscal sustainab|fiscal crisis|fiscal stress",
        "queries": ["地方政府欠太多债会出什么大事"],
    },
    "coll-policy-uncertainty": {
        "pattern": r"policy uncertainty",
        "queries": ["政策不确定的时候企业还敢投资吗"],
    },
    "coll-monetary-policy": {
        "pattern": r"monetary policy",
        "queries": ["央行降息对普通企业有什么影响"],
    },
    "coll-forecast": {
        "pattern": r"forecast|predict",
        "queries": ["怎么预测接下来几个月的物价"],
    },
    "coll-analyst": {
        "pattern": r"analyst",
        "queries": ["券商分析师天天盯着上市公司有什么用"],
    },
    "coll-liquidity": {
        "pattern": r"liquidity",
        "queries": ["股票好不好卖对公司有影响吗"],
    },
    "coll-dividend": {
        "pattern": r"dividend",
        "queries": ["公司赚了钱该不该分红"],
    },
    "coll-cost-stickiness": {
        "pattern": r"cost stickiness",
        "queries": ["公司收入少了成本为什么降不下来"],
    },
    "coll-whistleblow": {
        "pattern": r"whistleblow",
        "queries": ["员工举报公司造假有用吗"],
    },
    "coll-social-media": {
        "pattern": r"social media|Twitter",
        "queries": ["公司在微博上发消息能影响股价吗"],
    },
    "coll-ai": {
        # 不含单独的 \bAI\b：英文缩写 AI 作为子串会命中 said / available 这类词，
        # 而检索是子串匹配 —— 只能用两个完整写法。
        "pattern": r"artificial intelligence|machine learning",
        "queries": ["用人工智能预测经济走势靠谱吗"],
    },
    "coll-going-concern": {
        "pattern": r"going concern",
        "queries": ["审计报告说公司可能撑不下去了是什么意思"],
    },
    "coll-ownership": {
        "pattern": r"ownership",
        "queries": ["大股东持股太多会不会掏空公司"],
    },
    "coll-fin-constraint": {
        "pattern": r"financial constraint|financing constraint|financial constraints",
        "queries": ["小公司借钱难会有什么后果"],
    },
    "coll-bank": {
        "pattern": r"bank risk|banking|bank loan|bank information|commercial bank",
        "queries": ["银行自己会不会也有倒闭风险"],
    },
    "coll-trade-credit": {
        "pattern": r"trade credit",
        "queries": ["给客户赊账卖货收不回钱怎么办"],
    },
}


def norm_id(raw: str) -> str:
    return (raw or "").replace("-", "").lower()


def build(db: sqlite3.Connection, spec: dict, prefix: str, source: str) -> list[dict]:
    """按 spec 生成查询行。gold 由标题正则现查。"""
    rows = db.execute(
        "SELECT id, title, subject FROM documents "
        "WHERE title IS NOT NULL AND title != '' AND deleted_at IS NULL"
    ).fetchall()

    out: list[dict] = []
    seq = 0
    for group, conf in spec.items():
        rx = re.compile(conf["pattern"], re.I)
        gold = [(norm_id(r[0]), r[1], r[2]) for r in rows if rx.search(r[1] or "")]
        if not gold:
            print(f"  ⚠ {group}: 正则 {conf['pattern']!r} 命中 0 篇，跳过（正则写错了？）")
            continue
        if len(gold) > 8:
            # 不截断，只提示：一个主题命中十几篇说明这个词在这批语料里很常见，
            # gold 集合大时 recall 会偏高（随便命中一篇就算对），要在文档里注明。
            print(f"  · {group}: gold {len(gold)} 篇（偏多，该主题的 recall 会偏高）")
        for q in conf["queries"]:
            seq += 1
            out.append(
                {
                    "qid": f"{prefix}-{seq:02d}",
                    "query": q,
                    "lang": "zh",
                    "gold_docs": [g[0] for g in gold],
                    "gold_titles": [g[1][:80] for g in gold[:3]],
                    "gold_count": len(gold),
                    "group": group,
                    "source": source,
                    "note": f"gold 由标题正则 {conf['pattern']!r} 现查，任一命中即算答对",
                }
            )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="生成中文查询评测集")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = ap.parse_args()

    if not DB.is_file():
        print(f"✗ 找不到数据库：{DB}")
        return 2

    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        real = build(db, GROUPS, "real", "real")
        coll = build(db, COLLOQUIAL, "col", "colloquial")
        subjects = db.execute(
            "SELECT subject, COUNT(*) FROM documents WHERE deleted_at IS NULL GROUP BY subject"
        ).fetchall()
    finally:
        db.close()

    print(f"库内文献分布：{dict(subjects)}")
    print(f"\n真实集 {len(real)} 条（覆盖 {len({r['group'] for r in real})} 个主题）")
    print(f"口语化集 {len(coll)} 条（覆盖 {len({c['group'] for c in coll})} 个主题）")

    # gold 数量分布：>10 篇的组要提示，因为"随便命中一篇就算对"会让 recall 虚高，
    # 这种组要看 MRR 才有意义（MRR 反映"最好的那篇排第几"）。
    wide = [(r["group"], r["gold_count"]) for r in real + coll if r["gold_count"] > 10]
    if wide:
        print("  gold 偏多的组（recall 会偏高，看 MRR 更准）：")
        for g, n in dict.fromkeys(wide):
            print(f"    {g}: {n} 篇")

    if not args.dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        for name, items in (("real", real), ("colloquial", coll)):
            path = OUT_DIR / f"queries_{name}.jsonl"
            path.write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in items) + "\n",
                encoding="utf-8",
            )
            print(f"✓ 写入 {path}（{len(items)} 条）")

    print("\n样例：")
    for row in (real[:4] + coll[:3]):
        print(f"  [{row['qid']}] {row['query']}")
        print(f"        gold {row['gold_count']} 篇 · 首篇 {row['gold_titles'][0][:52]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
