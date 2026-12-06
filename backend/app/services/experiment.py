"""实验记录的业务逻辑（菜单 #6 左栏）。"""

from __future__ import annotations

import uuid

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.experiment import ExperimentRecord, ExperimentRecordStatus
from app.models.user import User, UserRole
from app.schemas.experiment import ExperimentCreate, ExperimentUpdate

logger = logging.getLogger(__name__)

_VALID_STATUS = {s.value for s in ExperimentRecordStatus}


def _is_admin(user: User) -> bool:
    """管理员可看全部记录（与 achievements 的口径一致）。

    只作用于「读」：admin 能看别人的实验便于汇总演示，
    但写操作仍严格要求 owner，避免误改他人数据。
    """
    return user.role == UserRole.admin


def _build_metrics_key(metrics: list[dict[str, Any]]) -> dict[str, Any]:
    """从 metrics 生成归一化检索键。

    只收数值型，名称去空白。对比页靠它做等值匹配，所以键必须稳定。
    """
    key: dict[str, Any] = {}
    for item in metrics:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        value = item.get("value")
        if not name or value is None:
            continue
        if isinstance(value, (int, float)):
            key[name] = value
        else:
            try:
                key[name] = float(str(value).strip())
            except ValueError:
                # 非数值指标不进检索键，避免和文献里的数值对不上
                continue
    return key


def _to_payload(model: ExperimentCreate | ExperimentUpdate) -> dict[str, Any]:
    """把 Pydantic 模型转成可写库的 dict，并把 MetricItem 摊平。"""
    data = model.model_dump(exclude_unset=True)

    if "metrics" in data and data["metrics"] is not None:
        data["metrics"] = [
            m if isinstance(m, dict) else m.model_dump() for m in data["metrics"]
        ]
    if "status" in data and data["status"] is not None:
        if data["status"] not in _VALID_STATUS:
            raise ApiError(422, "INVALID_STATUS", f"状态必须是 {sorted(_VALID_STATUS)} 之一")
    return data


def create_record(db: Session, *, user: User, payload: ExperimentCreate) -> ExperimentRecord:
    """新增一条实验记录。metrics_key 没传时由后端生成。"""
    data = _to_payload(payload)

    if not data.get("metrics_key"):
        data["metrics_key"] = _build_metrics_key(data.get("metrics") or [])

    record = ExperimentRecord(owner_id=user.id, **data)
    db.add(record)
    db.commit()
    db.refresh(record)

    logger.info("新增实验记录 id=%s owner=%s", record.id, user.id)
    return record


def _project_condition(project_id: uuid.UUID | None, uncategorized: bool):
    """课题过滤条件。抽成小函数是为了让 stmt 与 count_stmt 用**同一个对象**，
    避免两处各写一遍而写歪（这是本仓库出现过的「总数不符」类缺陷根源）。"""
    from app.services import project_scope

    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    if pid is not None:
        return ExperimentRecord.project_id == pid
    if only_unc:
        return ExperimentRecord.project_id.is_(None)
    return None


def list_records(
    db: Session,
    *,
    user: User,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
    project_id: uuid.UUID | None = None,
    uncategorized: bool = False,
) -> tuple[list[ExperimentRecord], int]:
    """按创建时间倒序分页列出实验记录。

    普通用户只看自己的；管理员看全部（便于汇总演示）。

    课题过滤的三态语义见 `services/project_scope`。**必须同时作用于 stmt 与
    count_stmt** —— 只过滤前者会得到「共 9 条，列出 3 条」，分页器按 total
    算页数就会多出空页。
    """
    stmt = select(ExperimentRecord)
    count_stmt = select(func.count()).select_from(ExperimentRecord)
    if not _is_admin(user):
        stmt = stmt.where(ExperimentRecord.owner_id == user.id)
        count_stmt = count_stmt.where(ExperimentRecord.owner_id == user.id)

    if status:
        if status not in _VALID_STATUS:
            raise ApiError(422, "INVALID_STATUS", f"状态必须是 {sorted(_VALID_STATUS)} 之一")
        stmt = stmt.where(ExperimentRecord.status == status)
        count_stmt = count_stmt.where(ExperimentRecord.status == status)

    project_cond = _project_condition(project_id, uncategorized)
    if project_cond is not None:
        stmt = stmt.where(project_cond)
        count_stmt = count_stmt.where(project_cond)

    total = db.execute(count_stmt).scalar_one()
    stmt = (
        stmt.order_by(ExperimentRecord.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.execute(stmt).scalars().all())
    return items, total


def get_record(db: Session, *, user: User, record_id: UUID) -> ExperimentRecord:
    """取单条用于**写**操作：不是自己的就当作不存在。

    写路径（编辑 / 删除 / 增删图表）必须严格按 owner 判定，
    连 admin 也不例外——`_is_admin` 的注释写明了它只作用于读。
    读路径请用 `get_visible_record`。
    """
    record = db.get(ExperimentRecord, record_id)
    if record is None or record.owner_id != user.id:
        raise ApiError(404, "EXPERIMENT_NOT_FOUND", "实验记录不存在")
    return record


def get_visible_record(db: Session, *, user: User, record_id: UUID) -> ExperimentRecord:
    """取单条用于**读**操作：admin 可读全部，其他人只能读自己的。

    为什么单独一个函数：`get_record` 被读写两条路径共用，
    若在它里面加 admin 例外，admin 就同时获得了改别人数据的权限。
    这里与 `list_records` 的可见性口径保持一致——
    列表里能看到的记录，详情/对比/分析也必须能打开，否则会出现
    「列表有这条、点进去 404」的错位。
    """
    record = db.get(ExperimentRecord, record_id)
    if record is None:
        raise ApiError(404, "EXPERIMENT_NOT_FOUND", "实验记录不存在")
    if record.owner_id != user.id and not _is_admin(user):
        raise ApiError(404, "EXPERIMENT_NOT_FOUND", "实验记录不存在")
    return record


def update_record(
    db: Session, *, user: User, record_id: UUID, payload: ExperimentUpdate
) -> ExperimentRecord:
    """编辑实验记录。改了 metrics 而没给 metrics_key 时，自动重算。"""
    record = get_record(db, user=user, record_id=record_id)
    data = _to_payload(payload)

    if "metrics" in data and "metrics_key" not in data:
        data["metrics_key"] = _build_metrics_key(data["metrics"] or [])

    for field, value in data.items():
        setattr(record, field, value)

    db.commit()
    db.refresh(record)
    logger.info("更新实验记录 id=%s", record.id)
    return record


def delete_record(db: Session, *, user: User, record_id: UUID) -> None:
    """删除实验记录，并清理它挂的图表文件。

    为什么必须清：图表按 `experiment-figures/{record_id}/` 存，
    记录删了之后这些文件再没有任何入口能访问到，不清就永远留在磁盘上。

    为什么清理失败不能阻断删除：数据库记录是用户的**主操作对象**，
    磁盘文件是附带产物。清理出错顶多留几个孤儿文件（可事后批量清），
    但异常冒出去会让用户看到「删不掉」并反复重试。
    这里连 `SystemExit` 也接住——开发机的安全删除沙箱会抛它。
    """
    # 局部导入：experiment_figure 反过来要 import 本模块（取记录、验权限），
    # 放顶部会形成循环导入。
    from app.services.experiment_figure import clear_figures

    record = get_record(db, user=user, record_id=record_id)
    try:
        clear_figures(record_id)
    except (OSError, SystemExit) as exc:
        logger.warning("清理实验记录 %s 的图表失败，继续删除：%s", record_id, exc)

    db.delete(record)
    db.commit()
    logger.info("删除实验记录 id=%s", record_id)
