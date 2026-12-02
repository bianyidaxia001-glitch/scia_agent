"""把材料方向的真实数据补进成果看板（2026-12-02）。

## 为什么要补

成果页实测只显示「4 项成果 / 2 张图表 / 4 项进 PPT」，下面只有 1 篇论文 + 1 项实验，
**页面下半部分约 40% 是空白** —— 第一次打开的人会读成「这页没做完」。

库里其实有 2 篇材料方向论文草稿、4 条材料实验记录（含 1 条已完成带 4 个指标）、
5 张真实生成的图表，只是没被提名为"成果"。

## 原则：只用库内真实数据，不编数字

- 论文成果挂 `paper_draft_id`（那 2 篇草稿真实存在）
- 实验成果挂 `experiment_record_id`（指标从记录的 `metrics` 字段直接取）
- 图表成果挂 `figure_key`（指向 `backend/storage/` 下真实的 png）
- 不写「演示数据」字样，不虚构引用条数

补充的就是"把已有的东西登记到看板上"，不是造数据。

## 幂等

按 `(owner_id, title)` 判重：已存在的跳过。反复执行不会重复插入。

用法：
    python backend/scripts/seed_materials_achievements.py --dry-run
    python backend/scripts/seed_materials_achievements.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
sys.path.insert(0, str(_HERE.parent))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.experiment import ExperimentRecord  # noqa: E402
from app.models.paper import PaperDraft  # noqa: E402
from app.models.research import Achievement, AchievementKind  # noqa: E402
from app.models.user import User  # noqa: E402

OWNER_EMAIL = "member-a@imut.edu.cn"


def _metrics_of(record: ExperimentRecord) -> list[dict[str, str]]:
    """把实验记录的指标转成成果的 highlights（PPT 直接引用这两个字段）。

    只取有数值的指标：空指标的记录（planning 状态）不出成果，
    否则看板上会出现一条「指标：无」的空条目，比不补更差。
    """
    raw = record.metrics if isinstance(record.metrics, list) else []
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        value = item.get("value")
        if name == "" or value is None:
            continue
        unit = str(item.get("unit") or "").strip()
        out.append({"label": name, "value": f"{value}{unit}" if unit else str(value)})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不写库")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        owner = db.scalar(select(User).where(User.email == OWNER_EMAIL))
        if owner is None:
            print(f"! 找不到 {OWNER_EMAIL}")
            return 1

        existing_titles = {
            row.title
            for row in db.scalars(
                select(Achievement).where(Achievement.owner_id == owner.id)
            ).all()
        }
        # 现有最大 display_order：新条目接在后面，不插队改变已排好的 PPT 页序
        orders = [
            row.display_order
            for row in db.scalars(
                select(Achievement).where(Achievement.owner_id == owner.id)
            ).all()
        ]
        next_order = (max(orders) + 1) if orders else 0

        planned: list[tuple[Achievement, str]] = []

        # ---- 1) 材料方向论文草稿 → 论文成果 ----
        drafts = db.scalars(
            select(PaperDraft).where(
                PaperDraft.owner_id == owner.id,
                PaperDraft.title.notlike("%金融%"),
            )
        ).all()
        for draft in drafts:
            title = draft.title
            if title in existing_titles:
                continue
            planned.append(
                (
                    Achievement(
                        owner_id=owner.id,
                        kind=AchievementKind.paper.value,
                        title=title,
                        description=(
                            "材料方向论文草稿，正文分章已生成。"
                            "点「查看论文」可看全文与引用池。"
                        ),
                        paper_draft_id=draft.id,
                        highlights=[],
                        include_in_ppt=True,
                        display_order=next_order,
                    ),
                    f"论文成果 ← 草稿「{title[:30]}」",
                )
            )
            next_order += 1

        # ---- 2) 有指标的材料实验记录 → 实验成果 ----
        records = db.scalars(
            select(ExperimentRecord).where(
                ExperimentRecord.owner_id == owner.id,
                ExperimentRecord.title.notlike("%票据%"),
            )
        ).all()
        for record in records:
            highlights = _metrics_of(record)
            if not highlights:
                # planning 状态没有指标：不出成果（见 _metrics_of 注释）
                continue
            title = record.title
            if title in existing_titles:
                continue
            planned.append(
                (
                    Achievement(
                        owner_id=owner.id,
                        kind=AchievementKind.experiment.value,
                        title=title,
                        description=(
                            "实验记录已录入条件与指标，可在「实验对比」里横向比较。"
                        ),
                        experiment_record_id=record.id,
                        highlights=highlights,
                        include_in_ppt=True,
                        display_order=next_order,
                    ),
                    f"实验成果 ← 记录「{title[:30]}」（{len(highlights)} 个指标）",
                )
            )
            next_order += 1

        # ---- 3) 材料实验的图表 → 图表成果 ----
        # 只取挂在「非票据」实验记录上的图表，避免把金融那两张重复登记
        material_record_ids = {record.id for record in records}
        figure_seen: set[str] = set()
        for record in records:
            refs = record.figure_refs if isinstance(record.figure_refs, list) else []
            for ref in refs:
                if not isinstance(ref, dict):
                    continue
                key = str(ref.get("key") or "").strip()
                if key == "" or key in figure_seen:
                    continue
                figure_seen.add(key)
                label = str(ref.get("name") or ref.get("title") or "").strip()
                # 文件名当标题读不出内容（`defect_compare.png` 说明不了讲什么），
                # 优先用 ref 里的中文名，没有才退到「实验名 · 图表」
                title = label if label != "" else f"{record.title} · 图表"
                if title in existing_titles:
                    continue
                planned.append(
                    (
                        Achievement(
                            owner_id=owner.id,
                            kind=AchievementKind.figure.value,
                            title=title,
                            description=(record.title),
                            experiment_record_id=record.id,
                            figure_key=key,
                            highlights=_metrics_of(record)[:2],
                            include_in_ppt=True,
                            display_order=next_order,
                        ),
                        f"图表成果 ← {key.split('/')[-1][:16]}…（来自「{record.title[:20]}」）",
                    )
                )
                next_order += 1

        if not planned:
            print("没有需要补充的成果（已全部存在）")
            return 0

        print(f"计划新增 {len(planned)} 项：")
        for _row, why in planned:
            print(f"  · {why}")

        if args.dry_run:
            print("\n--dry-run：未写库")
            return 0

        for row, _why in planned:
            db.add(row)
        db.commit()
        print(f"\n已写入 {len(planned)} 项")

        rows = db.scalars(
            select(Achievement).where(Achievement.owner_id == owner.id)
        ).all()
        by_kind: dict[str, int] = {}
        for row in rows:
            by_kind[row.kind] = by_kind.get(row.kind, 0) + 1
        print("现有成果分布:", json.dumps(by_kind, ensure_ascii=False))
        print("总数:", len(rows))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
