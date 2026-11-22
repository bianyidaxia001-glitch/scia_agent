"""把现有文献按学科标签归档到研究方​向（一次性迁移，可重复执行）。

## 为什么按 tags 归而不是按论文内容判断

演示库里每篇文献都已带学科标签：`金融经济` 107 篇、`材料科学` 91 篇（合计 198）。
这是造数据时人工标好的，比任何自动判断都准。脚本只做「按已有标签建立方向并归档」，
不猜、不改标签。

## 幂等

方向按 `(owner_id, name)` 查，已存在就复用；归属用 `UPDATE ... WHERE project_id IS NULL`
只填**当前未分类**的文献 —— 重复执行不会把人工调整过的归属覆盖回去。

## 安全

执行前强制调一次 `backup.py`（落 `_backups/pre-seed-*`）。这是改数据的脚本，
「跑之前有备份」比「跑完能撤销」更可靠。

## 用法

    python backend/scripts/seed_research_projects.py            # 执行
    python backend/scripts/seed_research_projects.py --dry-run  # 只看会改什么
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select, update  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.project import ResearchProject  # noqa: E402
from app.models.user import User  # noqa: E402

#: (标签名, 方向名, 学科, 颜色, 说明)
MAPPINGS = [
    (
        "金融经济",
        "金融 · 政策与企业行为",
        "finance",
        "#0e7490",
        "金融政策、企业行为与市场机制的实证研究",
    ),
    (
        "材料科学",
        "材料 · 增材制造",
        "material",
        "#2563eb",
        "激光/电弧增材的工艺、缺陷与组织性能",
    ),
]


def _tag_like(tag: str) -> str:
    """tags_text 的存储格式是 `|tag1|tag2|`，用竖线包住避免「金融」误匹配「金融经济」。"""
    return f"%|{tag}|%"


def run(dry_run: bool) -> int:
    db = SessionLocal()
    try:
        total_assigned = 0
        for tag, name, subject, color, description in MAPPINGS:
            # 按「谁的文献带这个标签」反查所有者，不写死账号 —— 换演示库也能用
            owners = list(
                db.scalars(
                    select(Document.owner_id).where(Document.tags_text.like(_tag_like(tag))).distinct()
                )
            )
            for owner_id in owners:
                project = db.scalar(
                    select(ResearchProject).where(
                        ResearchProject.owner_id == owner_id,
                        ResearchProject.name == name,
                    )
                )
                owner_label = db.scalar(select(User.email).where(User.id == owner_id))
                if project is None:
                    if dry_run:
                        print(f"[dry] 将新建方向「{name}」给 {owner_label}")
                        project = None
                    else:
                        project = ResearchProject(
                            owner_id=owner_id,
                            name=name,
                            subject=subject,
                            description=description,
                            color=color,
                        )
                        db.add(project)
                        db.flush()
                        print(f"新建方向「{name}」给 {owner_label}")

                if dry_run:
                    pending = db.scalar(
                        select(Document.id)
                        .where(
                            Document.owner_id == owner_id,
                            Document.tags_text.like(_tag_like(tag)),
                            Document.project_id.is_(None),
                        )
                        .limit(1)
                    )
                    print(f"[dry] 将归档（tag={tag}）到「{name}」：{'有' if pending else '无'} 待归文献")
                    continue

                result = db.execute(
                    update(Document)
                    .where(
                        Document.owner_id == owner_id,
                        Document.tags_text.like(_tag_like(tag)),
                        Document.project_id.is_(None),  # 只填未分类，不覆盖人工调整
                    )
                    .values(project_id=project.id)
                )
                assigned = result.rowcount or 0
                total_assigned += assigned
                print(f"归档 {assigned} 篇（tag={tag}）→「{name}」")

        if not dry_run:
            db.commit()
            print(f"\n完成：共归档 {total_assigned} 篇")
            for tag, name, *_ in MAPPINGS:
                rows = db.execute(
                    select(Document.owner_id, ResearchProject.name, Document.id)
                    .join(ResearchProject, Document.project_id == ResearchProject.id)
                    .where(Document.tags_text.like(_tag_like(tag)))
                ).all()
                print(f"  校验 tag={tag}：{len(rows)} 篇已归属")
        return 0
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="按学科标签把文献归到研究方向")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不写库")
    args = parser.parse_args()

    if not args.dry_run:
        # 改数据前强制备份
        sys.path.insert(0, str(ROOT / "backend" / "scripts"))
        import backup as backup_mod  # noqa: PLC0415

        target = backup_mod.backup(backup_mod.DEFAULT_BACKUP_ROOT, keep=7)
        renamed = target.with_name("pre-seed-" + target.name)
        target.rename(renamed)
        print(f"已备份：{renamed.name}\n")

    return run(args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
