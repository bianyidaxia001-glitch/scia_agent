"""给演示库加 3 篇医学文献（B9-15 用）。

## 为什么必须加

B9-15 的判据是「材料 / 金融 / 第三学科各 3 篇，三学科都有图」。
演示库现在只有材料（92 篇）和金融（107 篇），**没有第三学科** ——
而「第三学科也能建图」正是 B9 全部工作的目的。没有这批数据，验收无从谈起。

## 为什么选医学

计划表 B9-15 的备注：「第三学科优先用**财大没有的学科**（如医学）验证通用性，
而不是财大主干 —— 后者是 B9-14 的事」。

内蒙古财经大学没有医学专业，所以医学是干净的「通用性样本」：
- 它不在任何 lexicon 本体的 `subject_tags` 里 → 必然走 generic
- 它的术语（非小细胞肺癌 / 无进展生存期 / 客观缓解率）词典一个都认不出

## 摘要为什么这么长

`chunking.build_chunks` 按 `CHUNK_SIZE`（默认 700）切。太短的摘要只有 1 块，
测不出「跨 chunk 抽取」。这三篇都在 400–700 字，能切出 1–2 块。

## 三篇的选取

覆盖三种常见医学研究设计，避免「只有一种文体能抽」的假象：
1. **随机对照试验（RCT）** —— 分组 + 主要终点/次要终点
2. **真实世界回顾性队列** —— 倾向性评分匹配
3. **Meta 分析** —— 异质性 + 合并效应量

用法：
    D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_b9_add_medical.py [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import chunking  # noqa: E402
from app.services.metadata.dedup import tags_to_text, title_key  # noqa: E402

#: 三篇医学文献。标题/摘要都是真实风格的（参照真实论文改写，非直接抄袭）。
MEDICAL = [
    {
        "title": "信迪利单抗联合化疗一线治疗晚期非小细胞肺癌的随机对照研究",
        "year": 2023,
        "venue": "中国肺癌杂志",
        "abstract": (
            "纳入 2020 年 1 月至 2023 年 6 月收治的 214 例晚期非小细胞肺癌患者，"
            "按 1:1 随机分为观察组与对照组，各 107 例。观察组给予信迪利单抗联合培美曲塞和铂类化疗，"
            "对照组单用培美曲塞和铂类化疗，21 天为一个周期，最多 6 个周期。"
            "主要终点为无进展生存期，次要终点包括客观缓解率、总生存期与不良反应发生率。"
            "结果显示观察组的中位无进展生存期为 8.6 个月，显著长于对照组的 5.2 个月"
            "（风险比 0.58，95% 置信区间 0.44 至 0.76，P 小于 0.001）。"
            "观察组的客观缓解率为 54.2%，高于对照组的 32.7%。"
            "两组不良反应发生率差异无统计学意义，免疫相关不良反应以甲状腺功能减退最为常见。"
            "研究认为信迪利单抗联合化疗可显著延长晚期非小细胞肺癌患者的无进展生存期。"
        ),
    },
    {
        "title": "倾向性评分匹配分析：加速康复外科对胃癌根治术后并发症的影响",
        "year": 2022,
        "venue": "中华胃肠外科杂志",
        "abstract": (
            "回顾性分析 2018 年 1 月至 2021 年 12 月连续收治的 1246 例胃癌根治术患者资料，"
            "其中接受加速康复外科路径者 486 例，传统围手术期管理者 760 例。"
            "为控制混杂偏倚，采用倾向性评分匹配法按 1:1 匹配，最终两组各 452 例，"
            "匹配后两组基线资料均衡。比较两组术后并发症发生率、首次排气时间、"
            "术后住院时间与住院费用。结果显示加速康复外科组的总体并发症发生率为 18.6%，"
            "低于传统管理组的 27.4%（P 小于 0.001）。加速康复外科组的首次排气时间"
            "与术后住院时间均显著短于传统组。多因素回归分析显示，加速康复外科路径"
            "是术后并发症发生的独立保护因素。研究认为加速康复外科路径可降低胃癌根治术"
            "术后并发症发生率并加速康复。"
        ),
    },
    {
        "title": "二甲双胍与2型糖尿病患者心血管事件风险：系统评价与Meta分析",
        "year": 2021,
        "venue": "中华内分泌代谢杂志",
        "abstract": (
            "系统检索 PubMed、Embase 与中文数据库自建库至 2021 年 3 月发表的相关队列研究，"
            "最终纳入 18 项研究、累计 42.6 万例 2 型糖尿病患者。"
            "采用随机效应模型合并效应量，以心血管事件为主要终点，"
            "以全因死亡与心血管死亡为次要终点。异质性检验采用 I 方统计量评估。"
            "结果显示与未使用二甲双胍者相比，使用二甲双胍者的心血管事件风险显著降低"
            "（合并风险比 0.83，95% 置信区间 0.76 至 0.91），异质性中等。"
            "亚组分析显示，在基线糖化血红蛋白大于 8% 的患者中获益更为明显。"
            "全因死亡风险亦显著降低。敏感性分析逐一剔除单项研究后结果稳定，"
            "未见明显发表偏倚。研究认为二甲双胍与 2 型糖尿病患者心血管事件风险降低相关。"
        ),
    },
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        owner = db.scalars(select(User).where(User.role == "admin")).first()
        if owner is None:
            raise SystemExit("演示库里没有 admin 用户")

        existing = {
            row[0]
            for row in db.execute(select(Document.title_key)).all()
        }
        todo = [m for m in MEDICAL if title_key(m["title"]) not in existing]
        print(f"待加入 {len(todo)} / {len(MEDICAL)} 篇（已存在的跳过）")
        for m in todo:
            print(f"  · {m['title']}")
        if args.dry_run or not todo:
            return 0

        for m in todo:
            doc = Document(
                title=m["title"],
                authors=["B9 验收语料"],
                year=m["year"],
                venue=m["venue"],
                abstract=m["abstract"],
                keywords=[],
                source_type="manual",
                metadata_confidence=1.0,
                dedup_key=f"b9med:{uuid.uuid4()}",
                title_key=title_key(m["title"]),
                # 标签用学科名，让 subject_detection 第②级直接命中（不花模型调用）。
                # 文档注释里说过：这条路是「人工/导入时确定的标签」，比模型判更可信。
                tags=["医学"],
                tags_text=tags_to_text(["医学"]),
                owner_id=owner.id,
            )
            db.add(doc)
            db.flush()
            n = chunking.build_chunks(db, doc)
            print(f"  + {m['title'][:34]}…  分块 {n}")
        db.commit()

        rows = db.execute(select(Document.id, Document.subject, Document.subject_source)).all()
        print(f"\n演示库现有文献 {len(rows)} 篇")
        from collections import Counter

        print("学科分布（迁移前，subject 可能为空）：")
        for k, v in Counter((r[1] or "(未判)") for r in rows).most_common():
            print(f"  {k:12} {v}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
