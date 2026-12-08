"""检索配置与检索日志接口（FR1.1 关键词组 / FR1.2 多源接入与日志）。

合规约束：
- 仅提供开放官方 API 的源（Crossref / Semantic Scholar / arXiv / PubMed）；
- WoS / Scopus / CNKI / 万方 / 微信公众号 在注册表中标记为「需授权」，创建关键词组时会明确拒绝，
  接口层不会提供任何绕过授权的采集路径。
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction, AuditLog, AuditResult
from app.models.brief import Brief, BriefItem
from app.models.search import KeywordGroup, SearchHit, SearchHitState, SearchRun
from app.models.user import User, UserRole
from app.schemas.document import DocumentPublic
from app.schemas.search import (
    AutoImportStatus,
    ConnectionTestResult,
    ImportHitsRequest,
    ImportHitsResult,
    KeywordGroupCreate,
    MergedHitPage,
    MergedHitPublic,
    MergedHitSource,
    KeywordGroupPage,
    KeywordGroupPublic,
    KeywordGroupUpdate,
    RunRequest,
    RunResponse,
    SearchHitPage,
    SearchHitPublic,
    SearchRunPage,
    SearchRunPublic,
    SourceCapabilitiesPublic,
    SourcePublic,
)
from app.services import keyword_groups, library
from app.services.audit import record_audit
from app.services.search import expression, merge, query_builder, runner
from app.services.sources import all_metas, connection_test, get_adapter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["检索配置与日志"])


# --------------------------------------------------------------------------------------
# 检索源
# --------------------------------------------------------------------------------------


@router.get("/sources", response_model=list[SourcePublic], summary="检索源清单（含需授权源）")
def list_sources(_user: User = Depends(get_current_user)) -> list[SourcePublic]:
    """列出全部检索源及其能力矩阵；需授权源会标明原因。"""
    return [
        SourcePublic(
            name=meta.name,
            label=meta.label,
            enabled=meta.enabled,
            requires_auth=meta.requires_auth,
            notes=meta.notes,
            capabilities=SourceCapabilitiesPublic(
                keywords=meta.capabilities.keywords,
                booleans=meta.capabilities.booleans,
                authors=meta.capabilities.authors,
                venues=meta.capabilities.venues,
                year_range=meta.capabilities.year_range,
            ),
        )
        for meta in all_metas()
    ]


@router.post(
    "/sources/{source_name}/test",
    response_model=ConnectionTestResult,
    summary="检索源连接测试",
)
def test_source(
    source_name: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConnectionTestResult:
    """对指定源发起一次最小查询探活，并写入审计（连接测试留痕）。"""
    try:
        adapter = get_adapter(source_name)
    except Exception as exc:
        raise ApiError(404, "SOURCE_UNAVAILABLE", str(exc)) from exc

    ok, message = connection_test(source_name)
    record_audit(
        db,
        action=AuditAction.source_test,
        result=AuditResult.success if ok else AuditResult.failure,
        actor=current_user,
        target_type="source",
        target_id=source_name,
        reason=None if ok else message,
        request=request,
    )
    return ConnectionTestResult(
        source=source_name, label=adapter.META.label, ok=ok, message=message
    )


# --------------------------------------------------------------------------------------
# 关键词组（FR1.1）
# --------------------------------------------------------------------------------------


def _visible_group_condition(user: User):
    """关键词组可见范围（规则集中在 services/keyword_groups.py，避免多处复制导致越权）。"""
    return keyword_groups.visible_condition(user)


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _get_group(
    db: Session,
    user: User,
    group_id: uuid.UUID,
    *,
    for_modify: bool = False,
    request: Request | None = None,
) -> KeywordGroup:
    """按可见范围读取关键词组；不可见按不存在处理，越权修改写明原因。"""
    group = db.get(KeywordGroup, group_id)
    if group is None:
        raise ApiError(404, "KEYWORD_GROUP_NOT_FOUND", "关键词组不存在")

    is_owner = group.owner_id == user.id
    is_admin = user.role == UserRole.admin.value
    if not (is_owner or is_admin or group.is_shared):
        raise ApiError(404, "KEYWORD_GROUP_NOT_FOUND", "关键词组不存在")

    if for_modify and not (is_owner or is_admin):
        if request is not None:
            record_audit(
                db,
                action=AuditAction.permission_denied,
                result=AuditResult.denied,
                actor=user,
                target_type="keyword_group",
                target_id=group.id,
                reason="尝试修改他人的关键词组",
                request=request,
            )
        raise ApiError(403, "PERMISSION_DENIED", "只能修改自己创建的关键词组")
    return group


def _to_public(db: Session, group: KeywordGroup) -> KeywordGroupPublic:
    return KeywordGroupPublic.from_group(group, _owner_display(db, group.owner_id))


def _reject_non_admin_shared(user: User, is_shared: bool | None) -> None:
    """共享关键词组由管理员维护，避免普通用户影响全组检索配置。"""
    if is_shared and user.role != UserRole.admin.value:
        raise ApiError(403, "PERMISSION_DENIED", "只有管理员可以创建或修改共享关键词组")


@router.get("/keyword-groups", response_model=KeywordGroupPage, summary="关键词组列表")
def list_keyword_groups(
    q: str | None = Query(default=None, max_length=100, description="按名称/关键词搜索"),
    mine: bool = Query(default=False, description="仅看自己创建的"),
    enabled: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KeywordGroupPage:
    """列出当前用户可见的关键词组。"""
    conditions = [_visible_group_condition(current_user)]
    if mine:
        conditions.append(KeywordGroup.owner_id == current_user.id)
    if enabled is not None:
        conditions.append(KeywordGroup.enabled.is_(enabled))
    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(or_(KeywordGroup.name.ilike(pattern)))

    total = db.scalar(select(func.count()).select_from(KeywordGroup).where(*conditions)) or 0
    rows = db.scalars(
        select(KeywordGroup)
        .where(*conditions)
        .order_by(KeywordGroup.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return KeywordGroupPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[_to_public(db, row) for row in rows],
    )


@router.post(
    "/keyword-groups",
    response_model=KeywordGroupPublic,
    status_code=status.HTTP_201_CREATED,
    summary="新建关键词组",
)
def create_keyword_group(
    payload: KeywordGroupCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KeywordGroupPublic:
    """新建关键词组；同名组（同一创建者）会被拒绝。"""
    _reject_non_admin_shared(current_user, payload.is_shared)

    exists = db.scalar(
        select(KeywordGroup).where(
            KeywordGroup.owner_id == current_user.id, KeywordGroup.name == payload.name
        )
    )
    if exists is not None:
        raise ApiError(409, "KEYWORD_GROUP_EXISTS", "您已创建过同名关键词组")

    group = KeywordGroup(
        owner_id=current_user.id,
        name=payload.name,
        description=payload.description,
        keywords=payload.keywords,
        synonyms=payload.synonyms,
        boolean_logic=payload.boolean_logic.value,
        authors=payload.authors,
        venues=payload.venues,
        year_from=payload.year_from,
        year_to=payload.year_to,
        sources=payload.sources,
        schedule=payload.schedule.value,
        is_shared=payload.is_shared,
        enabled=payload.enabled,
    )
    db.add(group)
    db.commit()
    db.refresh(group)

    record_audit(
        db,
        action=AuditAction.keyword_group_create,
        actor=current_user,
        target_type="keyword_group",
        target_id=group.id,
        detail={"name": group.name, "sources": group.sources, "query": query_builder.describe_query(group)},
        request=request,
    )
    return _to_public(db, group)


@router.get(
    "/keyword-groups/{group_id}", response_model=KeywordGroupPublic, summary="关键词组详情"
)
def get_keyword_group(
    group_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KeywordGroupPublic:
    """读取关键词组详情。"""
    return _to_public(db, _get_group(db, current_user, group_id))


@router.patch(
    "/keyword-groups/{group_id}", response_model=KeywordGroupPublic, summary="更新关键词组"
)
def update_keyword_group(
    group_id: uuid.UUID,
    payload: KeywordGroupUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KeywordGroupPublic:
    """更新关键词组（仅创建者或管理员）。"""
    group = _get_group(db, current_user, group_id, for_modify=True, request=request)
    changes = payload.model_dump(exclude_unset=True)
    _reject_non_admin_shared(current_user, changes.get("is_shared"))

    if "sources" in changes and not changes["sources"]:
        raise ApiError(422, "SOURCES_REQUIRED", "至少需要选择一个检索源")

    for field, value in changes.items():
        if field in {"boolean_logic", "schedule"}:
            setattr(group, field, value.value)
        else:
            setattr(group, field, value)

    if group.year_from and group.year_to and group.year_from > group.year_to:
        raise ApiError(422, "INVALID_YEAR_RANGE", "起始年份不能晚于结束年份")

    db.commit()
    db.refresh(group)

    record_audit(
        db,
        action=AuditAction.keyword_group_update,
        actor=current_user,
        target_type="keyword_group",
        target_id=group.id,
        detail={"fields": sorted(changes.keys())},
        request=request,
    )
    return _to_public(db, group)


@router.delete(
    "/keyword-groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除关键词组",
)
def delete_keyword_group(
    group_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """删除关键词组及其检索历史。

    已生成的简报会保留（条目本身是快照，title 中已含组名），仅解除外部引用：
    既清掉 `group_id`，也把 `brief_items.hit_id` 置空——条目自带标题/作者/期刊等快照字段，
    断开引用不损失内容；反之若留着指向已删命中的 id，开启外键后会直接删除失败。
    """
    group = _get_group(db, current_user, group_id, for_modify=True, request=request)
    name = group.name

    db.execute(update(Brief).where(Brief.group_id == group.id).values(group_id=None))
    # 必须先解除 brief_items 对命中的引用，再删命中（顺序反了会触发外键失败）
    batch_hit_ids = select(SearchHit.id).where(SearchHit.group_id == group.id)
    db.execute(
        update(BriefItem)
        .where(BriefItem.hit_id.in_(batch_hit_ids))
        .values(hit_id=None)
        .execution_options(synchronize_session=False)
    )
    db.execute(delete(SearchHit).where(SearchHit.group_id == group.id))
    db.execute(delete(SearchRun).where(SearchRun.group_id == group.id))
    db.delete(group)
    db.commit()

    record_audit(
        db,
        action=AuditAction.keyword_group_delete,
        actor=current_user,
        target_type="keyword_group",
        target_id=group_id,
        detail={"name": name},
        request=request,
    )


@router.post(
    "/keyword-groups/{group_id}/run",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="立即执行检索（逐源记录日志）",
)
def run_keyword_group(
    group_id: uuid.UUID,
    payload: RunRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RunResponse:
    """按关键词组对目标源执行检索，返回各源日志与汇总字段完整率。

    单个源失败不影响其它源（各自记录 failed 与错误原因），便于排查与「每源可独立验证」。
    """
    group = _get_group(db, current_user, group_id)
    if not group.enabled:
        raise ApiError(409, "KEYWORD_GROUP_DISABLED", "该关键词组已停用，请先启用")

    # 检索式（B3-20）：给了就整批校验、整批替换词与年份。校验放在最前面 ——
    # 条件填错时不该先耗掉一次「源连接测试」再报错。
    #
    # 两层（B7-6）：`condition_groups` 与 `conditions` 互斥。同时给时 422 而不是
    # 挑一个用 —— 猜错会让界面上显示的条件与实际检索的不一致，而用户
    # 从结果里看不出哪种才是真的。
    if payload.conditions is not None and payload.condition_groups is not None:
        raise ApiError(
            422,
            "EXPRESSION_CONFLICT",
            "「条件列表」和「条件组」只能给一个，同时传无法判断用哪一种",
        )

    if payload.condition_groups is not None:
        condition_set = expression.parse(
            groups=[
                {
                    "conditions": [item.model_dump() for item in group.conditions],
                    "joiner": group.joiner,
                }
                for group in payload.condition_groups
            ],
            joiner=payload.joiner,
        )
    elif payload.conditions is not None:
        condition_set = expression.parse(
            [item.model_dump() for item in payload.conditions], payload.joiner
        )
    else:
        condition_set = None
    # 零结果建议要按**这次真正用的**年份说话：走检索式时 `group.year_from` 根本没生效，
    # 拿它生成建议会出现「建议去掉 2023–2026 限制」而那一批查的其实是 2020 以后
    expr_from, expr_to = (
        expression.year_bounds(condition_set) if condition_set is not None else (None, None)
    )

    targets = payload.sources or list(group.sources or [])
    if not targets:
        raise ApiError(422, "SOURCES_REQUIRED", "请先为关键词组选择检索源")
    for name in targets:
        try:
            get_adapter(name)
        except Exception as exc:
            raise ApiError(422, "SOURCE_UNAVAILABLE", str(exc)) from exc

    runs = runner.run_group(
        db,
        group=group,
        actor=current_user,
        request=request,
        sources=list(targets),
        relax=payload.relax,
        expression=condition_set,
    )
    items = [SearchRunPublic.from_run(run, group.name) for run in runs]
    failed = [run.source for run in runs if run.status != "success"]
    total_hits = sum(run.result_count for run in runs)

    # 「跑成了」与「找到了」是两件事（B3-21）。原来只报前者，于是 0 条时
    # 提示「全部成功」—— 用户看到的是「成功了但什么都没有」，无从判断该改什么。
    zero_hits, suggestions = merge.zero_hit_suggestions(
        total_hits=total_hits,
        failed_sources=failed,
        all_sources=[run.source for run in runs],
        year_from=group.year_from if condition_set is None else expr_from,
        year_to=group.year_to if condition_set is None else expr_to,
        keyword_count=(
            len(query_builder.build_term_groups(group))
            if condition_set is None
            else condition_set.keyword_count
        ),
        boolean_logic=group.boolean_logic if condition_set is None else condition_set.joiner,
        author_count=len(group.authors or []),
        venue_count=len(group.venues or []),
        relaxed=payload.relax,
    )

    message = _run_message(
        source_count=len(runs), failed=failed, total_hits=total_hits, relaxed=payload.relax
    )
    return RunResponse(
        batch_id=runs[0].batch_id,
        query_preview=(
            condition_set.describe()
            if condition_set is not None
            else query_builder.describe_query(group, relax=payload.relax)
        ),
        runs=items,
        aggregate_completeness=_aggregate_completeness(runs),
        message=message,
        total_hits=total_hits,
        zero_hits=zero_hits,
        suggestions=suggestions,
        relaxed=payload.relax,
    )


def _run_message(
    *, source_count: int, failed: list[str], total_hits: int, relaxed: bool
) -> str:
    """一句话说清「跑了几个源、几个失败、搜到几条」。

    **必须带条数**：只写「共 4 个源执行完成」时，0 条与 200 条长得一模一样，
    用户得自己去看日志表才知道结果。
    """
    prefix = "已放宽条件重搜：" if relaxed else ""
    parts = [f"{prefix}共 {source_count} 个源执行完成"]
    if failed:
        parts.append(f"失败源：{'、'.join(failed)}")
    parts.append(f"命中 {total_hits} 条" if total_hits else "但一条都没搜到")
    return "；".join(parts)


def _aggregate_completeness(runs: list[SearchRun]) -> dict[str, float]:
    """按结果数加权汇总各源字段完整率（结果数为 0 时不给出乐观值）。"""
    keys: set[str] = set()
    for run in runs:
        keys |= set((run.field_completeness or {}).keys())
    total = sum(run.result_count for run in runs)
    if total == 0:
        return {key: 0.0 for key in sorted(keys)}
    return {
        key: round(
            sum(
                float((run.field_completeness or {}).get(key, 0.0)) * run.result_count
                for run in runs
            )
            / total,
            4,
        )
        for key in sorted(keys)
    }


# --------------------------------------------------------------------------------------
# 检索日志与命中（FR1.2 / FR1.4 数据来源）
# --------------------------------------------------------------------------------------


@router.get("/runs", response_model=SearchRunPage, summary="检索日志（按源记录）")
def list_runs(
    group_id: uuid.UUID | None = Query(default=None),
    source: str | None = Query(default=None, max_length=32),
    status_filter: str | None = Query(default=None, alias="status", max_length=16),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SearchRunPage:
    """查询检索日志。仅返回当前用户可见关键词组下的执行记录。"""
    visible_group_ids = select(KeywordGroup.id).where(_visible_group_condition(current_user))
    conditions = [SearchRun.group_id.in_(visible_group_ids)]
    if group_id is not None:
        _get_group(db, current_user, group_id)
        conditions.append(SearchRun.group_id == group_id)
    if source:
        conditions.append(SearchRun.source == source)
    if status_filter:
        conditions.append(SearchRun.status == status_filter)

    total = db.scalar(select(func.count()).select_from(SearchRun).where(*conditions)) or 0
    rows = db.scalars(
        select(SearchRun)
        .where(*conditions)
        .order_by(SearchRun.started_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    name_map = _group_name_map(db, {row.group_id for row in rows})
    return SearchRunPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[SearchRunPublic.from_run(row, name_map.get(row.group_id)) for row in rows],
    )


def _group_name_map(db: Session, group_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not group_ids:
        return {}
    rows = db.execute(
        select(KeywordGroup.id, KeywordGroup.name).where(KeywordGroup.id.in_(group_ids))
    ).all()
    return {row[0]: row[1] for row in rows}


@router.get(
    "/runs/{run_id}/hits", response_model=SearchHitPage, summary="某次检索的命中记录"
)
def list_run_hits(
    run_id: uuid.UUID,
    min_score: float | None = Query(default=None, ge=0, le=1, description="最低相关性得分"),
    state: str | None = Query(default=None, max_length=16),
    only_new: bool = Query(
        default=False, description="仅看尚未入库的命中（检索时库中不存在且未被导入）"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SearchHitPage:
    """按相关性得分倒序返回命中记录。"""
    run = db.get(SearchRun, run_id)
    if run is None:
        raise ApiError(404, "SEARCH_RUN_NOT_FOUND", "检索记录不存在")
    _get_group(db, current_user, run.group_id)

    conditions = [SearchHit.run_id == run_id]
    if min_score is not None:
        conditions.append(SearchHit.relevance_score >= min_score)
    if state:
        conditions.append(SearchHit.state == state)
    if only_new:
        # 「未入库」包含两种情况：检索时文献库中不存在，且此后未被导入
        conditions.append(SearchHit.library_duplicate.is_(False))
        conditions.append(SearchHit.state == SearchHitState.new.value)

    total = db.scalar(select(func.count()).select_from(SearchHit).where(*conditions)) or 0
    rows = db.scalars(
        select(SearchHit)
        .where(*conditions)
        .order_by(SearchHit.relevance_score.desc(), SearchHit.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return SearchHitPage(
        total=total,
        page=page,
        page_size=page_size,
        items=_with_document_ids(db, current_user, rows),
    )


def _with_document_ids(
    db: Session, user: User, rows: list[SearchHit]
) -> list[SearchHitPublic]:
    """给命中补上 `document_id`（B3-23）。

    ## 为什么要在读时补

    命中行只在「从这个命中导入」时才会写 `document_id`。检索时库里已有的那条
    `library_duplicate=True` 但 id 为空 —— 于是「相关文献」这类按篇的入口
    在命中的第一路径上拿不到 id，只能回一句「先在库里找到它」，等于没做。

    按 `dedup_key` 反查一次即可：命中与文献本来就靠它判定「同一篇」。

    **只在真有缺失时才查**：全都有 id 的批次（刚导入过）不该多一次全库扫描。
    """
    missing = any(row.document_id is None and row.library_duplicate for row in rows)
    if not missing:
        return [SearchHitPublic.model_validate(row) for row in rows]

    by_dedup = library.document_ids_by_dedup(db, user)
    items: list[SearchHitPublic] = []
    for row in rows:
        item = SearchHitPublic.model_validate(row)
        if item.document_id is None and item.library_duplicate:
            item.document_id = by_dedup.get(str(row.dedup_key))
        items.append(item)
    return items


@router.get(
    "/batches/{batch_id}/hits",
    response_model=MergedHitPage,
    summary="一次检索的多源合并命中（按去重键归并）",
)
def list_batch_hits(
    batch_id: uuid.UUID,
    min_score: float | None = Query(default=None, ge=0, le=1, description="最低相关性得分"),
    only_new: bool = Query(
        default=False, description="仅看尚未入库的命中（任一源判定未入库即算）"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MergedHitPage:
    """把同一次检索各源的结果合成一个列表（B3-19）。

    ## 为什么需要这个端点

    命中是按源分行存的。界面原来只展示 `runs[0]`，于是「4 个源都在跑、
    但屏幕上只有第 1 个源的结果」—— 另 3 个源的数据在库里、在接口里，
    就是不在用户眼前。而同一篇文献常被 2–3 个源同时检到，
    不合并就会看到重复标题，且看不出「多源同现 = 更可信」。

    ## 合并口径

    - 索引键：`dedup_key`（DOI 优先，退化为「标题+年份」的规范化串）；
    - 代表行：得分最高的那条（字段最全，也是评分函数真正比较过的那条）；
    - `sources`：每源 + **该源内部的原始名次**，界面用它标「Crossref 第 2」；
    - 排序：先按出现源数（多源同现优先），再按分数。
    """
    runs = list(
        db.scalars(select(SearchRun).where(SearchRun.batch_id == batch_id)).all()
    )
    if not runs:
        raise ApiError(404, "SEARCH_BATCH_NOT_FOUND", "检索批次不存在")
    # 归属校验：批次里任一条 run 属于可见的关键词组即可（与单源接口同一口径）
    _get_group(db, current_user, runs[0].group_id)

    conditions = [SearchHit.run_id.in_([run.id for run in runs])]
    if min_score is not None:
        conditions.append(SearchHit.relevance_score >= min_score)
    if only_new:
        conditions.append(SearchHit.library_duplicate.is_(False))
        conditions.append(SearchHit.state == SearchHitState.new.value)

    rows = list(db.scalars(select(SearchHit).where(*conditions)).all())
    counts = merge.source_counts(rows)
    merged = merge.merge_hits(rows)

    start = (page - 1) * page_size
    page_items = merged[start : start + page_size]

    # 补 `document_id`（B3-23，口径同单源接口的 `_with_document_ids`）：
    # 检索时库里已有的那条 `library_duplicate=True` 但没有 document_id，
    # 而「相关文献」这类按篇的入口需要它。合并行可能来自多个源，
    # 只要有一行缺就整页查一次。
    by_dedup: dict[str, uuid.UUID] = {}
    if any(item["document_id"] is None and item["library_duplicate"] for item in page_items):
        by_dedup = library.document_ids_by_dedup(db, current_user)

    items: list[MergedHitPublic] = []
    for item in page_items:
        payload = {k: v for k, v in item.items() if k != "sources"}
        if payload["document_id"] is None and payload["library_duplicate"]:
            payload["document_id"] = by_dedup.get(str(item["dedup_key"]))
        items.append(
            MergedHitPublic(**payload, sources=[MergedHitSource(**s) for s in item["sources"]])
        )

    return MergedHitPage(
        batch_id=batch_id,
        total=len(merged),
        raw_total=len(rows),
        page=page,
        page_size=page_size,
        source_counts=counts,
        items=items,
    )


@router.get(
    "/auto-import/status",
    response_model=AutoImportStatus,
    summary="检索命中的自动入库状态（只读）",
)
def auto_import_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutoImportStatus:
    """返回自动入库的开关、阈值，以及当前用户的待入库规模。

    开关与阈值来自服务端环境变量，前端只能读不能改——自动写入文献库属于
    不可逆操作，不通过接口暴露写入口。
    """
    settings = get_settings()

    scores = list(
        db.scalars(
            select(SearchHit.relevance_score)
            .join(KeywordGroup, KeywordGroup.id == SearchHit.group_id)
            .where(
                KeywordGroup.owner_id == current_user.id,
                SearchHit.state != SearchHitState.imported.value,
            )
        ).all()
    )
    eligible = sum(
        1 for score in scores if (score or 0.0) >= settings.SEARCH_AUTO_IMPORT_MIN_SCORE
    )

    last = db.scalars(
        select(AuditLog)
        .where(
            AuditLog.action == AuditAction.search_auto_import.value,
            AuditLog.actor_id == current_user.id,
        )
        .order_by(AuditLog.created_at.desc())
        .limit(1)
    ).first()

    last_imported: int | None = None
    if last is not None and isinstance(last.detail, dict):
        raw = last.detail.get("imported")
        last_imported = int(raw) if isinstance(raw, (int, float)) else None

    return AutoImportStatus(
        enabled=settings.SEARCH_AUTO_IMPORT_ENABLED,
        min_score=settings.SEARCH_AUTO_IMPORT_MIN_SCORE,
        max_hits=settings.SEARCH_AUTO_IMPORT_MAX_HITS,
        pending=len(scores),
        eligible=eligible,
        last_imported=last_imported,
        last_at=last.created_at if last is not None else None,
    )


@router.post(
    "/hits/import",
    response_model=ImportHitsResult,
    status_code=status.HTTP_201_CREATED,
    summary="把命中记录导入文献库",
)
def import_hits(
    payload: ImportHitsRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ImportHitsResult:
    """批量导入命中记录到文献库；已在库中的条目会被跳过并显式返回。"""
    hits = list(
        db.scalars(select(SearchHit).where(SearchHit.id.in_(payload.hit_ids))).all()
    )
    if not hits:
        raise ApiError(404, "SEARCH_HIT_NOT_FOUND", "未找到可导入的命中记录")

    # 逐个命中校验所属关键词组可见性，防止越权导入他人检索结果
    for hit in hits:
        _get_group(db, current_user, hit.group_id)

    created, skipped = runner.import_hits(
        db,
        actor=current_user,
        hits=hits,
        visibility=payload.visibility,
        tags=payload.tags,
        request=request,
    )
    message = f"成功导入 {len(created)} 篇文献"
    if skipped:
        message += f"；跳过 {len(skipped)} 篇（文献库中已存在）"
    return ImportHitsResult(
        created=[DocumentPublic.model_validate(document) for document in created],
        skipped=[SearchHitPublic.model_validate(hit) for hit in skipped],
        message=message,
    )
