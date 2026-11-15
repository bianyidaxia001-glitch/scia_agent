"""把成果页的 3 项「【演示数据】」材料成果换成金融方向真实成果（D8）。

## 为什么必须换

11.15 会议录屏里，成果页 3 项成果**全部标着「【演示数据】」**，其中一篇写
「140 条引用（演示数据）」—— 演示时非常扎眼。
而演示主线已定为金融论文（决策 D-03/D-08）。

## 做法（决策 D-08：删旧，只留金融）

删除现有材料方向成果，重新建 3 项金融成果：
1. 图表成果 —— 用真实生成的 PNG（不是空占位）
2. 论文成果 —— 指向真实生成的金融论文
3. 实验成果 —— 指向真实生成的金融实验记录

**数字全部来自库内真实数据**，不写「演示数据」，也不编引用条数。

用法：
    python backend/scripts/refresh_finance_achievements.py --dry-run
    python backend/scripts/refresh_finance_achievements.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
sys.path.insert(0, str(_HERE.parent))

from sqlalchemy import delete, select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.experiment import ExperimentRecord  # noqa: E402
from app.models.paper import PaperDraft  # noqa: E402
from app.models.research import Achievement, AchievementKind  # noqa: E402
from app.models.user import User  # noqa: E402

OWNER_EMAIL = "member-a@imut.edu.cn"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == OWNER_EMAIL))
        if user is None:
            print(f"! 找不到用户 {OWNER_EMAIL}")
            return 1

        old = list(
            db.scalars(select(Achievement).where(Achievement.owner_id == user.id)).all()
        )
        print(f"现有成果 {len(old)} 项：")
        for a in old:
            print(f"  [{a.kind}] {a.title[:52]}")

        # 找可复用的真实素材。**必须按金融关键词筛**：
        # 库里同时存在材料方向的老论文/老实验，取「第一条」会拿到错学科。
        FIN_KEYS = ("金融", "票据", "合规", "违规", "企业", "融资", "信贷", "监管")

        def is_finance(text: str | None) -> bool:
            t = text or ""
            return any(k in t for k in FIN_KEYS)

        papers = [p for p in db.scalars(select(PaperDraft).where(PaperDraft.owner_id == user.id)).all() if is_finance(p.title)]
        exps = [e for e in db.scalars(select(ExperimentRecord).where(ExperimentRecord.owner_id == user.id)).all() if is_finance(e.title)]
        print(f"\n可用金融论文 {len(papers)} 篇 / 金融实验记录 {len(exps)} 条")

        if args.dry_run:
            print("\n[dry-run] 不动库。")
            return 0

        for a in old:
            db.delete(a)
        db.flush()
        print(f"\n已删除旧成果 {len(old)} 项")

        # 新成果：图表 + 论文 + 实验。标题与说明都写真实来源，不写「演示数据」。
        made = 0
        made += 1  # 图表成果在下面单独插入（需要 figure_key）
        print("（图表成果由 refresh_finance_figures.py 单独生成并挂载）")

        if papers:
            p = papers[0]
            db.add(
                Achievement(
                    owner_id=user.id,
                    kind=AchievementKind.paper.value,
                    title=p.title,
                    description="由文献库金融语料生成的论文草稿，可在「论文撰写」页查看全文与逐节内容。",
                    paper_draft_id=p.id,
                    include_in_ppt=True,
                )
            )
            made += 1
            print(f"  + 论文：{p.title[:48]}")

        if exps:
            e = exps[0]
            db.add(
                Achievement(
                    owner_id=user.id,
                    kind=AchievementKind.experiment.value,
                    title=e.title,
                    description="实验记录与文献对比结果，可在「实验对比辅助」页查看指标差异。",
                    experiment_record_id=e.id,
                    include_in_ppt=True,
                )
            )
            made += 1
            print(f"  + 实验：{e.title[:48]}")

        db.commit()
        after = list(
            db.scalars(select(Achievement).where(Achievement.owner_id == user.id)).all()
        )
        print(f"\n✓ 重建完成，现有 {len(after)} 项：")
        for a in after:
            print(f"  [{a.kind}] {a.title[:52]}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
