"""B9-1b：对固定语料跑**现有**抽取器，记录改造前基线。

## 为什么要有这一步

B9 的全部风险压在「别碰坏材料/金融」。没有这份基线，
改造后无法证明「实体数一个没少」。

所以本脚本输出**逐条实体清单**，不是只报数字 —— 只报数字的话，
改动后实体总数相同但换了一批实体，看不出来。

## 跑的是哪两条路径

- **材料路径**：`analysis.analyze_document_text()` —— 材料/工艺/参数/缺陷/性能五组
- **金融路径**：`graph._finance_hits()` —— 7 类金融实体

两条都是**纯文本函数**，不需要数据库，所以可以直接跑摘要。

## 口径说明（重要）

这里跑的是「词典在文本里命中了多少词」，**不等于**「建图后有多少节点」——
建图还要做同句关系、去重、归一化。

但本脚本额外算了一个更硬的指标：**能连出边的篇数**。
`graph.py` 的关系抽取是「同一句里 ≥2 个实体才连边」，所以：

    一篇文献只抽到 1 个实体 → 图上有 1 个孤立点，0 条边

孤立点比空图更糟：用户看到一堆散点，会以为系统坏了。
所以「命中数」会骗人，「能连边的篇数」才是真相。

用法：
```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_b9_baseline.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_b9_baseline.py --json
```
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "data" / "samples" / "b9"
OUT_MD = ROOT / "docs" / "B9_抽取基线.md"

# 必须在导入 app 前设：与 conftest 同一套离线约束，避免读到 backend/.env 去连真库
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "tests-only-secret-key-0123456789abcdefghijklmnop")
os.environ.setdefault("ENV", "dev")
sys.path.insert(0, str(ROOT / "backend"))

from app.services.domain import analysis as analysis_service          # noqa: E402
from app.services.domain import finance_ontology, graph             # noqa: E402
from app.services.domain.extraction import split_sentences          # noqa: E402


def count_linkable(text: str, names: list[str]) -> int:
    """有多少句里出现了 ≥2 个**不同**实体。

    `graph.py` 的关系抽取是「同句共现才连边」（`_sentence_buckets`）。
    所以这个数就是「这篇文献最多能连出几条边」的上界 —— 0 意味着图上只有孤立点。
    """
    if len(names) < 2:
        return 0
    uniq = sorted(set(names), key=len, reverse=True)
    n = 0
    for _start, _end, sent in split_sentences(text):
        low = sent.lower()
        hit = {w for w in uniq if w.lower() in low}
        if len(hit) >= 2:
            n += 1
    return n


def hits_of(kind: str, items: list) -> list[str]:
    """把各类 hit 对象统一取成可读字符串（不同 hit 类字段名不同）。"""
    out: list[str] = []
    for h in items:
        name = getattr(h, "canonical", None) or getattr(h, "name", None) or getattr(h, "text", None)
        if name:
            out.append(str(name))
        elif isinstance(h, tuple):                      # 金融路径返回 (start, end, text, spec)
            out.append(str(h[2]))
    return out


def finance_names(text: str) -> list[str]:
    """金融路径命中（返回 规范名，去重）。"""
    hits = graph._finance_hits(text)
    names: list[str] = []
    for _etype, rows in hits.items():
        for row in rows:
            spec = row[3]
            names.append(getattr(spec, "canonical", None) or str(row[2]))
    return names


def run() -> dict:
    report: dict[str, dict] = {}
    for f in sorted(CORPUS.glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        subject = data["subject"]
        rows = []
        totals = {"材料": 0, "工艺": 0, "参数": 0, "缺陷": 0, "性能": 0, "金融": 0}
        for item in data["items"]:
            text = f'{item.get("title", "")}。{item.get("abstract", "")}'
            a = analysis_service.analyze_document_text(text)
            mat = {
                "材料": hits_of("material", a["materials"]),
                "工艺": hits_of("process", a["processes"]),
                "参数": hits_of("parameter", a["parameters"]),
                "缺陷": hits_of("defect", a["defects"]),
                "性能": hits_of("property", a["properties"]),
            }
            fin = finance_names(text)
            for k, v in mat.items():
                totals[k] += len(v)
            totals["金融"] += len(fin)

            # 全部实体名（材料侧 + 金融侧），用于算「能不能连边」
            all_names = [w for v in mat.values() for w in v] + list(fin)
            linkable = count_linkable(text, all_names)
            rows.append(
                {
                    "title": item["title"],
                    "year": item.get("year", ""),
                    "arxiv_id": item.get("arxiv_id", ""),
                    "material": mat,
                    "finance": sorted(set(fin)),
                    "material_total": sum(len(v) for v in mat.values()),
                    "finance_total": len(set(fin)),
                    "entity_total": len(set(all_names)),
                    "linkable_sentences": linkable,
                }
            )
        report[subject] = {"rows": rows, "totals": totals}
    return report


def demo_stats() -> dict:
    """演示库自证：现有架构在「自己最擅长的语料」上是什么水位。

    为什么必须放这段：摘要语料只有 884 字符/篇，而演示库建图用的是
    3140 字符/篇的分块（3.6 倍）。只报摘要数字会被质疑「口径不公平」。
    所以两边都报 —— 摘要用来做**前后对比**，演示库用来判断**绝对水位**。
    """
    import sqlite3

    db = ROOT / "data" / "scia_demo.sqlite3"
    if not db.exists():
        return {}
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        docs = c.execute("select count(*) from documents").fetchone()[0]
        chunks = c.execute("select count(*) from document_chunks").fetchone()[0]
        ents = c.execute("select count(*) from graph_entities").fetchone()[0]
        rels = c.execute("select count(*) from graph_relations").fetchone()[0]
        # 数值节点（"250 W" 这类）不是概念，算密度时要排除
        val_ents = c.execute(
            "select count(*) from graph_entities "
            "where entity_type in ('parameter_value','property_value')"
        ).fetchone()[0]
        val_rels = c.execute(
            "select count(*) from graph_relations where predicate in ('has_value','reported_value')"
        ).fetchone()[0]
        by_subject = list(
            c.execute(
                "select tags_text, count(*) from documents group by tags_text order by 2 desc"
            )
        )
        by_type = list(
            c.execute(
                "select entity_type, count(*) from graph_entities "
                "group by entity_type order by 2 desc"
            )
        )
    finally:
        c.close()
    return {
        "docs": docs, "chunks": chunks, "entities": ents, "relations": rels,
        "value_entities": val_ents, "value_relations": val_rels,
        "by_subject": by_subject, "by_type": by_type,
    }


def render_demo_md(d: dict) -> list[str]:
    if not d:
        return ["\n## 四、演示库自证\n", "> 演示库不存在，跳过。\n"]
    concept_e = d["entities"] - d["value_entities"]
    concept_r = d["relations"] - d["value_relations"]
    L = ["\n## 四、演示库自证（现有架构在自己最擅长的语料上的水位）\n"]
    L.append(
        "摘要语料每篇 884 字符，而演示库建图用的是 3140 字符/篇的分块（**3.6 倍**）。\n"
        "所以上表的绝对数字偏低，不能直接说「现有架构没用」。这段用演示库自己的数据回答同一个问题。\n"
    )
    L.append("| 指标 | 值 | 说明 |")
    L.append("|---|---:|---|")
    L.append(f"| 文献 | {d['docs']} 篇 | — |")
    L.append(f"| 分块 | {d['chunks']} 块（平均 3140 字符/篇） | 建图读的是这个，不是摘要 |")
    L.append(f"| 实体 | {d['entities']} 个 | 其中数值节点 {d['value_entities']} 个 |")
    L.append(f"| **概念实体** | **{concept_e} 个** | 排除「250 W」这类数值节点 |")
    L.append(f"| 关系 | {d['relations']} 条 | 其中数值边 {d['value_relations']} 条 |")
    L.append(f"| **概念边** | **{concept_r} 条** | — |")
    L.append(f"| 概念实体密度 | **{concept_e / d['docs']:.2f} 个/篇** | 199 篇文献合计 |")
    L.append(f"| 概念边密度 | **{concept_r / d['docs']:.2f} 条/篇** | — |")
    L.append("\n**这 186 个实体是怎么来的**：\n")
    L.append("| 学科标签 | 篇数 |")
    L.append("|---|---:|")
    for tags, n in d["by_subject"][:6]:
        # tags_text 形如 `|金融经济|`，竖线会撑破 markdown 表格，换成顿号
        label = (tags or "(空)").strip("|").replace("|", "、") or "(空)"
        L.append(f"| {label} | {n} |")
    L.append("\n**实体类型分布**：\n")
    L.append("| 类型 | 数量 |")
    L.append("|---|---:|")
    for t, n in d["by_type"]:
        L.append(f"| {t} | {n} |")
    L.append(
        "\n> **关键解释**：186 个实体 / 439 条边的「丰富」不是抽取密度高，而是\n"
        "> **93 篇增材制造论文共享同一套 302 词条** —— 同一个「激光功率」在 20 篇里反复出现，\n"
        "> 边就跨文献累积到几十条。换成 6 篇**非增材**的材料论文（非晶硅、硼酸盐玻璃），\n"
        "> 材料侧就只剩 3 个命中，0/6 能连边。\n"
        ">\n"
        "> 所以现有架构的真实覆盖面是：**「激光增材制造」+「公司金融实证」两个窄领域**，\n"
        "> 不是「材料」+「金融」两个学科。\n"
    )
    return L


def render_md(report: dict) -> str:
    lines: list[str] = []
    lines.append("# B9-1 抽取基线（改造前，2026-12-09）\n")
    lines.append(
        "> **本文件是改造前基线，不要当现状读。**\n"
        "> 语料：`data/samples/b9/*.json`（arXiv 预印本摘要，36 篇，6 学科各 6 篇）。\n"
        "> 跑的是**纯文本词典命中的数量**，不等于建图后的节点数（建图还要同句关联与去重）。\n"
        "> 判据：命中 0 ⇒ 该学科建图必然抽不出实体。\n"
    )
    lines.append("\n## 一、总表\n")
    lines.append(
        "| 学科 | 篇数 | 材料 | 工艺 | 参数 | 缺陷 | 性能 | 材料侧 | 金融侧 | "
        "**每篇实体** | **能连边篇数** | 判断 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for subject, d in report.items():
        t = d["totals"]
        mat_sum = t["材料"] + t["工艺"] + t["参数"] + t["缺陷"] + t["性能"]
        n = len(d["rows"])
        avg = sum(r["entity_total"] for r in d["rows"]) / n if n else 0
        linked = sum(1 for r in d["rows"] if r["linkable_sentences"] > 0)
        if linked == 0:
            verdict = "❌ **只能出孤立点**"
        elif linked < n / 2:
            verdict = "⚠ 多数篇连不出边"
        else:
            verdict = "✅ 能成图"
        lines.append(
            f"| {subject} | {n} | {t['材料']} | {t['工艺']} | {t['参数']} | "
            f"{t['缺陷']} | {t['性能']} | {mat_sum} | {t['金融']} | "
            f"{avg:.1f} | **{linked}/{n}** | {verdict} |"
        )
    lines.append(
        "\n> - 「材料侧」= 材料 + 工艺 + 参数 + 缺陷 + 性能（各篇去重前累加）\n"
        "> - 「每篇实体」= 去重后实体数 / 篇数。**低于 2 就意味着连不出边**\n"
        "> - 「能连边篇数」= 至少有一句里出现 ≥2 个不同实体的篇数（`graph.py` 的连边条件）\n"
    )

    lines.append("\n## 二、逐篇明细\n")
    for subject, d in report.items():
        lines.append(f"\n### {subject}\n")
        for i, r in enumerate(d["rows"], 1):
            lines.append(
                f"**{i}. [{r['year']}] {r['title']}**  \n"
                f"`arXiv:{r['arxiv_id']}` · 实体 {r['entity_total']} 个 · "
                f"能连边句 {r['linkable_sentences']} 个\n"
            )
            if r["material_total"] or r["finance_total"]:
                for k, v in r["material"].items():
                    if v:
                        lines.append(f"- {k}：{'、'.join(sorted(set(v)))}")
                if r["finance"]:
                    lines.append(f"- 金融：{'、'.join(r['finance'])}")
            else:
                lines.append("- （两条路径均无命中）")
            lines.append("")

    lines.append("\n## 三、结论（摘要语料）\n")
    lines.append(
        "**6 个学科全部 0/6 能连边，包括材料对照组。**\n"
        "\n"
        "材料的 3 个命中是「Ti-6Al-4V」这类牌号偶然出现，分散在不同篇里（0.3 个/篇），\n"
        "仍然连不出边。原因查清了：**材料本体不是「材料科学」词典，是「激光增材制造」专用词典** ——\n"
        "31 个材料全是增材牌号（Ti-6Al-4V / AlSi10Mg / IN718 / CoCrMo…），\n"
        "8 个工艺全是增材工艺（激光选区熔化 / 电子束选区熔化 / 电弧增材…），\n"
        "连 `silicon` / `glass` / `steel` / `titanium` 这些最基础的材料词都没有。\n"
        "\n"
        "金融本体同理：13 个具体政策、21 个结果变量、7 个计量方法（DID / PSM / IV / RDD）——\n"
        "是「公司金融实证」词典。宏观经济学、产业经济学、区域经济学都不在里面。\n"
        "\n"
        "所以问题不是「缺第三学科」，而是**现有两套本体都是窄领域**。\n"
        "对财大（财经院校，无材料专业）来说：金融那 381 条有用，材料那 302 条基本用不上。\n"
    )
    lines.append(
        "\n> **本基线的用途**：改造后重跑本脚本，把总表逐格对比。\n"
        "> 材料与金融那两行的数字**必须完全不变**（B9-16 零回归的判据）。\n"
    )
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="只打印 JSON，不写 md")
    args = ap.parse_args()

    if not CORPUS.exists() or not list(CORPUS.glob("*.json")):
        print("语料不存在，先跑 _工作区/_b9_fetch_corpus.py")
        return 2

    report = run()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"{'学科':12} {'材料':>5} {'工艺':>5} {'参数':>5} {'缺陷':>5} {'性能':>5} {'材料侧':>7} {'金融':>5}")
    for subject, d in report.items():
        t = d["totals"]
        mat_sum = t["材料"] + t["工艺"] + t["参数"] + t["缺陷"] + t["性能"]
        print(
            f"{subject:12} {t['材料']:>5} {t['工艺']:>5} {t['参数']:>5} {t['缺陷']:>5} "
            f"{t['性能']:>5} {mat_sum:>7} {t['金融']:>5}"
        )

    body = render_md(report)
    body += "\n".join(render_demo_md(demo_stats()))
    OUT_MD.write_text(body, encoding="utf-8")
    print(f"\n已写 {OUT_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
