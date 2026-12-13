# -*- coding: utf-8 -*-
"""生成检索评测的**合成查询集**（A2 第一步，2026-11-27）。

## 这个集合测什么、不测什么

**测**：基础召回能力 —— 给定一条与文献同语言的查询，目标文献的片段能不能进 top-k。
用途是**回归基线**：以后改检索（比如 A1 混合检索），这个集合的分数不能掉。

**不测**：跨语言检索能力。中文查询能不能召回英文文献，由 `queries_real.jsonl`
那一份（真实历史提问）负责测 —— 那份预期分数很低，因为它暴露的是真短板。

## 为什么分数会偏高（而且这是预期内的）

查询词从**标题**里抽，所以与 chunk 文本高度重合，关键词检索恰好擅长这个。
如果拿这个分数去对外宣称"召回率 95%"，是自我表扬。

**它的正确用法**：看变化，不看绝对值。
  - 改检索前跑一次 → 记下 recall@5
  - 改完再跑 → 只要没掉，说明没伤到基本面
  - 掉下来的那几条 → 是真实的回归 bug（比如 chunk 边界把词切断了）

## 为什么用规则而不是调 LLM 改写

零成本、可复跑、结果确定。LLM 改写会更像"人怎么问"，但要 136 次调用，
而且每次重跑结果都不一样（无法做基线对比）。

**代价**：规则生成的查询比真人提问"更整齐"。这个偏差写在 `docs/eval.md` 里，
不藏着。

## 查询怎么生成

1. **中文文献**：标题去掉「研究 / 分析 / 影响 / 基于 / 及其」这类套话，保留实词；
   再从摘要首句补 1~2 个标题里没有的实词（避免查询 = 标题的简单复制）。
2. **英文文献**：标题去掉 of / on / for / the / a / and 等虚词，保留实词。

产出：`_工作区/eval/queries_synthetic.jsonl`，每行
`{"qid", "query", "lang", "gold_doc_id", "gold_title", "source": "synthetic"}`
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # _工作区/_tool
WORKSPACE = HERE.parent                          # _工作区
ROOT = WORKSPACE.parent                          # 仓库根
DB = ROOT / "data" / "scia_demo.sqlite3"
# 语料放 `_工作区/eval/`（脚本是工具、语料是数据，两类分开）
OUT = WORKSPACE / "eval" / "queries_synthetic.jsonl"

#: 中文标题里的套话。去掉它们能让查询更像"用户输入的关键词"，
#: 而不是一句论文标题 —— 后者会让检索看起来比实际更强。
CN_BOILERPLATE = (
    "研究", "分析", "影响", "基于", "及其", "初探", "综述", "进展", "探讨",
    "实验", "试验", "方法", "技术", "的", "与", "和", "对", "在", "中",
)

EN_STOP = frozenset(
    "a an the of on in for to and or with by from at as is are was were be been "
    "using used use study studies research investigation effect effects influence "
    "influences analysis experimental experiments approach approaches method methods "
    "based via toward towards into under over between among its their this that".split()
)

#: 从摘要"补词"时跳过的动词/形容词。
#: 为什么要跳过：实证过 —— 不跳的话会出现「Selective laser melting AlSi10Mg investigates」，
#: 而 `investigates` 是论文里的套话、不是用户会输入的词。
#: 这类噪音会**拉低基线，但拉低的原因不是检索弱，是我的生成器不干净** ——
#: 基线一旦混入这种噪音，就没法用来判断"改检索有没有伤到基本面"了。
EN_NOISE = frozenset(
    "investigates investigated investigate presents presented present proposed propose "
    "develops developed develop shows showed show studied study reports reported report "
    "conducts conducted conduct aims aimed allow allows allowed enable enables enabled "
    "improves improved improve revealed reveal suggests suggest demonstrates demonstrate "
    "novel high low good better best new recent various different significant "
    # 结构标签词（2026-12-13 补）：Crossref 的标题里混着 `: SUMMARY`、
    # `: Abstract`、`Evidence from ...` 这类尾巴，原表没盖住，
    # 于是查询里出现「Costs Mandatory Periodic Audit SUMMARY」——
    # 模型/引擎会把 SUMMARY 当实词匹配，污染召回评分。
    "summary abstract article articles paper papers evidence case cases review "
    "introduction conclusion perspectives perspective implications implication "
    "chapter volume issue edition press journal".split()
)

CJK_RE = re.compile(r"[\u4e00-\u9fff]")


_TAG_RE = re.compile(r"<[^>]+>")


def strip_tags(text: str) -> str:
    """剥掉标题里的 HTML 标签并反转义基本实体。

    2026-12-13：实测有一条查询是 `Says Who Presentation Format abundant`，
    而原标题是 `<i>Says Who?</i> The Effects of Presentation Format and ...` ——
    标签本身没进查询（`re.findall` 只抓字母），但 `</i>` 把句子切断了，
    导致"Who?"后面的实词被吃掉、只能靠摘要补一个无关词。
    先剥标签再抽词，得到的查询更像人写的。
    """
    s = _TAG_RE.sub(" ", text or "")
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#x27;", "'")):
        s = s.replace(a, b)
    return s


def is_chinese(text: str) -> bool:
    """按汉字占比判断。20% 是实测出来的阈值：
    中英混排的标题（如「LPBF 工艺参数对致密度的影响」）汉字占比约 60%，
    纯英文标题里因为作者/期刊字段混入偶有 1~2 个汉字，占比低于 5%。"""
    if not text:
        return False
    return len(CJK_RE.findall(text)) > len(text) * 0.2


def cn_terms(title: str, abstract: str) -> list[str]:
    """中文：标题去套话后切成 2~6 字的词块，再从摘要补一个标题里没有的。"""
    cleaned = title
    for word in CN_BOILERPLATE:
        cleaned = cleaned.replace(word, " ")
    # 按空格与标点切；保留长度 >= 2 的块
    chunks = [c for c in re.split(r"[\s，,。:：;；、\-—/()（）\[\]【】]+", cleaned) if len(c) >= 2]
    terms = [c for c in chunks if CJK_RE.search(c)][:4]

    # 从摘要补一个标题里没有的实词块，避免查询退化成"标题复制"
    if abstract:
        for cand in re.split(r"[，,。；;：:\s]+", abstract):
            cand = cand.strip()
            if 2 <= len(cand) <= 8 and CJK_RE.search(cand) and cand not in title:
                terms.append(cand)
                break
    return terms[:5]


def en_terms(title: str, abstract: str) -> list[str]:
    """英文：标题去虚词保留实词，再从摘要补一个标题里没有的词。"""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", title)]
    terms = [w for w in words if w.lower() not in EN_STOP and w.lower() not in EN_NOISE][:4]

    if abstract:
        seen = {w.lower() for w in terms}
        for w in re.findall(r"[A-Za-z][A-Za-z\-]{4,}", abstract):
            low = w.lower()
            if low in EN_STOP or low in EN_NOISE or low in seen:
                continue
            terms.append(w)
            break
    return terms[:5]


def main() -> int:
    if not DB.exists():
        print(f"✗ 找不到数据库：{DB}")
        return 2

    con = sqlite3.connect(DB)
    rows = con.execute(
        "select id, title, abstract from documents where title is not null and title != ''"
    ).fetchall()
    con.close()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    skipped = 0
    lang_stat = {"zh": 0, "en": 0}

    with OUT.open("w", encoding="utf-8", newline="\n") as fh:
        for doc_id, title, abstract in rows:
            abstract = abstract or ""
            # 标题里的 `<i>` / `&amp;` 会切断句子，先剥干净再判语言与抽词
            title = strip_tags(title)
            if is_chinese(title):
                terms = cn_terms(title, abstract)
                lang = "zh"
            else:
                terms = en_terms(title, abstract)
                lang = "en"

            # 少于 2 个词项的查询没有区分度（单个词等于全文扫描），跳过并计数
            if len(terms) < 2:
                skipped += 1
                continue

            query = " ".join(terms)
            fh.write(
                json.dumps(
                    {
                        "qid": f"syn-{written + 1:03d}",
                        "query": query,
                        "lang": lang,
                        "gold_doc_id": doc_id,
                        "gold_title": title,
                        "source": "synthetic",
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            lang_stat[lang] += 1
            written += 1

    print(f"✓ 合成查询集已生成：{OUT}")
    print(f"  写入 {written} 条（中文 {lang_stat['zh']} / 英文 {lang_stat['en']}）")
    if skipped:
        print(f"  跳过 {skipped} 条（标题抽不出 ≥2 个实词）")

    # 打 3 条样例出来，肉眼确认查询长得像话
    print("\n样例：")
    with OUT.open(encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            if i >= 3:
                break
            item = json.loads(line)
            print(f"  [{item['lang']}] {item['query']}")
            print(f"        ← 《{item['gold_title'][:52]}》")
    return 0


if __name__ == "__main__":
    sys.exit(main())
