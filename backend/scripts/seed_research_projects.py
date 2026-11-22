"""把现有文献按学科标签归档到研究方​向（一次性迁移，可重复执行）。

## 为什么按 tags 归而不是按论文内容判断

演示库里每篇文献都已带学科标签：`金融经济` 107 篇、`材料科学` 91 篇（合计 198）。
这是造数据时人工标好的，比任何自动判断都准。脚本只做「按已有标签建立方向并归档」，
不猜、不改标签。

## 幂等

方向按 **name 全局**查（2026-11-22 改：原来按 `(owner_id, name)`，会因「谁的文献带这个
标签」给每个用户各建一份同名方向，演示账号 admin 反而一条都没有）。已存在就复用；
归属用 `UPDATE ... WHERE project_id IS NULL` 只填**当前未分类**的文献 —— 重复执行不会
把人工调整过的归属覆盖回去。

脚本开头会先做一次「同名方向合并」：历史上按 owner 建出来的重复方向，
把文献改挂到最早创建的那条，再删掉多余的。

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

from sqlalchemy import func, select, update  # noqa: E402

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


def _merge_duplicate_projects(db: Session, dry_run: bool) -> None:
    """合并同名方向：文献改挂到最早创建的那条，删掉多余的。

    这是给历史数据擦屁股 —— 2026-11-22 之前方向按 `(owner_id, name)` 建，
    同一个人群里的两个账号会各有一份「材料 · 增材制造」。读全量之后前端会
    看到两个一模一样的名字，点进去内容却不同，必须并掉。
    """
    rows = list(
        db.scalars(select(ResearchProject).order_by(ResearchProject.created_at))
    )
    keep: dict[str, ResearchProject] = {}
    for project in rows:
        first = keep.get(project.name)
        if first is None:
            keep[project.name] = project
            continue
        if dry_run:
            print(f"[dry] 将合并同名方向「{project.name}」→ 保留 {first.id}")
            continue
        moved = db.execute(
            update(Document)
            .where(Document.project_id == project.id)
            .values(project_id=first.id)
        ).rowcount or 0
        db.delete(project)
        print(f"合并同名方向「{project.name}」：移动 {moved} 篇 → 保留 {str(first.id)[:8]}")


def run(dry_run: bool) -> int:
    db = SessionLocal()
    try:
        _merge_duplicate_projects(db, dry_run)
        if not dry_run:
            db.flush()

        total_assigned = 0
        for tag, name, subject, color, description in MAPPINGS:
            # 方向按 name 全局查：研究方向是团队资产，同一批标签只该有一个方向
            project = db.scalar(select(ResearchProject).where(ResearchProject.name == name))
            if project is None:
                if dry_run:
                    print(f"[dry] 将新建方向「{name}」")
                else:
                    # 建在「带该标签文献最多的 owner」名下，让归属看起来合理；
                    # 谁都可能改名/删除（管理员也行），见 project.can_edit。
                    owner_id = db.scalar(
                        select(Document.owner_id)
                        .where(Document.tags_text.like(_tag_like(tag)))
                        .group_by(Document.owner_id)
                        .order_by(func.count().desc())
                        .limit(1)
                    )
                    if owner_id is None:
                        print(f"跳过「{name}」：没有任何文献带标签 {tag}")
                        continue
                    project = ResearchProject(
                        owner_id=owner_id,
                        name=name,
                        subject=subject,
                        description=description,
                        color=color,
                    )
                    db.add(project)
                    db.flush()
                    owner_label = db.scalar(select(User.email).where(User.id == owner_id))
                    print(f"新建方向「{name}」（owner={owner_label}）")

            if dry_run:
                pending = db.scalar(
                    select(Document.id)
                    .where(
                        Document.tags_text.like(_tag_like(tag)),
                        Document.project_id.is_(None),
                    )
                    .limit(1)
                )
                print(f"[dry] 将归档（tag={tag}）到「{name}」：{'有' if pending else '无'} 待归文献")
                continue

            # 归属不再限 owner：带该标签的未分类文献全部归进来
            result = db.execute(
                update(Document)
                .where(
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
