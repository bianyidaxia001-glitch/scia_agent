"""研究方向的业务逻辑（CRUD + 计数 + 批量改归属）。

## 权限口径与文献一致

只操作 `owner_id = 当前用户` 的行。别人的方向对你**不存在**（返回 404，不是 403）——
403 会泄露「这个 id 确实存在」，404 不泄露。文献接口也是这么做的。

## 删除方向不删文献

`documents.project_id` 是普通可空列（SQLite 不强制外键），所以删除时必须显式置空。
不依赖数据库 `ON DELETE SET NULL` 的理由：
1. SQLite 默认 `PRAGMA foreign_keys=OFF`，靠不住；
2. 写在应用层才能被单元测试守住，换库行为也一致。

## 计数一次查完，不要 N+1

列表页要显示每个方向的文献数。逐条 `count()` 是 N 次查询；这里用一条
`GROUP BY project_id` 拿全量分布，再在 Python 里对齐 —— 方向数量在十量级，
一次聚合查询的成本可以忽略。
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.document import Document
from app.models.project import ResearchProject
from app.models.user import User
from app.schemas.project import ProjectCreate, ProjectUpdate


def list_projects(db: Session, user: User) -> tuple[list[ResearchProject], list[int], int]:
    """返回（方向列表, 各方向文献数, 未分类文献数）。

    三个返回值一起给，是为了让路由层一次组装出 `ProjectList`，
    不用再发第二次聚合查询。
    """
    projects = list(
        db.scalars(
            select(ResearchProject)
            .where(ResearchProject.owner_id == user.id)
            .order_by(ResearchProject.is_archived, ResearchProject.created_at)
        )
    )

    # 只统计「当前用户可见」的文献：与 /documents 的可见性口径保持一致，
    # 否则切换条上的数字会比列表里的行数多（team/public 的他人文献）
    from app.services.library import visible_condition  # noqa: PLC0415 - 避免循环导入

    rows = db.execute(
        select(Document.project_id, func.count())
        .where(visible_condition(user))
        .group_by(Document.project_id)
    ).all()

    counts: dict[uuid.UUID | None, int] = {pid: n for pid, n in rows}
    per_project = [counts.get(p.id, 0) for p in projects]
    uncategorized = counts.get(None, 0)
    return projects, per_project, uncategorized


def create_project(db: Session, user: User, payload: ProjectCreate) -> ResearchProject:
    name = payload.name.strip()
    if not name:
        raise ApiError(422, "PROJECT_NAME_EMPTY", "方向名不能为空")

    exists = db.scalar(
        select(ResearchProject).where(
            ResearchProject.owner_id == user.id,
            ResearchProject.name == name,
        )
    )
    if exists is not None:
        raise ApiError(409, "PROJECT_NAME_TAKEN", f"已存在同名方向：{name}")

    project = ResearchProject(
        owner_id=user.id,
        name=name,
        subject=payload.subject,
        description=payload.description,
        color=payload.color,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _get_owned(db: Session, user: User, project_id: uuid.UUID) -> ResearchProject:
    project = db.scalar(
        select(ResearchProject).where(
            ResearchProject.id == project_id,
            ResearchProject.owner_id == user.id,
        )
    )
    if project is None:
        # 409/403 会泄露存在性，这里统一 404
        raise ApiError(404, "PROJECT_NOT_FOUND", "研究方向不存在")
    return project


def update_project(
    db: Session, user: User, project_id: uuid.UUID, payload: ProjectUpdate
) -> ResearchProject:
    project = _get_owned(db, user, project_id)

    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is not None:
        new_name = data["name"].strip()
        if not new_name:
            raise ApiError(422, "PROJECT_NAME_EMPTY", "方向名不能为空")
        clash = db.scalar(
            select(ResearchProject).where(
                ResearchProject.owner_id == user.id,
                ResearchProject.name == new_name,
                ResearchProject.id != project.id,
            )
        )
        if clash is not None:
            raise ApiError(409, "PROJECT_NAME_TAKEN", f"已存在同名方向：{new_name}")
        data["name"] = new_name

    for key, value in data.items():
        setattr(project, key, value)
    db.commit()
    db.refresh(project)
    return project


def delete_project(db: Session, user: User, project_id: uuid.UUID) -> int:
    """删除方向，把它的文献退回未分类。返回退回的文献数。

    这是「删方向不删数据」的落点：先置空归属，再删方向，两步在同一事务里。
    """
    project = _get_owned(db, user, project_id)

    moved = db.execute(
        update(Document)
        .where(Document.project_id == project.id)
        .values(project_id=None)
    ).rowcount or 0

    db.delete(project)
    db.commit()
    return int(moved)


def batch_assign(
    db: Session, user: User, document_ids: list[uuid.UUID], project_id: uuid.UUID | None
) -> tuple[int, int]:
    """批量改归属。返回（成功条数, 跳过条数）。

    只改属于当前用户的文献；别人的、不存在的都计入 skipped，不报错 ——
    批量操作里因为一条越权就整体失败，会让用户反复试。
    """
    from app.services.library import visible_condition  # noqa: PLC0415

    if project_id is not None:
        _get_owned(db, user, project_id)  # 目标方向必须存在且是自己的

    rows = list(
        db.scalars(
            select(Document)
            .where(Document.id.in_(document_ids), visible_condition(user))
        )
    )
    for doc in rows:
        doc.project_id = project_id
    db.commit()
    return len(rows), len(document_ids) - len(rows)


def assign_after_import(
    db: Session, user: User, document_ids: list[uuid.UUID], project_id: uuid.UUID
) -> int:
    """导入/上传完成后把新文献归到指定方向。返回设置成功的条数。

    单独一个函数而不是复用 `batch_assign`：导入刚创建的文献必然属于当前用户，
    不需要再走一次可见性过滤；而且这里必须校验方向归属（否则可以把文献
    指向别人的方向，之后切换条里看不到）。
    """
    _get_owned(db, user, project_id)
    if not document_ids:
        return 0
    moved = db.execute(
        update(Document)
        .where(Document.id.in_(document_ids), Document.owner_id == user.id)
        .values(project_id=project_id)
    ).rowcount or 0
    db.commit()
    return int(moved)
