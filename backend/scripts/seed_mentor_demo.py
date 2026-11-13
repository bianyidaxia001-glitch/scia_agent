"""播种导师工作台的演示数据（菜单 #13）。

## 为什么单独一个脚本

演示「导师看学生进展」需要三样东西同时存在：
1. 一个 mentor 角色的账号（系统里原本没有这个角色）；
2. 学生与导师的绑定关系（users.mentor_id）；
3. 学生名下有文献 / 选题 / 实验数据——库里 87 篇文献全在 admin 名下，
   member-a / member-b 是空账号，不造数据导师工作台就是一排零。

## 幂等性

重复执行不会重复造数据：账号按邮箱查重；绑定关系直接覆写；
学生名下的演示数据带 `dedup-demo-…` 前缀，先查有没有再建。
真实使用中学生在选题页 / 实验页新建的数据不受影响（dedup_key 不同）。

## 用法（在 backend 目录下执行）

    python scripts/seed_mentor_demo.py

账号口令与其余演示账号一致：Scia2026demo。
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.security import hash_password, normalize_email
from app.db.session import SessionLocal
from app.models.document import Document
from app.models.experiment import ExperimentRecord
from app.models.research import TopicPlan
from app.models.user import User, UserRole, UserStatus

MENTOR_EMAIL = "mentor@imut.edu.cn"
PASSWORD = "Scia2026demo"

# 每个学生的演示数据清单：(email, 文献标题列表, 选题标题列表, 实验标题列表)
STUDENTS: dict[str, tuple[list[str], list[str], list[str]]] = {
    "member-a@imut.edu.cn": (
        [
            "激光粉末床熔融工艺参数对致密度的影响研究",
            "A Review of Residual Stress in Metal Additive Manufacturing",
            "选区激光熔化成形缺陷的形成机理与控制",
        ],
        ["激光功率与扫描速度对 SLA 试样致密度的协同优化", "残余应力在线监测方法研究"],
        ["200W-800mm/s 工艺窗口验证实验", "不同扫描策略下的致密度对比"],
    ),
    "member-b@imut.edu.cn": (
        ["选区激光熔化专用合金粉末的研制进展"],
        ["粉末粒径分布对熔池稳定性的影响"],
        ["粉末回收次数对拉伸性能的影响"],
    ),
}


def _get_or_create_user(
    db, *, email: str, role: UserRole, full_name: str
) -> tuple[User, bool]:
    """按邮箱查重，返回 (用户, 是否新建)。"""
    normalized = normalize_email(email)
    existing = db.scalar(select(User).where(User.email == normalized))
    if existing is not None:
        return existing, False
    user = User(
        email=normalized,
        username=normalized.split("@")[0],
        full_name=full_name,
        hashed_password=hash_password(PASSWORD),
        role=role.value,
        status=UserStatus.approved.value,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, True


def _seed_student_data(db, student: User) -> None:
    """给学生名下补演示数据；只补缺的，已有的不动。"""
    docs, topics, experiments = STUDENTS[student.email]

    existing_titles = set(
        db.scalars(select(Document.title).where(Document.owner_id == student.id)).all()
    )
    for i, title in enumerate(docs, start=1):
        if title in existing_titles:
            continue
        db.add(
            Document(
                title=title,
                source_type="manual",
                dedup_key=f"dedup-demo-{student.id.hex}-doc-{i}",
                owner_id=student.id,
                authors=[student.full_name or student.username],
                year=2026,
            )
        )

    existing_topic_titles = set(
        db.scalars(select(TopicPlan.title).where(TopicPlan.owner_id == student.id)).all()
    )
    for i, title in enumerate(topics, start=1):
        if title in existing_topic_titles:
            continue
        db.add(
            TopicPlan(
                owner_id=student.id,
                batch_id=uuid.uuid4(),
                seq=i,
                research_direction="激光熔覆与增材制造",
                title=title,
            )
        )

    existing_exp_titles = set(
        db.scalars(
            select(ExperimentRecord.title).where(ExperimentRecord.owner_id == student.id)
        ).all()
    )
    for i, title in enumerate(experiments, start=1):
        if title in existing_exp_titles:
            continue
        db.add(ExperimentRecord(owner_id=student.id, title=title))

    db.commit()


def main() -> int:
    db = SessionLocal()
    try:
        mentor, created_m = _get_or_create_user(
            db, email=MENTOR_EMAIL, role=UserRole.mentor, full_name="王导师"
        )
        print(f"[导师] {MENTOR_EMAIL} {'新建' if created_m else '已存在'}（id={str(mentor.id)[:8]}…）")

        total_new = 0
        for email in STUDENTS:
            student, created_s = _get_or_create_user(db, email=email, role=UserRole.member, full_name="演示学生")
            if student.email not in STUDENTS:
                continue
            # 绑定师生关系：直接覆写，保证幂等（换导师也走这里）
            student.mentor_id = mentor.id
            db.commit()
            before = (
                db.scalar(select(Document.id).where(Document.owner_id == student.id).limit(1))
                is not None
            )
            _seed_student_data(db, student)
            doc_n = len(
                db.scalars(select(Document.id).where(Document.owner_id == student.id)).all()
            )
            topic_n = len(
                db.scalars(select(TopicPlan.id).where(TopicPlan.owner_id == student.id)).all()
            )
            exp_n = len(
                db.scalars(
                    select(ExperimentRecord.id).where(ExperimentRecord.owner_id == student.id)
                ).all()
            )
            tag = "新建" if created_s else "已存在"
            if not before:
                total_new += 1
            print(
                f"[学生] {email} {tag} → 已挂到导师名下；"
                f"当前数据：文献 {doc_n} / 选题 {topic_n} / 实验 {exp_n}"
            )

        print("[完成] 演示账号：mentor@imut.edu.cn / Scia2026demo（role=mentor，已审核）")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
