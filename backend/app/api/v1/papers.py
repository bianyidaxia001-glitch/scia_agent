"""论文撰写与修改接口（菜单 #9）。

## 接口清单

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/papers` | 草稿列表（分页、按状态/关键词筛） |
| POST | `/papers` | 新建草稿，自动预置正文章 + 参考文献章 |
| GET | `/papers/{id}` | 草稿详情（含章节概要，不含正文） |
| PATCH | `/papers/{id}` | 改标题/状态/目标期刊 |
| DELETE | `/papers/{id}` | 删草稿 |
| GET | `/papers/{id}/sections` | 全部章节（含正文） |
| GET | `/papers/sections/{sid}` | 单章详情（含正文） |
| PUT | `/papers/sections/{sid}` | 保存单章正文 |
| POST | `/papers/{id}/sections/generate` | 生成一章 |
| POST | `/papers/{id}/generate-all` | 生成多章（可生成章依次） |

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
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.services.rich_text import plain_chars
from app.models.audit import AuditAction, AuditResult
from app.models.job import JobKind, JobStatus
from app.models.paper import PaperStatus, SectionKind
from app.models.user import User
from app.schemas.job import JobAccepted
from app.schemas.paper import (
    CitationAddRequest,
    CitationAuditResult,
    CitationReformatResult,
    CitationRemoveResult,
    CitationRenumberResult,
    PaperDraftCreateRequest,
    PaperDraftPage,
    PaperDraftPublic,
    PaperDraftUpdateRequest,
    PaperExportAvailability,
    PaperGenerateAllRequest,
    PaperGenerateAllResult,
    PaperSectionPublic,
    PaperSectionVersionPage,
    PaperSectionVersionPublic,
    PaperTemplatePage,
    PaperTemplatePublic,
    PaperRewriteRequest,
    PaperRewriteResult,
    PaperSectionBrief,
    PaperSectionCompleteRequest,
    PaperSectionGenerateRequest,
    PaperSectionGenerateResult,
    PaperSectionUpsertRequest,
    PaperSectionsReorderRequest,
)
from app.services import project_scope
from app.services import job_runner
from app.services import jobs as jobs_service
from app.services import (
    library,
    paper as paper_service,
    paper_export,
    paper_stats,
    paper_version,
)
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/papers", tags=["论文撰写与修改（菜单 #9）"])


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _to_brief(section) -> PaperSectionBrief:
    data = PaperSectionBrief.model_validate(section)
    # 字数口径统一走 rich_text：富文本直接 len 会把 <p> 标签算进去（B4-11）
    data.char_count = plain_chars(section.content)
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


#: job.error_code → HTTP 状态码（同步模式要翻回改造前的状态码）。
#: 漏一个码的后果很具体：以前 503 会提示「去配模型」，翻错成 502 就变成
#: 「稍后重试」—— 用户会一直重试一个永远不会成功的任务。
_PAPER_ERROR_STATUS: dict[str, int] = {
    "LLM_NOT_CONFIGURED": 503,
    "LLM_NETWORK": 504,
    "PAPER_NOT_FOUND": 404,
    "NO_SECTION_SELECTED": 400,
    "SECTION_NOT_GENERATABLE": 400,
    "LLM_EMPTY_BODY": 502,
}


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
    project_id: uuid.UUID | None = Query(
        default=None, description="只看该课题的草稿；不传 = 全部"
    ),
    uncategorized: bool = Query(default=False, description="只看未分类（未归任何课题）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperDraftPage:
    """列草稿。普通用户只看到自己的，管理员看到全部。可按课题过滤。"""
    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    drafts, total = paper_service.list_drafts(
        db,
        user,
        page=page,
        page_size=page_size,
        status=status_filter,
        keyword=q,
        project_id=pid,
        uncategorized=only_unc,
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
    """新建草稿并预置正文章节 + 参考文献章，前端章节树即刻可用。"""
    draft = paper_service.create_draft(db, user, payload)
    logger.info("用户 %s 新建论文草稿 %s", user.id, draft.id)
    return _to_draft_public(db, draft)


# --------------------------------------------------------------------------
# 版式模板（B4-9）
# --------------------------------------------------------------------------
#
# **路径要在 `/{draft_id}` 之前**：`/papers/templates` 与 `/papers/{draft_id}`
# 段数相同，FastAPI 按声明顺序匹配。若把 `templates` 声明在后面，
# 它会被 `{draft_id}` 抢走 —— 表现为「请求模板列表返回 PAPER_NOT_FOUND」
# 或 422「templates 不是合法 UUID」，而两边代码都看不出问题。
# （本文件已有的静态段 `/sections/...` 同样在 `{draft_id}` 之前。）


@router.get(
    "/templates",
    response_model=PaperTemplatePage,
    summary="可选版式模板（B4-9）",
)
def list_paper_templates(
    user: User = Depends(get_current_user),  # noqa: ARG001 - 只用于登录校验（2026-12-21，P3-6）
) -> PaperTemplatePage:
    """三套内置模板的完整参数。

    前端用它做两件事：① 模板选择界面；② 预览分屏的版式换算（B4-10）。
    **不要在前端另写一份尺寸** —— 那会让预览与导出的 Word 分叉且不报错。

    2026-12-21：补登录依赖（原来是公开接口）。口径统一为「除登录/注册与探针外都要登录」；
    前端只在登录后的论文页调它（axios 自带令牌），对页面无影响。
    """
    from app.services import paper_template as tpl

    return PaperTemplatePage(
        items=[PaperTemplatePublic.model_validate(item) for item in tpl.list_templates()],
        default_key=tpl.DEFAULT_TEMPLATE_KEY,
    )


@router.get(
    "/{draft_id}/stats",
    summary="写作统计：今日增量 + 连续天数 + 每日曲线（B5）",
)
def get_paper_stats(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """从版本历史聚合。

    ## 口径：今日增量 = 今日末状态 - 今日首快照

    按章节分别算再相加。逐条做差会把「删掉自己不要的一段」也算成增长，
    而净变化为负时如实显示负数 —— 删了 800 字也是今天的工作。

    参考文献不计入（它由引用池生成，算进去是虚报）。
    """
    draft = paper_service.get_owned_draft(db, draft_id, user)
    return paper_stats.build_stats(db, draft_id=draft.id)


# 静态段必须声明在 `/{draft_id}` **之前**：FastAPI 按声明顺序匹配，
# `/papers/citation-styles` 会先撞上 `/{draft_id}` 并被当成 UUID 解析 →
# `VALIDATION_ERROR: draft_id 不是 UUID`。这与 `renumber` 那条注释是同一个坑。
@router.get(
    "/citation-styles",
    summary="可用的引用样式清单（A2）",
)
def list_citation_styles(
    user: User = Depends(get_current_user),  # noqa: ARG001 - 只用于登录校验（2026-12-21，P3-6）
) -> list[dict[str, str]]:
    """样式清单由后端提供，加一种样式只改 `citation_format.STYLE_LABELS` 一处。

    前端下拉直接渲染这个列表 —— 硬编码在前端的话，加样式要改两个仓库
    （后端格式化器 + 前端数组），而漏改前端时的表现是「后端支持但界面上没有」，
    属于典型的「做了但接不上」。

    2026-12-21：补登录依赖（同 `/templates`，P3-6）。
    """
    from app.services import citation_format as _cf

    return [{"value": key, "label": label} for key, label in _cf.STYLE_LABELS.items()]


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


@router.post(
    "/{draft_id}/sections/order",
    response_model=list[PaperSectionPublic],
    summary="重排章节顺序（B2）",
)
def reorder_sections(
    draft_id: uuid.UUID,
    payload: PaperSectionsReorderRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[PaperSectionPublic]:
    """按 payload 里的顺序重排，返回重排后的全部章节。

    要求 `section_ids` 恰好覆盖该稿全部章节 —— 只传一部分时无法区分
    「保持原位」与「被漏掉」。参考文献必须在最后。
    """
    draft = paper_service.get_owned_draft(db, draft_id, user)
    sections = paper_service.reorder_sections(db, draft, payload.section_ids)
    return [PaperSectionPublic.model_validate(s) for s in sections]


@router.patch(
    "/sections/{section_id}/complete",
    response_model=PaperSectionPublic,
    summary="标记章节已定稿 / 退回草稿（B3）",
)
def set_section_complete(
    section_id: uuid.UUID,
    payload: PaperSectionCompleteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperSectionPublic:
    """只改 `is_complete`，不动 revision、不动 updated_at。"""
    section = paper_service.get_owned_section(db, section_id, user)
    section = paper_service.set_section_complete(db, section, payload.is_complete)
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
        editor=user,
    )
    return PaperSectionPublic.model_validate(section)


# --------------------------------------------------------------------------
# 版本历史（B4-8）
# --------------------------------------------------------------------------
#
# 路径挂在 `/sections/{sid}/versions` 下，与 `PUT /sections/{sid}` 同一前缀层级。
# 不加 `/{draft_id}` 前缀：章节 id 本身已经能唯一定位，多一层只会让前端
# 每次都要同时持有 draft_id 与 section_id。


@router.get(
    "/sections/{section_id}/versions",
    response_model=PaperSectionVersionPage,
    summary="章节版本历史（新→旧）",
)
def list_section_versions(
    section_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperSectionVersionPage:
    """列出这一章的历史版本。

    **不含当前内容** —— 当前内容在 `GET /sections/{sid}` 里。前端的 diff
    把「用户手里正在改的文本」与「某个历史版」对比，所以这里只需要历史侧。
    """
    section = paper_service.get_owned_section(db, section_id, user)
    versions = paper_version.list_versions(db, section)
    items = [
        PaperSectionVersionPublic.model_validate(paper_version.version_brief(item))
        for item in versions
    ]
    return PaperSectionVersionPage(section_id=section.id, items=items, total=len(items))


@router.post(
    "/sections/{section_id}/versions/{version_id}/restore",
    response_model=PaperSectionPublic,
    summary="回滚到某个历史版本",
)
def restore_section_version(
    section_id: uuid.UUID,
    version_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperSectionPublic:
    """把该版本的内容与标题写回章节，`revision + 1`。

    回滚前会先把**当前**内容存一版（`reason=restore`）—— 回滚本身可能是误操作，
    不给退路的话手滑点错就永久丢了当前稿。

    **不做乐观锁校验**：回滚是用户明确的「我要覆盖当前」，他已经在界面上看过
    当前内容了。若这里也要求 `expected_revision`，用户在另一个标签页改过之后
    还得先刷新才能回滚 —— 而他此刻的意图恰恰是「不管现在是什么，换成旧的那版」。
    """
    section = paper_service.get_owned_section(db, section_id, user)
    version = paper_version.get_owned_version(db, section, version_id)
    section = paper_version.restore(db, section, version, editor=user)
    record_audit(
        db,
        actor=user,
        action=AuditAction.paper_section_restore,
        result=AuditResult.success,
        target_type="paper_section",
        target_id=str(section.id),
        detail={"version_id": str(version_id), "revision": section.revision},
    )
    return PaperSectionPublic.model_validate(section)


# --------------------------------------------------------------------------
# 引用池
# --------------------------------------------------------------------------
#
# 路由顺序说明：`/{draft_id}/citations/renumber` 与
# `/{draft_id}/citations/{document_id}` 段数相同，第 3 段一个是静态串一个是 UUID。
# FastAPI 按声明顺序匹配，虽然当前两者 HTTP 方法不同（POST vs DELETE）不会撞，
# 但把静态段 `renumber` 声明在前面是稳妥的写法——将来若有人加一条
# `DELETE /{draft_id}/citations/renumber` 也不会被 UUID 路由抢走。


@router.post(
    "/{draft_id}/citations",
    response_model=CitationRenumberResult,
    status_code=status.HTTP_201_CREATED,
    summary="把文献加入引用池并刷新参考文献章",
)
def add_citation(
    draft_id: uuid.UUID,
    payload: CitationAddRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CitationRenumberResult:
    """加入引用池。同一文献重复加入是幂等的，池大小不变。"""
    draft = paper_service.get_owned_draft(db, draft_id, user)
    document = library.get_visible(db, user, payload.document_id)
    draft = paper_service.add_citation(db, draft, document)
    pool = draft.citation_pool or []
    return CitationRenumberResult(
        draft=_to_draft_public(db, draft),
        citations=len(pool),
        warnings=paper_service.stale_mark_warnings(db, draft, pool_size=len(pool)),
    )


@router.post(
    "/{draft_id}/citations/renumber",
    response_model=CitationRenumberResult,
    summary="按正文首次出现顺序重编号",
)
def renumber_citations(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CitationRenumberResult:
    """重编号会改写正文里的 `[n]`，也会重排池顺序。"""
    draft = paper_service.get_owned_draft(db, draft_id, user)
    result = paper_service.renumber_citations(db, draft)
    return CitationRenumberResult(
        draft=_to_draft_public(db, draft),
        citations=result["citations"],
        changed_sections=result["changed_sections"],
        warnings=result["warnings"],
        orphans=result["orphans"],
    )


@router.post(
    "/{draft_id}/citations/reformat",
    response_model=CitationReformatResult,
    summary="按指定样式重排参考文献章（A2）",
)
def reformat_citations(
    draft_id: uuid.UUID,
    body: dict,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CitationReformatResult:
    """只重渲染参考文献章：正文 `[n]` 的编号与顺序都不动。

    用 `dict` 收 body 而不是新建 schema：只有一个 `style` 字段，
    单独建一个 `CitationReformatRequest` 的收益小于它带来的文件跳转成本。
    `paper_service` 里会校验取值并给出可读错误。
    """
    style = str(body.get("style") or "").strip()
    draft = paper_service.get_owned_draft(db, draft_id, user)
    result = paper_service.reformat_references(db, draft, style)
    return CitationReformatResult(
        draft=_to_draft_public(db, draft),
        style=result["style"],
        style_label=result["style_label"],
        updated=result["updated"],
        legacy=result["legacy"],
        warnings=result["warnings"],
    )


@router.get(
    "/{draft_id}/citations/audit",
    response_model=CitationAuditResult,
    summary="引用完整性体检：悬空引用与未被引用的文献（A4）",
)
def audit_citations(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CitationAuditResult:
    """只读。悬空项给出所在章节与上下文，孤儿项给出文献快照。

    `dangling` 无法自动修（`[5]` 该指哪篇只有作者知道），
    `orphans` 也不自动删（可能是正文还没写到）。
    """
    draft = paper_service.get_owned_draft(db, draft_id, user)
    result = paper_service.citation_audit(db, draft)
    return CitationAuditResult(
        total_marks=result["total_marks"],
        total_pool=result["total_pool"],
        dangling=result["dangling"],
        orphans=result["orphans"],
        warnings=result["warnings"],
    )


@router.delete(
    "/{draft_id}/citations/{document_id}",
    response_model=CitationRemoveResult,
    summary="从引用池移除文献",
)
def remove_citation(
    draft_id: uuid.UUID,
    document_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CitationRemoveResult:
    """移除后正文里的旧标记不会自动删，风险通过 warnings 告知。"""
    draft = paper_service.get_owned_draft(db, draft_id, user)
    draft = paper_service.remove_citation(db, draft, document_id)
    pool = draft.citation_pool or []
    return CitationRemoveResult(
        draft=_to_draft_public(db, draft),
        warnings=paper_service.stale_mark_warnings(db, draft, pool_size=len(pool)),
    )


# --------------------------------------------------------------------------
# 导出 Word
# --------------------------------------------------------------------------


@router.get(
    "/{draft_id}/export/availability",
    response_model=PaperExportAvailability,
    summary="Word 导出能力自检",
)
def export_availability(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperExportAvailability:
    """前端在显示「导出 Word」按钮前先问这个，不可用就禁用并显示原因。"""
    draft = paper_service.get_owned_draft(db, draft_id, user)
    return paper_export.export_availability(db, user, draft)


@router.get("/{draft_id}/export/word", summary="导出 Word（.docx）")
def export_word(
    draft_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """生成并下载 .docx。正文宋体、标题黑体。

    空正文返回 400 而不是产一个空文件 —— 与 `achievement.build_pptx` 口径一致。
    """
    draft = paper_service.get_owned_draft(db, draft_id, user)
    content, filename, math_report = paper_export.build_docx_with_report(db, user, draft)

    # 业务数据已生成成功后再写审计：record_audit 内部自带 commit，
    # 若放在前面而后面抛错，会留下「导出成功」的假记录。
    record_audit(
        db,
        action=AuditAction.paper_export,
        result=AuditResult.success,
        actor=user,
        target_type="paper_draft",
        target_id=str(draft.id),
        detail={
            "title": draft.title,
            "bytes": len(content),
            "filename": filename,
            # 公式走了哪一档也记进审计：出问题（「Word 里公式变成图」）时
            # 能直接查到是「本机没 Office」还是「这个公式不支持」
            "math": math_report.as_dict(),
        },
        request=request,
    )

    # 文件名含中文，用 RFC 5987 的 filename* 编码，避免下载成乱码
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=content,
        media_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
        # 公式降级情况走响应头（下载接口没有 JSON 体能带它）。
        # **只放 ASCII 数字**：中文摘要要 URL 编码，而前端读 header 时
        # 还要再解一次，多一层容易错。人话由前端按这三个数拼
        headers={
            "Content-Disposition": disposition,
            "X-Math-Total": str(math_report.total),
            "X-Math-Omml": str(math_report.omml),
            "X-Math-Png": str(math_report.png),
            "X-Math-Text": str(math_report.text),
        },
    )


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
    status_code=status.HTTP_200_OK,
    summary="一键生成多章（默认全部可生成章；支持异步）",
    response_model=None,
    responses={
        200: {"model": PaperGenerateAllResult, "description": "同步模式：直接返回生成结果"},
        202: {"model": JobAccepted, "description": "异步模式：返回任务 id，轮询 GET /jobs/{id}"},
    },
)
def generate_all(
    draft_id: uuid.UUID,
    payload: PaperGenerateAllRequest,
    background: BackgroundTasks,
    async_mode: bool = Query(
        default=False,
        alias="async",
        description="true = 立即返回 202 + job_id，后台生成；false = 同步等待结果（旧行为）",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """依次生成多章。

    单章失败不中断其余章节，失败原因在 `failed` 里逐条返回，
    前端可以提示「第 3 章生成失败，其余已完成」而不是整篇作废。
    唯一例外是大模型未配置（503）—— 那种情况后面几章也必定失败，直接整体报错。

    ## 两种模式（B2-7，2026-12-04）

    | `?async=` | 返回 | 何时用 |
    |---|---|---|
    | `false`（默认）| `200` + `PaperGenerateAllResult` | 脚本 / 测试 |
    | `true` | `202` + `JobAccepted` | 前端。**6 章 × 90 秒 = 最坏 9 分钟**，同步等必然被浏览器或代理先断 |

    异步模式下失败明细在 `GET /jobs/{id}` 的 `result_meta` 里
    （`{generated, failed: [{section_kind, reason}]}`）—— 单章失败仍是
    `succeeded`，因为那几章确实生成好了。
    """
    kinds = payload.include_sections or list(paper_service.GENERATABLE_ORDER)
    if not kinds:
        raise ApiError(400, "NO_SECTION_SELECTED", "至少选择一章")

    # 先做归属与参数校验：把「别人的草稿」「未知章节」挡在任务之前，
    # 否则用户会在浮窗里等 10 分钟才看到 404。
    draft = paper_service.get_owned_draft(db, draft_id, user)

    job = jobs_service.enqueue(
        db,
        owner=user,
        kind=JobKind.paper_batch.value,
        title=f"批量生成论文章节：{draft.title}（{len(kinds)} 章）"[:256],
        project_id=draft.project_id,
        payload={
            "draft_id": str(draft.id),
            "include_sections": [k.value for k in kinds],
            "instruction": payload.instruction,
            "document_ids": [str(item) for item in payload.document_ids],
        },
        progress_total=len(kinds),
    )

    if async_mode:
        background.add_task(job_runner.run_job, job.id)
        accepted = JobAccepted(
            job_id=job.id,
            kind=job.kind,
            title=job.title,
            message=f"正在后台生成 {len(kinds)} 章，可以关掉页面，回来再看",
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=jsonable_encoder(accepted),
        )

    job_runner.run_job(job.id, session=db)
    db.refresh(job)
    if job.status == JobStatus.failed.value:
        # 把 job 的错误翻回业务异常，保持改造前的状态码（503 提示去配模型）
        raise ApiError(
            _PAPER_ERROR_STATUS.get(job.error_code or "", 502),
            job.error_code or "GENERATE_FAILED",
            job.error or "批量生成失败",
        )
    if job.status == JobStatus.cancelled.value:
        raise ApiError(409, "JOB_CANCELLED", "任务已取消")

    # 同步模式把章节正文重新读出来：job 的 result_meta 只有计数与失败明细，
    # 而旧响应必须保持原样（前端在读 generated[].section）。
    #
    # **只回填真正生成成功的章**：失败的那章在库里是一行空正文（新建草稿时就
    # 预置了全部章），照着 kinds 全取会把失败章也报成「已生成」—— 实测让
    # 「2 成 1 败」变成「3 成」，前端于是提示「3 章已生成」，而第 3 章是空的。
    meta = job.result_meta or {}
    succeeded_kinds = set(meta.get("sections") or [])
    rows = paper_service.get_sections(db, draft.id)
    generated = []
    for kind in kinds:
        if kind.value not in succeeded_kinds:
            continue
        section = next((item for item in rows if item.section_kind == kind.value), None)
        if section is None:
            continue
        section_meta = section.generation_meta or {}
        generated.append(
            _to_generate_result(
                section,
                section_meta.get("material_level", "no_material"),
                section_meta.get("used_documents", []),
                section_meta.get("notice", ""),
            )
        )
    result = PaperGenerateAllResult(
        draft_id=draft.id,
        generated=generated,
        failed=meta.get("failed", []),
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(result),
    )


@router.post(
    "/{draft_id}/rewrite",
    response_model=PaperRewriteResult,
    summary="选中段落改写（润色 / 缩写 / 扩写 / 换学术语气）",
)
def rewrite_selection(
    draft_id: uuid.UUID,
    payload: PaperRewriteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperRewriteResult:
    """对选中段落出一版改写候选，**不落库**。

    为什么不落库：改写是「出两个版本让用户挑」的动作，不是编辑动作。若每次都
    写进正文，用户丢掉不满意的结果时正文已经被改过一次（version 也涨了），
    原文还得自己找回来。所以这里只返回候选文本，采纳由前端塞进编辑框后走
    已有的 `PUT /sections/{kind}`（带 `expected_revision` 乐观锁）。

    仍然校验草稿归属：虽然有 `draft_id` 但不用它的内容，留着是为了让「谁能改
    这篇论文」在一处判断 —— 不然前端拿别人的 draft_id 调改写，等于白嫖算力。
    """
    paper_service.get_owned_draft(db, draft_id, user)
    return paper_service.rewrite_selection(
        text=payload.text,
        mode=payload.mode,
        instruction=payload.instruction,
        context=payload.context,
    )

