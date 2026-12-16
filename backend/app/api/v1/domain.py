"""领域专属接口（FR5.1—FR5.4）。

权限：
- 分析与建图（写入共享的派生数据）：仅管理员；
- 参数/缺陷/图谱的查询、材料画像、参数影响、路径推理：所有登录用户；
- 实验方案推荐：登录用户（默认仅本人可见，管理员可看全部）；评估仅方案所有者或管理员。

路由顺序：静态路径（如 `/graph/stats`、`/plans/stats`、`/parameters/quality`）必须声明在动态路径之前。
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.document import Document
from app.models.domain import EntityType
from app.models.user import User
from app.schemas.domain import (
    AnalyzeRequest,
    AnalyzeResult,
    DefectAnnotationPublic,
    EntityBacklinks,
    EntityCreate,
    EntityDetail,
    EntityLinks,
    EntityLockRequest,
    EntityMerge,
    EntityNeighbors,
    EntityUpdate,
    ExperimentPlanPublic,
    GraphBuildResult,
    GraphEntityPublic,
    GraphStats,
    GraphSubgraph,
    GraphYears,
    MaterialProfile,
    MergeMappingPublic,
    MutationResult,
    ParameterEffects,
    ParameterQuality,
    PathResult,
    PlanEvaluateRequest,
    PlanRecommendRequest,
    PlanStats,
    ProcessParameterPublic,
    RelationCreate,
    RelationLockRequest,
)
from app.schemas.gaps import GraphGapsResponse
from app.services import kg_expand
from app.services.domain import analysis as analysis_service
from app.services.domain import finance_ontology
from app.services.domain import gaps as gaps_service
from app.services.domain import graph as graph_service
from app.services.domain import graph_view, ontology
from app.services.domain import recommend as recommend_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/domain", tags=["领域专属（FR5）"])


def _display_value(row) -> str | None:
    """参数取值的可读文本（区间用「—」连接）。"""
    if row.text_value:
        return f"{row.text_value}"
    if row.value_min is None:
        return None
    if row.value_max is not None and row.value_max > row.value_min:
        return f"{row.value_min:g}—{row.value_max:g} {row.unit}".strip()
    return f"{row.value_min:g} {row.unit}".strip()


def _parameter_public(row) -> ProcessParameterPublic:
    data = ProcessParameterPublic.model_validate(row)
    data.display_value = _display_value(row)
    return data


@router.get("/ontology", summary="领域本体（含全部已注册学科的实体类型与谓词）")
def get_ontology(_: User = Depends(get_current_user)) -> dict:
    """返回受控词表全量内容 + **全部已注册本体的元信息**（B9-9）。

    ## 两个部分

    **① `ontologies`（新，B9-9）**：学科 -> 该学科的实体类型 / 谓词 / 词条数 /
    抽取方式。前端学科下拉、本体页签都读这一份，**不再写死两个学科**。

    **② `stats` / `terms` / `finance`（旧，保留不动）**：两套词表的全量词条，
    甲方核对抽取覆盖范围时看这个。已有前端按这个结构渲染「各维度词量」，
    删掉会白屏 —— 所以只加不改。

    ## 为什么 `ontologies` 里的类型定义要带 description

    前端「本体」页签要显示「这一类的判定标准是什么」。评审（B9-13）也要看这段 ——
    只给类型名（`research_object`）对方没法判断分得对不对。
    """
    from app.services.domain import ontology_adapters

    registry = ontology_adapters.registry()
    return {
        # ---- 旧字段：一行不改，前端「各维度词量」依赖它们
        "stats": ontology.ONTOLOGY_STATS,
        "terms": ontology.ontology_overview(),
        "finance": {
            "stats": finance_ontology.FINANCE_ONTOLOGY_STATS,
            "terms": finance_ontology.ontology_overview(),
            "entity_type_labels": finance_ontology.ENTITY_TYPE_LABELS,
            "predicate_labels": finance_ontology.PREDICATE_LABELS,
        },
        # ---- 新字段：全部学科（B9-9）
        "ontologies": [_ontology_summary(spec) for spec in registry.all()],
    }


def _ontology_summary(spec) -> dict:
    """一个本体的前端展示形态。

    `subject_tags` 空表示兜底本体（generic）—— 前端据此不把它放进学科下拉，
    但要在「本体」页签里显示（用户需要知道「认不出的学科走这套」）。
    """
    return {
        "id": spec.id,
        "name": spec.name,
        "extractor_kind": spec.extractor_kind,
        "subject_tags": list(spec.subject_tags),
        "term_count": spec.term_count,
        "is_fallback": spec.is_fallback,
        "notes": spec.notes,
        "entity_types": [
            {"id": e.id, "label": e.label, "description": e.description}
            for e in spec.entity_types
        ],
        "predicates": [
            {
                "id": p.id,
                "label": p.label,
                "description": p.description,
                "subject_types": list(p.subject_types),
                "object_types": list(p.object_types),
            }
            for p in spec.predicates
        ],
    }


@router.get(
    "/expand",
    summary="查询扩展词（图谱给知识库检索供货的取词口）",
)
def expand_terms(
    q: str = Query(..., min_length=1, max_length=256, description="原始查询（中文/英文/混排均可）"),
    limit: int = Query(6, ge=1, le=20, description="最多返回的扩展词数"),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """返回该查询相关的可检索扩展词：`{"terms": ["..."]}`。

    取词逻辑见 `services/kg_expand.py`：命中实体（含 `attributes["aliases"]` 别名）
    与其关系邻居，英文词只给「语料里实际出现的写法」（ascii 别名 / 双语词表），
    绝不把中文原样塞进检索词。消费方（rag 侧取词）由组长按此结构接入。

    确定性口径：不调大模型、只读库——同一查询永远返回同一批词，评测可复跑。
    """
    return {"terms": kg_expand.expand_terms(db, q, limit=limit)}


@router.post(
    "/analyze",
    response_model=AnalyzeResult,
    status_code=status.HTTP_201_CREATED,
    summary="分析文献：抽取工艺参数并标注缺陷（管理员）",
)
def analyze(
    payload: AnalyzeRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AnalyzeResult:
    """对指定（或全部）文献做领域分析；结果带分块锚点，可回溯原文。"""
    if payload.document_ids:
        documents = list(
            db.scalars(select(Document).where(Document.id.in_(payload.document_ids))).all()
        )
        if len(documents) != len(set(payload.document_ids)):
            raise ApiError(404, "DOCUMENT_NOT_FOUND", "部分文献不存在")
    else:
        documents = list(db.scalars(select(Document)).all())
    if not documents:
        raise ApiError(422, "NO_DOCUMENTS", "文献库为空，无法分析")

    result = analysis_service.analyze_documents(db, documents, actor=current_user, request=request)
    return AnalyzeResult(
        **result,
        message=f"已分析 {result['documents']} 篇文献，抽取参数 {result['parameters']} 条、缺陷标注 {result['defects']} 处",
    )


@router.get(
    "/parameters/quality",
    response_model=ParameterQuality,
    summary="抽取质量概览（越界值与低置信度优先复核）",
)
def parameter_quality(
    _: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ParameterQuality:
    return ParameterQuality(**analysis_service.parameter_quality(db))


@router.get(
    "/parameters",
    response_model=list[ProcessParameterPublic],
    summary="查询工艺参数抽取结果（可溯源）",
)
def list_parameters(
    response: Response,
    document_id: uuid.UUID | None = Query(default=None),
    canonical: str | None = Query(default=None, max_length=64),
    min_confidence: float = Query(default=0.0, ge=0.0, le=1.0),
    outliers_only: bool = Query(default=False, description="仅看越界（可疑）值"),
    offset: int = Query(default=0, ge=0, description="跳过前 N 条（分页）"),
    limit: int = Query(default=200, ge=1, le=1000),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ProcessParameterPublic]:
    """分页查参数。**总数走 `X-Total-Count` 响应头**，不改响应体结构。

    ## 为什么用响应头而不是 `{items, total}`

    这个接口原来返回裸数组，前端 `apiListParameters` 直接当数组用。
    改成包装对象要同时改类型、调用方、测试三处，而收益只有「总数放的位置不同」。

    响应头是 HTTP 的标准做法（GitHub / GitLab API 都这么干），
    加它不动 `response_model`，旧调用方拿到的东西一模一样。

    ## 为什么要给总数

    只给 `offset` / `limit` 而不知道总数，前端算不出「共几页」，
    分页器只能显示「上一页 / 下一页」，用户不知道自己在第几页、还有多少。
    实测参数 577 条，没有总数就没法告诉人「这一页是 576–577，共 577」。
    """
    rows = analysis_service.list_parameters(
        db,
        document_id=document_id,
        canonical=canonical,
        min_confidence=min_confidence,
        outliers_only=outliers_only,
        offset=offset,
        limit=limit,
    )
    total = analysis_service.count_parameters(
        db,
        document_id=document_id,
        canonical=canonical,
        min_confidence=min_confidence,
        outliers_only=outliers_only,
    )
    response.headers["X-Total-Count"] = str(total)
    # 跨域部署时前端要能读到这个头（默认只暴露少数几个）
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count"
    return [_parameter_public(row) for row in rows]


@router.get(
    "/defects",
    response_model=list[DefectAnnotationPublic],
    summary="查询缺陷标注（含否定语境标记）",
)
def list_defects(
    response: Response,
    document_id: uuid.UUID | None = Query(default=None),
    canonical: str | None = Query(default=None, max_length=64),
    evidence_kind: str | None = Query(default=None, pattern="^(observed|suppressed)$"),
    offset: int = Query(default=0, ge=0, description="跳过前 N 条（分页）"),
    limit: int = Query(default=200, ge=1, le=1000),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DefectAnnotationPublic]:
    """分页查缺陷标注。总数走 `X-Total-Count`，理由见 `list_parameters`。"""
    rows = analysis_service.list_defects(
        db,
        document_id=document_id,
        canonical=canonical,
        evidence_kind=evidence_kind,
        offset=offset,
        limit=limit,
    )
    total = analysis_service.count_defects(
        db,
        document_id=document_id,
        canonical=canonical,
        evidence_kind=evidence_kind,
    )
    response.headers["X-Total-Count"] = str(total)
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count"
    return [DefectAnnotationPublic.model_validate(row) for row in rows]


@router.post(
    "/graph/build",
    response_model=GraphBuildResult,
    summary="重建知识图谱（管理员，整体重建派生数据）",
)
def build_graph(
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> GraphBuildResult:
    """从文献抽取结果重建「材料—工艺—参数—缺陷—性能」图谱。"""
    result = graph_service.build_graph(db, actor=current_user, request=request)
    preserved = (
        f"；保留人工锁定实体 {result['locked_entities_preserved']} 个、"
        f"锁定关系 {result['locked_relations_restored']} 条"
        f"（丢弃 {result['locked_relations_dropped']} 条端点已消失的锁定关系）"
        f"；套用合并映射 {result['merge_mappings_applied']} 条"
    )
    return GraphBuildResult(
        **result,
        message=(
            f"已处理 {result['documents_processed']} 篇文献，实体 {result['entity_total']} 个、"
            f"关系 {result['relation_total']} 条，耗时 {result['duration_ms']} ms"
            f"{_describe_sources(result.get('sources'))}"
            f"{preserved}"
        ),
    )


def _describe_sources(sources: dict[str, int] | None) -> str:
    """把来源分布写成一句人话（B9-8）。

    为什么要进 message 而不是只放在 JSON 字段里：构建完成现在是一句 toast，
    用户不会去展开 JSON。而「这个图有多少是模型给的」正是他最该知道的事 ——
    词典抽的是确定的，模型抽的是有依据但可能不全的，两者可信度不同。

    只在**真的有模型参与**时才提，纯词典路径不啰嗦（那是历史行为，没变化）。
    """
    if not sources:
        return ""
    llm = sources.get("llm", 0)
    merged = sources.get("merged", 0)
    if not llm and not merged:
        return ""
    parts = []
    if llm:
        parts.append(f"{llm} 个由模型抽取")
    if merged:
        parts.append(f"{merged} 个两种来源都有")
    return "（其中 " + "、".join(parts) + "，可在实体详情查看依据）"


@router.get("/graph/stats", response_model=GraphStats, summary="图谱规模统计")
def graph_stats(_: User = Depends(get_current_user), db: Session = Depends(get_db)) -> GraphStats:
    return GraphStats(**graph_service.graph_stats(db))


@router.get(
    "/graph/entities",
    response_model=list[GraphEntityPublic],
    summary="检索图谱实体",
)
def search_entities(
    response: Response,
    keyword: str | None = Query(default=None, max_length=128),
    entity_type: EntityType | None = Query(default=None),
    offset: int = Query(default=0, ge=0, description="跳过前 N 条（分页）"),
    limit: int = Query(default=50, ge=1, le=500),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[GraphEntityPublic]:
    """分页检索实体。总数走 `X-Total-Count`，理由见 `list_parameters`。"""
    rows = graph_service.search_entities(
        db,
        keyword=keyword,
        entity_type=entity_type.value if entity_type else None,
        offset=offset,
        limit=limit,
    )
    total = graph_service.count_entities(
        db, keyword=keyword, entity_type=entity_type.value if entity_type else None
    )
    response.headers["X-Total-Count"] = str(total)
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count"
    return [GraphEntityPublic.model_validate(row) for row in rows]


@router.get(
    "/graph/effects",
    response_model=ParameterEffects,
    summary="参数影响聚合（对缺陷/性能的净极性与支持度）",
)
def parameter_effects(
    keyword: str = Query(..., min_length=1, max_length=64),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ParameterEffects:
    return ParameterEffects(**graph_service.infer_parameter_effects(db, keyword=keyword))


@router.get(
    "/graph/paths",
    response_model=list[PathResult],
    summary="路径查询（图谱推理，最多 3 跳）",
)
def find_paths(
    source_id: uuid.UUID = Query(...),
    target_id: uuid.UUID = Query(...),
    max_hops: int = Query(default=3, ge=1, le=6),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[PathResult]:
    return [
        PathResult(**item)
        for item in graph_service.find_paths(
            db, source_id=source_id, target_id=target_id, max_hops=max_hops
        )
    ]


@router.get(
    "/graph/entities/{entity_id}/neighbors",
    response_model=EntityNeighbors,
    summary="邻居查询",
)
def entity_neighbors(
    entity_id: uuid.UUID,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EntityNeighbors:
    return EntityNeighbors(**graph_service.entity_neighbors(db, entity_id=entity_id))


# ---------------- 实体模块与双向链接（FR5.3 增强） ----------------


@router.get(
    "/graph/entities/{entity_id}",
    response_model=EntityDetail,
    summary="实体详情（含链接规模与属性）",
)
def entity_detail(
    entity_id: uuid.UUID,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EntityDetail:
    return EntityDetail(**graph_service.entity_detail(db, entity_id=entity_id))


@router.get(
    "/graph/entities/{entity_id}/links",
    response_model=EntityLinks,
    summary="实体链接（正向链接 + 反向链接，含双向标记与证据）",
)
def entity_links(
    entity_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EntityLinks:
    """正向链接为本实体指向他者；反向链接为指向本实体；双向=两个实体间存在方向相反的关系对。"""
    return EntityLinks(**graph_service.entity_links(db, entity_id=entity_id, limit=limit))


@router.get(
    "/graph/entities/{entity_id}/backlinks",
    response_model=EntityBacklinks,
    summary="反向链接 / 双向链接视图（按来源实体聚合）",
)
def entity_backlinks(
    entity_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    limit_per_entity: int = Query(20, ge=1, le=100),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EntityBacklinks:
    return EntityBacklinks(
        **graph_service.backlinks(
            db, entity_id=entity_id, limit=limit, limit_per_entity=limit_per_entity
        )
    )


@router.post(
    "/graph/entities",
    response_model=GraphEntityPublic,
    status_code=status.HTTP_201_CREATED,
    summary="人工新建实体（管理员）",
)
def create_entity(
    payload: EntityCreate,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> GraphEntityPublic:
    """同类型下同名实体已存在时返回 409，并给出已有实体 id（不静默合并）。"""
    entity = graph_service.create_entity(
        db,
        actor=current_user,
        entity_type=payload.entity_type.value,
        display_name=payload.display_name,
        attributes=payload.attributes,
        request=request,
    )
    return GraphEntityPublic.model_validate(entity)


@router.patch(
    "/graph/entities/{entity_id}",
    response_model=GraphEntityPublic,
    summary="更新实体名称或属性（管理员）",
)
def update_entity(
    entity_id: uuid.UUID,
    payload: EntityUpdate,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> GraphEntityPublic:
    entity = graph_service.update_entity(
        db,
        actor=current_user,
        entity_id=entity_id,
        display_name=payload.display_name,
        attributes=payload.attributes,
        request=request,
    )
    return GraphEntityPublic.model_validate(entity)


@router.delete(
    "/graph/entities/{entity_id}",
    response_model=MutationResult,
    summary="删除实体及其关系（管理员）",
)
def delete_entity(
    entity_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> MutationResult:
    data = graph_service.delete_entity(db, actor=current_user, entity_id=entity_id, request=request)
    return MutationResult(
        message=f"已删除实体，同时清理 {data['relations_removed']} 条关系",
        detail=dict(data),
    )


@router.post(
    "/graph/entities/{entity_id}/merge",
    response_model=MutationResult,
    summary="合并实体（管理员）：payload.source_id 并入路径上的实体",
)
def merge_entity(
    entity_id: uuid.UUID,
    payload: EntityMerge,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> MutationResult:
    """把 source_id 指向的实体合并进路径参数上的目标实体（同类型才允许）。"""
    data = graph_service.merge_entities(
        db,
        actor=current_user,
        source_id=payload.source_id,
        target_id=entity_id,
        note=payload.note,
        request=request,
    )
    return MutationResult(
        message=(
            f"已合并「{data['merged_source']['name']}」→「{data['target']['name']}」"
            f"（移入 {data['relations_moved']} 条、去重丢弃 {data['relations_dropped']} 条）；"
            f"已写入合并映射并锁定目标实体，重建图谱后仍生效"
        ),
        detail=dict(data),
    )


@router.post(
    "/graph/entities/{entity_id}/lock",
    response_model=GraphEntityPublic,
    summary="锁定/解锁实体（管理员，锁定后重建图谱保留）",
)
def lock_entity(
    entity_id: uuid.UUID,
    payload: EntityLockRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> GraphEntityPublic:
    entity = graph_service.set_entity_lock(
        db,
        actor=current_user,
        entity_id=entity_id,
        locked=payload.locked,
        note=payload.note,
        request=request,
    )
    return GraphEntityPublic.model_validate(entity)


@router.post(
    "/graph/relations/{relation_id}/lock",
    response_model=MutationResult,
    summary="锁定/解锁关系（管理员，锁定后重建图谱保留）",
)
def lock_relation(
    relation_id: uuid.UUID,
    payload: RelationLockRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> MutationResult:
    relation = graph_service.set_relation_lock(
        db,
        actor=current_user,
        relation_id=relation_id,
        locked=payload.locked,
        request=request,
    )
    return MutationResult(
        message=f"关系已{'锁定' if payload.locked else '解锁'}",
        detail={"relation_id": str(relation.id), "locked": bool(relation.locked)},
    )


@router.get(
    "/graph/merges",
    response_model=list[MergeMappingPublic],
    summary="合并映射列表（管理员）",
)
def list_merge_mappings(
    limit: int = Query(200, ge=1, le=500),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list:
    """每条映射代表一次人工合并（source 名称 → target 名称），重建图谱时自动套用。"""
    return graph_service.list_merge_mappings(db, limit=limit)


@router.delete(
    "/graph/merges/{mapping_id}",
    response_model=MutationResult,
    summary="取消合并映射（管理员）",
)
def delete_merge_mapping(
    mapping_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> MutationResult:
    data = graph_service.delete_merge_mapping(
        db, actor=current_user, mapping_id=mapping_id, request=request
    )
    return MutationResult(message="合并映射已取消", detail=dict(data))


@router.post(
    "/graph/relations",
    response_model=MutationResult,
    status_code=status.HTTP_201_CREATED,
    summary="人工新增关系（管理员，构建双向链接）",
)
def create_relation(
    payload: RelationCreate,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> MutationResult:
    """重复三元组返回 409；如需双向链接，请再新增一条反向关系。"""
    relation = graph_service.create_relation(
        db,
        actor=current_user,
        subject_id=payload.subject_id,
        predicate=payload.predicate.value,
        object_id=payload.object_id,
        polarity=payload.polarity,
        confidence=payload.confidence,
        note=payload.note,
        document_id=payload.document_id,
        request=request,
    )
    return MutationResult(
        message="关系已创建；如需双向链接，请再创建一条反向关系",
        detail={
            "relation_id": str(relation.id),
            "subject_id": str(relation.subject_id),
            "object_id": str(relation.object_id),
            "predicate": relation.predicate,
        },
    )


@router.delete(
    "/graph/relations/{relation_id}",
    response_model=MutationResult,
    summary="删除关系（管理员）",
)
def delete_relation(
    relation_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> MutationResult:
    data = graph_service.delete_relation(
        db, actor=current_user, relation_id=relation_id, request=request
    )
    return MutationResult(message="关系已删除", detail=dict(data))


@router.get(
    "/graph/entities/{entity_id}/profile",
    response_model=MaterialProfile,
    summary="材料画像（工艺/参数/缺陷/性能聚合）",
)
def material_profile(
    entity_id: uuid.UUID,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MaterialProfile:
    data = graph_service.infer_material_profile(db, entity_id=entity_id)
    return MaterialProfile(material=data["material"], **data["profile"])


@router.get("/plans/stats", response_model=PlanStats, summary="推荐方案可行性统计（管理员）")
def plan_stats(_: User = Depends(require_admin), db: Session = Depends(get_db)) -> PlanStats:
    return PlanStats(**recommend_service.plan_evaluation_stats(db))


@router.post(
    "/plans",
    response_model=ExperimentPlanPublic,
    status_code=status.HTTP_201_CREATED,
    summary="按目标性能推荐参数组合（FR5.4）",
)
def recommend_plan(
    payload: PlanRecommendRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentPlanPublic:
    """推荐基于文献证据聚合，非物理仿真；证据不足时明确拒绝（409）。"""
    plan = recommend_service.recommend_parameters(
        db,
        actor=current_user,
        target_property=payload.target_property,
        target_value=payload.target_value,
        material=payload.material,
        max_values=payload.max_values,
        request=request,
    )
    return ExperimentPlanPublic.model_validate(plan)


@router.get("/plans", response_model=list[ExperimentPlanPublic], summary="方案列表")
def list_plans(
    mine: bool = Query(default=False, description="管理员可选仅看自己"),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ExperimentPlanPublic]:
    rows = recommend_service.list_plans(db, user=current_user, mine=mine, limit=limit)
    return [ExperimentPlanPublic.model_validate(row) for row in rows]


@router.get("/plans/{plan_id}", response_model=ExperimentPlanPublic, summary="方案详情")
def get_plan(
    plan_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentPlanPublic:
    plan = recommend_service.get_plan(db, user=current_user, plan_id=plan_id)
    return ExperimentPlanPublic.model_validate(plan)


@router.post(
    "/plans/{plan_id}/evaluate",
    response_model=ExperimentPlanPublic,
    summary="记录人工可行性评估（5 分制，≥4 视为可行）",
)
def evaluate_plan(
    plan_id: uuid.UUID,
    payload: PlanEvaluateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentPlanPublic:
    plan = recommend_service.get_plan(db, user=current_user, plan_id=plan_id)
    updated = recommend_service.evaluate_plan(
        db,
        actor=current_user,
        plan=plan,
        feasibility_score=payload.feasibility_score,
        note=payload.note,
        request=request,
    )
    return ExperimentPlanPublic.model_validate(updated)


@router.get(
    "/graph/years",
    response_model=GraphYears,
    summary="图谱的年份分布（B7-5 时间轴滑块的刻度）",
)
def graph_years(
    ontology: str | None = Query(
        default=None, description="按本体统计：material / finance；不传则两套混合"
    ),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GraphYears:
    """每一年有多少条关系，给时间轴滑块定上下界与画量。

    ## 为什么单独一个端点，不塞进 subgraph

    滑块要在**首次渲染之前**就知道范围（否则先画出全图再跳到某一年，用户会看到闪一下）。
    塞进 subgraph 的话，前端必须先拿一次全图才知道滑块该多宽 ——
    而 subgraph 是按度数截断的，`total_edges` 是截断后的数，做不出真实刻度。

    ## `relations_without_year` 为什么单独返回

    没有年份证据的边**不属于任何一年**。把它们塞进最早那一年，
    会让 2004 凭空多出一批边，早期曲线整个失真；直接丢掉又会让
    「关系总数」对不上。如实返回两个数，前端在提示里说明。
    """
    return GraphYears.model_validate(graph_view.year_index(db, ontology=ontology))


@router.get(
    "/graph/subgraph",
    response_model=GraphSubgraph,
    summary="取可视化子图（D-1，规模封顶）",
)
def graph_subgraph(
    center_id: uuid.UUID | None = Query(default=None, description="不传则按度数取图谱主干"),
    max_nodes: int = Query(default=80, ge=5, le=300),
    ontology: str | None = Query(
        default=None,
        # 描述里**不要写死具体本体名**：B9-9 起可选值来自注册表，
        # 写死 material / finance 会让新学科（generic）看起来不支持。
        description="按本体筛（`/domain/ontology` 的 ontologies[].id）；不传则全部混合",
    ),
    year_from: int | None = Query(
        default=None, ge=1900, le=2200, description="只看该年起首次出现的关系（B7-5）"
    ),
    year_to: int | None = Query(
        default=None, ge=1900, le=2200, description="只看该年止首次出现的关系（B7-5）"
    ),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GraphSubgraph:
    """返回用于力导向图的节点与边。

    必须做规模封顶：真实库的关系数是演示库数十倍，一次性返回全图会让浏览器卡死。
    截断时 `truncated=true`，前端据此提示"仅展示主干"。

    `ontology` 是必需的筛选项而非锦上添花：材料的边数是金融的 4 倍，
    不筛的话按度数取前 80 个节点全是材料，金融一个都露不出来。

    年份区间（B7-5）在**取 top-N 之前**生效：先按年份筛关系，再在剩下的关系上
    算度数。反过来的话 2004 年的低频关系永远进不了 top-120，滑块滑到早期一片空白。
    """
    result = graph_view.subgraph(
        db,
        center_id=center_id,
        max_nodes=max_nodes,
        ontology=ontology,
        year_from=year_from,
        year_to=year_to,
    )
    return GraphSubgraph.model_validate(result)


@router.get(
    "/graph/gaps",
    response_model=GraphGapsResponse,
    summary="研究空白候选：有共同邻居但彼此没有直接边的实体对（P5）",
)
def graph_gaps(
    limit: int = Query(default=10, ge=1, le=50, description="返回多少条候选"),
    min_common: int = Query(
        default=2,
        ge=1,
        le=10,
        description="最少共享几个邻居才算候选（默认 2：只共享 1 个的大多是同一 hub 的兄弟节点）",
    ),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GraphGapsResponse:
    """纯查询：只读图谱关系、在内存里算「共同邻居」，**不写库、不调模型**。

    只出候选不下结论 —— 「没有直接边」不等于「没人研究过」，`note` 里写明了这一点。
    """
    return GraphGapsResponse.model_validate(
        gaps_service.find_gaps(db, limit=limit, min_common=min_common)
    )
