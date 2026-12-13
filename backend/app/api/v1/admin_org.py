"""机构管理接口（M3-3，2026-12-13）：列表、导出、删除。

## 为什么单独一个文件，而不是塞进 admin.py

`admin.py` 的主题是「账号审核 + 审计日志」（日常运营），
这里的主题是「一所学校进/出系统」（低频、不可逆、要备份）。
两类操作的风险等级差很远，混在一起容易让人以为 purge 和「通过审核」同级。

## 三个接口都只给超管

`require_admin` 只认 `UserRole.admin`（超管），`org_admin`（校管）进不来。
理由：purge 一个机构会删掉整所学校的数据，**校管不能删自己所在学校** ——
那等于让客户自己拆库。校管能做的机构级操作只有「导出本校数据」，
将来要放开时单独加一个 `POST /organizations/me/export`，不走这里。

## purge 的二次确认不是装饰

`PurgeRequest.confirm_name` 必须**逐字等于**机构名。这不是「再点一次确定」，
而是要求操作者抄写一遍目标名 —— 抄写这个动作本身会让人确认自己删的是哪一所。
多机构上线后，两个名字相似的学校（如「内蒙古财经大学」/「内蒙古财经大学职业学院」）
靠点击确认是分不清的。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction
from app.models.document import Document
from app.models.organization import Organization
from app.models.user import User
from app.services import org_lifecycle
from app.services.audit import record_audit

router = APIRouter(prefix="/admin/organizations", tags=["机构管理（超管）"])


class OrganizationPublic(BaseModel):
    id: uuid.UUID
    name: str
    slug: str | None
    is_default: bool
    user_count: int
    document_count: int
    created_at: str | None


class OrganizationList(BaseModel):
    items: list[OrganizationPublic]
    total: int


class PurgeRequest(BaseModel):
    confirm_name: str = Field(
        description="必须逐字等于机构名，抄写一遍才允许删（防止删错学校）",
    )


def _org_stats(db: Session, org_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    """一次算出每个机构的「用户数 / 文献数」。

    分两条 group by 查询，不做 N+1 —— 机构数量少，但把两次数清写成
    「每个机构各查两次」会让这个列表页在机构变多时线性变慢。
    """
    if not org_ids:
        return {}
    users = dict(
        db.execute(
            select(User.org_id, func.count()).where(User.org_id.in_(org_ids)).group_by(User.org_id)
        ).all()
    )
    # 文献的机构归属从所有者推导（与 `library.visible_condition` 同一条口径）
    docs = dict(
        db.execute(
            select(User.org_id, func.count())
            .select_from(Document)
            .join(User, User.id == Document.owner_id)
            .where(User.org_id.in_(org_ids), Document.deleted_at.is_(None))
            .group_by(User.org_id)
        ).all()
    )
    return {oid: (int(users.get(oid, 0)), int(docs.get(oid, 0))) for oid in org_ids}


@router.get("", response_model=OrganizationList, summary="机构列表（含用户数与文献数）")
def list_organizations(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> OrganizationList:
    orgs = list(db.scalars(select(Organization).order_by(Organization.created_at)).all())
    stats = _org_stats(db, [o.id for o in orgs])
    items = [
        OrganizationPublic(
            id=o.id,
            name=o.name,
            slug=o.slug,
            is_default=bool(o.is_default),
            user_count=stats.get(o.id, (0, 0))[0],
            document_count=stats.get(o.id, (0, 0))[1],
            created_at=o.created_at.isoformat() if o.created_at else None,
        )
        for o in orgs
    ]
    return OrganizationList(items=items, total=len(items))


def _get_org(db: Session, org_id: uuid.UUID) -> Organization:
    org = db.get(Organization, org_id)
    if org is None:
        raise ApiError(404, "ORGANIZATION_NOT_FOUND", "机构不存在")
    return org


@router.get(
    "/{org_id}/export",
    summary="导出机构全部业务数据（JSON）",
    response_class=JSONResponse,
)
def export_organization(
    org_id: uuid.UUID,
    request: Request,
    download: bool = Query(default=True, description="true 时作为附件下载"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """导出为 JSON。**只含元数据与文件键，不含 PDF 原件**（理由见 `org_lifecycle`）。"""
    org = _get_org(db, org_id)
    payload = org_lifecycle.export_org(db, org)

    record_audit(
        db,
        action=AuditAction.organization_export,
        actor=admin,
        target_type="organization",
        target_id=str(org.id),
        detail={"name": org.name, "table_counts": payload["table_counts"]},
        request=request,
    )

    headers = {}
    if download:
        stamp = payload["exported_at"][:19].replace(":", "").replace("-", "")
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (org.slug or "org"))[:40]
        # 文件名用 ASCII：Content-Disposition 里的非 ASCII 需要 RFC 5987 编码，
        # 而各浏览器实现不一致。slug 是 ASCII，够用。
        headers["Content-Disposition"] = f'attachment; filename="org-{safe}-{stamp}.json"'
    return JSONResponse(content=payload, headers=headers)


@router.post("/{org_id}/purge", summary="删除机构及其全部业务数据（不可逆，先自动备份）")
def purge_organization(
    org_id: uuid.UUID,
    payload: PurgeRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """删除一个机构的全部业务数据。**会先写备份文件，备份失败就不删。**

    ## 为什么禁止删默认机构

    `is_default=1` 是「注册用户默认落到哪」的答案。删掉它之后新用户
    `org_id` 为 NULL → `org_condition` 返回恒假 → 注册进来什么都看不到，
    而审核员也看不出问题在哪（详见 `auth._default_org_id` 的注释）。
    要删就先改默认机构，这是一个必须人工做的决定，不是顺手能撤销的操作。
    """
    org = _get_org(db, org_id)

    if payload.confirm_name.strip() != (org.name or "").strip():
        raise ApiError(
            400,
            "PURGE_CONFIRM_MISMATCH",
            f"确认名不匹配。要删除「{org.name}」，请在 confirm_name 里逐字抄写这个名称",
        )

    if org.is_default:
        raise ApiError(
            400,
            "PURGE_DEFAULT_ORG",
            "不能删除默认机构（新注册用户会落到这里）。请先把另一所设为默认机构",
        )

    report = org_lifecycle.purge_org(db, org)

    record_audit(
        db,
        action=AuditAction.organization_purge,
        actor=admin,
        target_type="organization",
        target_id=str(org.id),
        reason=payload.confirm_name,
        detail={
            "name": report["organization"]["name"],
            "user_count": report["user_count"],
            "backup_file": report["backup_file"],
            "deleted": report["deleted"],
            "files": report["files"],
        },
        request=request,
    )
    return report
