"""研究方向的业务逻辑（CRUD + 计数 + 批量改归属）。

## 权限口径：分「改方向本身」与「把文献归到方向」两件事

| 动作 | 谁能做 | 实现 |
|---|---|---|
| 看 / 筛选方向 | 同校所有人（方向是团队资产） | `list_projects` 按 `org_condition` |
| 改名 / 删除 / 归档方向 | 方向本人 或 有管理权（校管/超管） | `_get_owned`（`can_edit`） |
| **把（自己的）文献归到某个方向** | **同校任一方向**（含别人建的） | `_get_assignable` |
| 批量归属改到哪些文献 | **只改自己的文献**（`owner_id == user`） | `batch_assign` |

2026-12-21 终验改的两条（之前「归属」和「改名」共用 `_get_owned`，导致两个真问题）：

1. **团队方向对成员不可用**：演示库 6 个方向都是 admin 的 → 成员(member-a) 的
   「归到…」选哪个都 404「研究方向不存在」；从团队方向挪走再撤销，撤销也 404 回不去。
   可方向本来就是「读全量」的团队资产，成员把自己的文献归进去并不改别人的东西 →
   归属目标放宽到**同校可见的方向**（`_get_assignable`）；改名/删除仍只认本人或管理员。
2. **批量归属能改到别人的文献**：`batch_assign` 原来按 `visible_condition(user)` 选文献，
   而成员对同校的 `team` 可见文献是「看得见」的 → 实测 member-a 能把 admin 的 2 篇
   team 文献改到自己的方向里（`_verify_undo` 实测抓到的）。与 docstring「只改属于
   当前用户的文献」、与单篇修改的 `can_modify`（只能改自己上传的）都不一致 →
   改为 `Document.owner_id == user.id`，别人的一律计入 skipped。

别人的方向 / 文献对你**不存在**（404，不是 403）—— 403 会泄露存在性。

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
from app.models.achievement_script import AchievementScript
from app.models.document import Document
from app.models.experiment import ExperimentRecord
from app.models.paper import PaperDraft
from app.models.research import Achievement
from app.models.review import Review
from app.models.submission import SubmissionRecord
from app.models.project import ResearchProject
from app.models.user import User, UserRole
from app.schemas.project import ProjectCreate, ProjectUpdate


def list_projects(db: Session, user: User) -> tuple[list[ResearchProject], list[int], int]:
    """返回（方向列表, 各方向文献数, 未分类文献数）。

    **方向读全量，写仍限本人**（2026-11-22 修）：研究方向是团队资产，不是个人资产 ——
    原来按 `owner_id` 过滤，导致演示主账号 admin 名下没有任何方向，S1 的「按方向分区」
    在最常用的账号上完全看不见。而若反过来把 team 文献归到 admin 的方向，成员那边
    又会出现「文献归属到一个自己看不到的方向」的孤儿。

    所以读放宽：所有人都能看到全部方向；`document_count` 仍只统计**当前用户可见**的
    文献（与 `/documents` 的可见性口径一致），数字与点进去的列表永远对得上。
    写方向本身（改名/删除/归档）要求本人或管理员，见 `_get_owned`；
    把**自己的**文献归到方向只要求「同校可见」，见 `_get_assignable`（2026-12-21 改）。

    三个返回值一起给，是为了让路由层一次组装出 `ProjectList`，
    不用再发第二次聚合查询。
    """
    # 机构条件（M3，2026-12-13）：方向是"团队资产"，但团队边界是**学校**，
    # 不是"所有用户"。不给这里加条件的话，第二所学校会看到财大的 6 个研究方向 ——
    # 而方向名本身就会泄露"这所学校在做什么"。
    from app.services.org_scope import org_condition  # noqa: PLC0415 - 避免循环导入

    projects = list(
        db.scalars(
            select(ResearchProject)
            .where(org_condition(user, ResearchProject.owner_id))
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


def can_edit(user: User, project: ResearchProject) -> bool:
    """能否改名/删除/归档/把文献归进去：本人，或**同机构**的管理者。

    方向现在「本校可见」，但可见不等于可改 —— 别人建的方向只能看（除非是管理者）。

    ## 为什么机构要先判

    `org_admin` 能管本校一切，但跨机构什么都不能碰。旧实现只判
    `role == admin`（超管），加 `org_admin` 时若只写
    `role in (admin, org_admin)`，校管就能改**别的学校**的方向 ——
    因为这里拿到的 `project` 可能是任何机构的。

    所以顺序是：先确认同机构，再看角色。
    """
    from app.services.org_scope import has_admin_rights, same_org  # noqa: PLC0415

    if project.owner_id == user.id:
        return True
    if not has_admin_rights(user):
        return False
    # 管理者还要看机构：project 的归属由创建者的 org 决定
    return same_org(user, _project_org_id(project))


def _project_org_id(project: ResearchProject) -> uuid.UUID | None:
    """方向所属机构 = 创建者当前所属机构。

    与文献同一条口径（见 `0053` 迁移的 docstring）：不给每张表加冗余 org 列。
    代价是「创建者调岗，方向跟着走」—— 已记进 `已知限制.md`。
    """
    from sqlalchemy.orm import object_session  # noqa: PLC0415

    session = object_session(project)
    if session is None:
        return None
    from app.models.user import User  # noqa: PLC0415

    return session.execute(
        select(User.org_id).where(User.id == project.owner_id)
    ).scalar_one_or_none()


def _get_owned(db: Session, user: User, project_id: uuid.UUID) -> ResearchProject:
    project = db.get(ResearchProject, project_id)
    if project is None or not can_edit(user, project):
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


#: 挂了 project_id 的业务表（B2-9，2026-12-04）。
#:
#: 删方向时必须**逐张置空**，否则那批产出会指向一个已不存在的 project_id ——
#: 列表按课题过滤时它们永远查不出来，等于**静默丢失**。
#: 之所以要一张张列出来而不是靠数据库的 ON DELETE SET NULL：
#: SQLite 下本项目不加数据库级外键约束（理由见 0021 / 0024 迁移 docstring），
#: 写在应用层才能被测试守住。
_PROJECT_SCOPED_MODELS = (
    ("reviews", Review),
    ("paper_drafts", PaperDraft),
    ("experiment_records", ExperimentRecord),
    ("achievements", Achievement),
    ("submission_records", SubmissionRecord),
    # B5-25：讲解稿能按课题过滤，删课题就必须一起退回未分类。
    # 漏在这里的后果是「删了课题，那一版稿子还挂着已不存在的 project_id」——
    # 用户在任何课题下都看不到它，只有「全部」能看到，像是丢了。
    ("achievement_scripts", AchievementScript),
)


def delete_project(db: Session, user: User, project_id: uuid.UUID) -> dict[str, int]:
    """删除方向，把它的**文献与全部产出**退回未分类。

    这是「删方向不删数据」的落点：先逐表置空归属，再删方向，全在同一事务里。

    返回 `{表名: 退回条数}` —— 前端据此告知「3 篇文献、1 篇综述已退回未分类」，
    比只说「已删除」明确得多（用户会担心产出跟着没了）。
    """
    project = _get_owned(db, user, project_id)

    moved: dict[str, int] = {}
    for table, model in _PROJECT_SCOPED_MODELS:
        count = db.execute(
            update(model).where(model.project_id == project.id).values(project_id=None)
        ).rowcount or 0
        moved[table] = int(count)

    # 文献单独统计（它是最早就有 project_id 的表，前端一直用它报数）
    moved["documents"] = int(
        db.execute(
            update(Document).where(Document.project_id == project.id).values(project_id=None)
        ).rowcount
        or 0
    )

    db.delete(project)
    db.commit()
    return moved


def _get_assignable(db: Session, user: User, project_id: uuid.UUID) -> ResearchProject:
    """「归属目标」校验（2026-12-21 终验改）：同校可见的方向都能当归宿，不要求是自己的。

    与 `_get_owned`（改名/删除用，只认本人或管理员）分开的理由：
    把**自己的**文献归到一个团队方向，不改方向本身、也不改别人的数据；
    而方向本来就是读全量的团队资产 —— 演示库 6 个方向都归 admin，
    成员拿 `_get_owned` 一卡，「归到…」全是 404「研究方向不存在」。
    跨机构的 / 不存在的 → 仍 404（不泄露存在性）。
    """
    from app.services.org_scope import org_condition  # noqa: PLC0415 - 避免循环导入

    project = db.scalar(
        select(ResearchProject).where(
            ResearchProject.id == project_id,
            org_condition(user, ResearchProject.owner_id),
        )
    )
    if project is None:
        raise ApiError(404, "PROJECT_NOT_FOUND", "研究方向不存在")
    return project


def batch_assign(
    db: Session, user: User, document_ids: list[uuid.UUID], project_id: uuid.UUID | None
) -> tuple[int, int, list[tuple[uuid.UUID, uuid.UUID | None]]]:
    """批量改归属。返回（成功条数, 跳过条数, 改动前的归属）。

    只改属于当前用户的文献；别人的、不存在的都计入 skipped，不报错 ——
    批量操作里因为一条越权就整体失败，会让用户反复试。

    **2026-12-21 终验修**：上面这句原来与代码不符 —— 选文献用的是
    `visible_condition(user)`（成员的可见范围里有同校 admin 的 team 文献），
    于是 member-a 能把 admin 的 team 文献改到自己的方向（实测抓到）。
    现改为 `Document.owner_id == user.id`（与单篇修改的 `can_modify` 同口径）。

    第三个返回值是给前端「撤销」用的（P3-⑱）：记下每篇改之前属于哪个方向。
    撤销 = 按原值再批量提交一次。**必须在赋值前采集** ——
    先 `doc.project_id = x` 再读就全是新值了。
    """
    if project_id is not None:
        _get_assignable(db, user, project_id)  # 同校可见的方向都可以（含别人的）

    rows = list(
        db.scalars(
            select(Document).where(
                Document.id.in_(document_ids),
                Document.owner_id == user.id,
                Document.deleted_at.is_(None),
            )
        )
    )
    previous = [(doc.id, doc.project_id) for doc in rows]
    for doc in rows:
        doc.project_id = project_id
    db.commit()
    return len(rows), len(document_ids) - len(rows), previous


def assign_after_import(
    db: Session, user: User, document_ids: list[uuid.UUID], project_id: uuid.UUID
) -> int:
    """导入/上传完成后把新文献归到指定方向。返回设置成功的条数。

    单独一个函数而不是复用 `batch_assign`：导入刚创建的文献必然属于当前用户，
    不需要再走一次可见性过滤。目标方向用 `_get_assignable`（同校可见即可，
    团队方向成员也能导入即归类）。
    """
    _get_assignable(db, user, project_id)
    if not document_ids:
        return 0
    moved = db.execute(
        update(Document)
        .where(Document.id.in_(document_ids), Document.owner_id == user.id)
        .values(project_id=project_id)
    ).rowcount or 0
    db.commit()
    return int(moved)
