"""论文撰写与修改接口（菜单 #9）。

## 接口清单

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/papers` | 草稿列表（分页、按状态/关键词筛） |
| POST | `/papers` | 新建草稿，自动预置六章 |
| GET | `/papers/{id}` | 草稿详情（含章节概要，不含正文） |
| PATCH | `/papers/{id}` | 改标题/状态/目标期刊 |
| DELETE | `/papers/{id}` | 删草稿 |
| GET | `/papers/{id}/sections` | 全部章节（含正文） |
| GET | `/papers/sections/{sid}` | 单章详情（含正文） |
| PUT | `/papers/sections/{sid}` | 保存单章正文 |
| POST | `/papers/{id}/sections/generate` | 生成一章 |
| POST | `/papers/{id}/generate-all` | 生成多章（六章依次） |

## 路由顺序

`/papers/sections/{sid}` 与 `/papers/{draft_id}` 的路径段数不同（前者 2 段后者 1 段），
FastAPI 不会混淆；但为可读性仍把静态段多的路由写在前面。

## 关于「生成」的诚实性

生成结果一定带 `notice` 字段说明素材层次。现有文献库只有摘要级信息，
`results` 这类需要实测数据的章节在响应里会明确写「需作者补充本研究实测数据」。
接口不会因为模型给了个像样的段落就把 `material_level` 标成有全文依据。
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.paper import PaperStatus, SectionKind
from app.models.user import User
from app.schemas.paper import (
    PaperDraftCreateRequest,
    PaperDraftPage,
    PaperDraftPublic,
    PaperDraftUpdateRequest,
    PaperGenerateAllRequest,
    PaperGenerateAllResult,
    PaperSectionBrief,
    PaperSectionGenerateRequest,
    PaperSectionGenerateResult,
    PaperSectionPublic,
    PaperSectionUpsertRequest,
)
from app.services import paper as paper_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/papers", tags=["论文撰写与修改（菜单 #9）"])


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _to_brief(section) -> PaperSectionBrief:
    data = PaperSectionBrief.model_validate(section)
    data.char_count = len(section.content or "")
    return data


def _to_draft_public(db: Session, draft) -> PaperDraftPublic:
    sections = paper_service.get_sections(db, draft.id)
    data = PaperDraftPublic.model_validate(draft)
    data.owner_display_name = _owner_display(db, draft.owner_id)
    data.sections = [_to_brief(s) for s in sections]
    data.total_chars = paper_service.total_chars(sections)
    return data


def _to_generate_result(
    section, level, used_docs, notice
) -> PaperSectionGenerateResult:
    return PaperSectionGenerateResult(
        section=PaperSectionPublic.model_validate(section),
        material_level=level,
        used_documents=used_docs,
        notice=notice,
    )


# --------------------------------------------------------------------------
# 草稿
# --------------------------------------------------------------------------


@router.get(
    "/meta/section-kinds",
    summary="可生成章节类型与顺序",
)
def section_kinds(
    user: User = Depends(get_current_user),
) -> dict[str, list[dict[str, str]]]:
    """前端建章节选择器时用，避免前后端各自硬编码顺序。

    必须声明在 `/{draft_id}` 之前，否则 "meta" 会被当成 draft_id 解析而 422。

    虽然返回的是静态枚举、不含任何用户数据，仍要求登录：
    整个 `/papers` 前缀共用一套鉴权口径，留一个公开例外容易被误以为其他接口也可匿名访问，
    而本接口的调用场景必然在已登录页面内，加鉴权零成本。
    """
    return {
        "generatable": [
            {
                "value": kind.value,
                "label": paper_service.DEFAULT_SECTION_TITLES.get(kind, kind.value),
            }
            for kind in paper_service.GENERATABLE_ORDER
        ],
        "all": [{"value": k.value, "label": k.value} for k in SectionKind],
    }


@router.get("", response_model=PaperDraftPage, summary="论文草稿列表")
def list_papers(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: PaperStatus | None = Query(
        default=None, alias="status", description="按状态筛选"
    ),
    q: str | None = Query(default=None, max_length=200, description="标题关键词"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperDraftPage:
    """列草稿。普通用户只看到自己的，管理员看到全部。"""
    drafts, total = paper_service.list_drafts(
        db, user, page=page, page_size=page_size, status=status_filter, keyword=q
    )
    return PaperDraftPage(
        items=[_to_draft_public(db, d) for d in drafts],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=PaperDraftPublic,
    status_code=status.HTTP_201_CREATED,
    summary="新建论文草稿",
)
def create_paper(
    payload: PaperDraftCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperDraftPublic:
    """新建草稿并预置六章空章节，前端章节树即刻可用。"""
    draft = paper_service.create_draft(db, user, payload)
    logger.info("用户 %s 新建论文草稿 %s", user.id, draft.id)
    return _to_draft_public(db, draft)


@router.get("/{draft_id}", response_model=PaperDraftPublic, summary="论文草稿详情")
def get_paper(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperDraftPublic:
    """详情只带章节概要（标题/字数），正文通过 `/sections` 或单章接口取。"""
    draft = paper_service.get_owned_draft(db, draft_id, user)
    return _to_draft_public(db, draft)


@router.patch("/{draft_id}", response_model=PaperDraftPublic, summary="修改论文草稿")
def update_paper(
    draft_id: uuid.UUID,
    payload: PaperDraftUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperDraftPublic:
    draft = paper_service.get_owned_draft(db, draft_id, user)
    draft = paper_service.update_draft(db, draft, payload)
    return _to_draft_public(db, draft)


@router.delete(
    "/{draft_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除论文草稿",
)
def delete_paper(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    draft = paper_service.get_owned_draft(db, draft_id, user)
    paper_service.delete_draft(db, draft)
    logger.info("用户 %s 删除论文草稿 %s", user.id, draft_id)


# --------------------------------------------------------------------------
# 章节
# --------------------------------------------------------------------------


@router.get(
    "/{draft_id}/sections",
    response_model=list[PaperSectionPublic],
    summary="论文全部章节（含正文）",
)
def list_sections(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[PaperSectionPublic]:
    """按 order_index 升序返回全部章节。章节数在十量级，一次取回不构成压力。"""
    draft = paper_service.get_owned_draft(db, draft_id, user)
    sections = paper_service.get_sections(db, draft.id)
    return [PaperSectionPublic.model_validate(s) for s in sections]


@router.get(
    "/sections/{section_id}",
    response_model=PaperSectionPublic,
    summary="单章详情（含正文）",
)
def get_section(
    section_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperSectionPublic:
    section = paper_service.get_owned_section(db, section_id, user)
    return PaperSectionPublic.model_validate(section)


@router.put(
    "/sections/{section_id}",
    response_model=PaperSectionPublic,
    summary="保存章节正文",
)
def save_section(
    section_id: uuid.UUID,
    payload: PaperSectionUpsertRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperSectionPublic:
    """保存正文，revision +1。

    传 `expected_revision` 时做乐观并发：若已被别处改过则返回 409，
    避免两个标签页互相覆盖。不传则强制保存。
    """
    section = paper_service.get_owned_section(db, section_id, user)
    section = paper_service.save_section(
        db,
        section,
        content=payload.content,
        title=payload.title,
        expected_revision=payload.expected_revision,
    )
    return PaperSectionPublic.model_validate(section)


# --------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------


@router.post(
    "/{draft_id}/sections/generate",
    response_model=PaperSectionGenerateResult,
    summary="生成单个章节",
)
def generate_section(
    draft_id: uuid.UUID,
    payload: PaperSectionGenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperSectionGenerateResult:
    """生成一章并落库。

    响应中的 `material_level` 与 `notice` 如实说明本章依据的素材层次：
    现有文献库只有摘要级信息，需要实测数据的章节会被标为未取得数据。
    大模型未配置时返回 503，不会用规则拼凑内容冒充模型输出。
    """
    draft = paper_service.get_owned_draft(db, draft_id, user)
    section, level, used_docs, notice = paper_service.generate_section(
        db,
        user,
        draft,
        kind=payload.section_kind,
        instruction=payload.instruction,
        document_ids=payload.document_ids,
        max_documents=payload.max_documents,
    )
    return _to_generate_result(section, level, used_docs, notice)


@router.post(
    "/{draft_id}/generate-all",
    response_model=PaperGenerateAllResult,
    summary="一键生成多章（默认六章）",
)
def generate_all(
    draft_id: uuid.UUID,
    payload: PaperGenerateAllRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperGenerateAllResult:
    """依次生成多章。

    单章失败不中断其余章节，失败原因在 `failed` 里逐条返回，
    前端可以提示「第 3 章生成失败，其余已完成」而不是整篇作废。
    唯一例外是大模型未配置（503）—— 那种情况后面几章也必定失败，直接整体报错。
    """
    draft = paper_service.get_owned_draft(db, draft_id, user)
    kinds = payload.include_sections or list(paper_service.GENERATABLE_ORDER)
    if not kinds:
        raise ApiError(400, "NO_SECTION_SELECTED", "至少选择一章")

    generated, failed = paper_service.generate_all(
        db,
        user,
        draft,
        kinds=kinds,
        instruction=payload.instruction,
        document_ids=payload.document_ids,
    )
    return PaperGenerateAllResult(
        draft_id=draft.id,
        generated=[_to_generate_result(*item) for item in generated],
        failed=failed,
    )
