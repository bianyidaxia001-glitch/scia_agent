/** 领域专属能力接口（FR5.1—FR5.4：参数抽取 / 缺陷标注 / 知识图谱 / 实验方案推荐）。 */

import { http } from "@/api/http";
import type {
  GraphSubgraph,
  GraphYears,
  AnalyzeResult,
  DefectAnnotation,
  DomainEntityType,
  EntityBacklinks,
  EntityDetail,
  EntityLinks,
  EntityNeighbors,
  ExperimentPlan,
  GraphBuildResult,
  GraphEntity,
  GraphGapsResponse,
  GraphStats,
  MaterialProfile,
  MergeMapping,
  MutationResult,
  ParameterEffects,
  ParameterQuality,
  PathResult,
  PlanStats,
  ProcessParameter,
} from "@/types/api";

// ---------------- 抽取与分析（FR5.1） ----------------

export interface OntologyTerm {
  canonical: string;
  aliases: string[];
}

export interface OntologyEntityType {
  id: string;
  label: string;
  /** 判定标准（什么算这一类、什么不算）。前端「本体」页签与人工评审都看它。 */
  description: string;
}

export interface OntologyPredicate {
  id: string;
  label: string;
  description: string;
  /** 允许的源/目标类型。前端据此说明「这条边为什么能连」。 */
  subject_types: string[];
  object_types: string[];
}

/** 一套学科本体的元信息（B9-9）。前端学科下拉与本体页签的唯一数据源。 */
export interface OntologySummary {
  id: string;
  name: string;
  /** `lexicon` = 词典确定性抽取；`llm` = 模型抽取 */
  extractor_kind: "lexicon" | "llm";
  /** 命这些学科词就走本本体。空数组 = 兜底（generic） */
  subject_tags: string[];
  term_count: number;
  /** 兜底本体（generic）：不放进学科下拉，但要在本体页签里显示 */
  is_fallback: boolean;
  notes: string;
  entity_types: OntologyEntityType[];
  predicates: OntologyPredicate[];
}

export interface OntologyOverview {
  stats: Record<string, number>;
  terms: Record<string, OntologyTerm[]>;
  // 两套本体并存：材料走 terms/stats，金融走这里（2026-11-15 起）
  finance?: {
    stats: Record<string, number>;
    terms: Record<string, OntologyTerm[]>;
    entity_type_labels: Record<string, string>;
    predicate_labels: Record<string, string>;
  };
  /** 全部已注册本体（B9-9）。历史接口没有这个字段，所以是可选的。 */
  ontologies?: OntologySummary[];
}

export async function apiDomainOntology(): Promise<OntologyOverview> {
  const { data } = await http.get<OntologyOverview>("/domain/ontology");
  return data;
}

/**
 * 只要本体列表（B9-9）。
 *
 * 单独一个函数而不是让调用方从 `apiDomainOntology()` 里取 `.ontologies`：
 * 那个接口会连词表全量一起返回（几百 KB），下拉框不需要。
 * 现在后端是同一个端点，所以这里还是走它 —— 但接口形态独立，
 * 将来后端拆成轻量端点时只改这一处。
 */
export async function apiGetOntologyList(): Promise<OntologySummary[]> {
  const overview = await apiDomainOntology();
  return overview.ontologies ?? [];
}

export async function apiAnalyzeDocuments(documentIds: string[]): Promise<AnalyzeResult> {
  const { data } = await http.post(
    "/domain/analyze",
    { document_ids: documentIds },
    // 全库分析可能较慢，覆盖默认 15s 超时
    { timeout: 300000 },
  );
  return data;
}

export async function apiParameterQuality(): Promise<ParameterQuality> {
  const { data } = await http.get("/domain/parameters/quality");
  return data;
}

/**
 * 分页结果。`total` 来自响应头 `X-Total-Count`（后端不改响应体结构）。
 *
 * 为什么不是 `{items, total}` 的响应体：那个接口原来返回裸数组，
 * 改成包装对象要同时动类型、调用方、测试三处，收益只是"总数放在哪"。
 * 响应头是 HTTP 的标准做法，`response_model` 保持不动，旧调用方零影响。
 */
export interface Paged<T> {
  items: T[];
  /** 符合筛选条件的总数（不是本页条数） */
  total: number;
}

export interface DomainParameterQuery {
  document_id?: string;
  canonical?: string;
  min_confidence?: number;
  outliers_only?: boolean;
  /** 跳过前 N 条（服务端分页） */
  offset?: number;
  limit?: number;
}

/**
 * 分页查参数。
 *
 * 2026-12-09 之前这里写死 `limit: 200` 且没有 offset ——
 * 而库里实测有 **577 个参数**，等于 377 条在界面上永远看不到。
 * 那不是"慢"，是不可达。
 */
export async function apiListParameters(
  params: DomainParameterQuery,
): Promise<Paged<ProcessParameter>> {
  const resp = await http.get<ProcessParameter[]>("/domain/parameters", {
    params: {
      document_id: params.document_id || undefined,
      canonical: params.canonical || undefined,
      min_confidence: params.min_confidence ?? undefined,
      outliers_only: params.outliers_only === true ? true : undefined,
      offset: params.offset ?? undefined,
      limit: params.limit ?? 200,
    },
  });
  // 头缺失时 total 退回本页条数 —— 至少分页器不会崩，
  // 只是显示成"只有一页"。比抛异常好：用户还能看到数据。
  const total = Number(resp.headers["x-total-count"] ?? resp.data.length);
  return { items: resp.data, total: Number.isFinite(total) ? total : resp.data.length };
}

export interface DomainDefectQuery {
  document_id?: string;
  canonical?: string;
  evidence_kind?: string;
  offset?: number;
  limit?: number;
}

/** 分页查缺陷标注。理由同 `apiListParameters`（349 行里有 149 条曾不可达）。 */
export async function apiListDefects(
  params: DomainDefectQuery,
): Promise<Paged<DefectAnnotation>> {
  const resp = await http.get<DefectAnnotation[]>("/domain/defects", {
    params: {
      document_id: params.document_id || undefined,
      canonical: params.canonical || undefined,
      evidence_kind: params.evidence_kind || undefined,
      offset: params.offset ?? undefined,
      limit: params.limit ?? 200,
    },
  });
  const total = Number(resp.headers["x-total-count"] ?? resp.data.length);
  return { items: resp.data, total: Number.isFinite(total) ? total : resp.data.length };
}

// ---------------- 知识图谱（FR5.3） ----------------

export async function apiBuildGraph(): Promise<GraphBuildResult> {
  const { data } = await http.post("/domain/graph/build", {}, { timeout: 300000 });
  return data;
}

export async function apiGraphStats(): Promise<GraphStats> {
  const { data } = await http.get("/domain/graph/stats");
  return data;
}

/** 研究空白候选（P5）：两个实体有共同邻居、但彼此没有直接边。纯查询。 */
export async function apiGraphGaps(params: {
  limit?: number;
  min_common?: number;
} = {}): Promise<GraphGapsResponse> {
  const { data } = await http.get<GraphGapsResponse>("/domain/graph/gaps", {
    params: {
      limit: params.limit ?? 10,
      min_common: params.min_common ?? 2,
    },
  });
  return data;
}

/**
 * 分页检索图谱实体。
 *
 * 2026-12-09 之前前端写死 `limit: 100`，而图谱共 **209 个实体** ——
 * 109 个在界面上检索不到。与参数/缺陷表是同一类问题（写入无阻碍、读取不可达）。
 */
export async function apiSearchEntities(params: {
  keyword?: string;
  entity_type?: string;
  offset?: number;
  limit?: number;
}): Promise<Paged<GraphEntity>> {
  const resp = await http.get<GraphEntity[]>("/domain/graph/entities", {
    params: {
      keyword: params.keyword || undefined,
      entity_type: params.entity_type || undefined,
      offset: params.offset ?? undefined,
      limit: params.limit ?? 50,
    },
  });
  const total = Number(resp.headers["x-total-count"] ?? resp.data.length);
  return { items: resp.data, total: Number.isFinite(total) ? total : resp.data.length };
}

export async function apiParameterEffects(keyword: string): Promise<ParameterEffects> {
  const { data } = await http.get("/domain/graph/effects", { params: { keyword } });
  return data;
}

export async function apiFindPaths(params: {
  source_id: string;
  target_id: string;
  max_hops?: number;
}): Promise<PathResult[]> {
  const { data } = await http.get<PathResult[]>("/domain/graph/paths", {
    params: {
      source_id: params.source_id,
      target_id: params.target_id,
      max_hops: params.max_hops ?? 3,
    },
  });
  return data;
}

export async function apiEntityNeighbors(entityId: string): Promise<EntityNeighbors> {
  const { data } = await http.get<EntityNeighbors>(`/domain/graph/entities/${entityId}/neighbors`);
  return data;
}

export async function apiMaterialProfile(entityId: string): Promise<MaterialProfile> {
  const { data } = await http.get<MaterialProfile>(`/domain/graph/entities/${entityId}/profile`);
  return data;
}

// ---------------- 实体模块与双向链接（FR5.3 增强） ----------------

export async function apiEntityDetail(entityId: string): Promise<EntityDetail> {
  const { data } = await http.get<EntityDetail>(`/domain/graph/entities/${entityId}`);
  return data;
}

export async function apiEntityLinks(entityId: string, limit = 100): Promise<EntityLinks> {
  const { data } = await http.get<EntityLinks>(`/domain/graph/entities/${entityId}/links`, {
    params: { limit },
  });
  return data;
}

export async function apiEntityBacklinks(entityId: string, limitPerEntity = 50): Promise<EntityBacklinks> {
  const { data } = await http.get<EntityBacklinks>(`/domain/graph/entities/${entityId}/backlinks`, {
    params: { limit_per_entity: limitPerEntity },
  });
  return data;
}

export interface EntityCreatePayload {
  entity_type: DomainEntityType;
  display_name: string;
  attributes?: Record<string, unknown> | null;
}

export async function apiCreateEntity(payload: EntityCreatePayload): Promise<GraphEntity> {
  const { data } = await http.post<GraphEntity>("/domain/graph/entities", payload);
  return data;
}

export async function apiUpdateEntity(
  entityId: string,
  payload: { display_name?: string | null; attributes?: Record<string, unknown> | null },
): Promise<GraphEntity> {
  const { data } = await http.patch<GraphEntity>(`/domain/graph/entities/${entityId}`, payload);
  return data;
}

export async function apiDeleteEntity(entityId: string): Promise<MutationResult> {
  const { data } = await http.delete<MutationResult>(`/domain/graph/entities/${entityId}`);
  return data;
}

export async function apiMergeEntity(
  targetId: string,
  sourceId: string,
  note?: string | null,
): Promise<MutationResult> {
  const { data } = await http.post<MutationResult>(`/domain/graph/entities/${targetId}/merge`, {
    source_id: sourceId,
    note: note ?? null,
  });
  return data;
}

export interface RelationCreatePayload {
  subject_id: string;
  predicate: string;
  object_id: string;
  polarity?: number;
  confidence?: number;
  note?: string | null;
}

export async function apiCreateRelation(payload: RelationCreatePayload): Promise<MutationResult> {
  const { data } = await http.post<MutationResult>("/domain/graph/relations", payload);
  return data;
}

export async function apiDeleteRelation(relationId: string): Promise<MutationResult> {
  const { data } = await http.delete<MutationResult>(`/domain/graph/relations/${relationId}`);
  return data;
}

// ---------------- 人工锁定与合并映射 ----------------

export async function apiLockEntity(
  entityId: string,
  payload: { locked: boolean; note?: string | null },
): Promise<GraphEntity> {
  const { data } = await http.post<GraphEntity>(`/domain/graph/entities/${entityId}/lock`, {
    locked: payload.locked,
    note: payload.note ?? null,
  });
  return data;
}

export async function apiLockRelation(
  relationId: string,
  locked: boolean,
): Promise<MutationResult> {
  const { data } = await http.post<MutationResult>(`/domain/graph/relations/${relationId}/lock`, {
    locked,
  });
  return data;
}

export async function apiListMergeMappings(limit = 200): Promise<MergeMapping[]> {
  const { data } = await http.get<MergeMapping[]>("/domain/graph/merges", { params: { limit } });
  return data;
}

export async function apiDeleteMergeMapping(mappingId: string): Promise<MutationResult> {
  const { data } = await http.delete<MutationResult>(`/domain/graph/merges/${mappingId}`);
  return data;
}

// ---------------- 实验方案推荐（FR5.4） ----------------

export async function apiPlanStats(): Promise<PlanStats> {
  const { data } = await http.get("/domain/plans/stats");
  return data;
}

export interface PlanRecommendPayload {
  target_property: string;
  target_value?: number | null;
  material?: string | null;
  max_values?: number;
}

export async function apiRecommendPlan(payload: PlanRecommendPayload): Promise<ExperimentPlan> {
  const { data } = await http.post<ExperimentPlan>("/domain/plans", {
    target_property: payload.target_property,
    target_value: payload.target_value ?? null,
    material: payload.material ?? null,
    max_values: payload.max_values ?? 12,
  });
  return data;
}

export async function apiListPlans(params: { mine?: boolean; limit?: number }): Promise<ExperimentPlan[]> {
  const { data } = await http.get<ExperimentPlan[]>("/domain/plans", {
    params: {
      mine: params.mine === true ? true : undefined,
      limit: params.limit ?? 50,
    },
  });
  return data;
}

export async function apiGetPlan(planId: string): Promise<ExperimentPlan> {
  const { data } = await http.get<ExperimentPlan>(`/domain/plans/${planId}`);
  return data;
}

export async function apiEvaluatePlan(
  planId: string,
  payload: { feasibility_score: number; note?: string | null },
): Promise<ExperimentPlan> {
  const { data } = await http.post<ExperimentPlan>(`/domain/plans/${planId}/evaluate`, {
    feasibility_score: payload.feasibility_score,
    note: payload.note ?? null,
  });
  return data;
}

/** 取可视化子图（D-1）；不传 centerId 时按度数取主干。 */
/**
 * 图谱的年份分布（B7-5）。
 *
 * 滑块的两个用途都在这个响应里：`year_from`/`year_to` 定上下界，
 * `buckets` 画每年的量。**在首次渲染子图之前调用** —— 先画全图再跳到某一年
 * 会让用户看到闪一下。
 */
export async function apiGraphYears(params?: {
  /**
   * 本体 id，**从 `/domain/ontology` 的 `ontologies[].id` 取**（C4）。
   *
   * 这里原先是 `"material" | "finance"` 的窄联合 —— 类型层面就把
   * `additive` / `corporate_finance` / `generic` 三个真 id 挡在门外，
   * 于是「通用本体」在界面上根本选不到（B9 做了 15 项，最后一步接不上）。
   * 改成 `string`：值域由后端注册表决定，前端只负责透传。
   */
  ontology?: string;
}): Promise<GraphYears> {
  const { data } = await http.get<GraphYears>(`/domain/graph/years`, {
    params: { ontology: params?.ontology ?? undefined },
  });
  return data;
}

export async function apiGraphSubgraph(params?: {
  centerId?: string;
  maxNodes?: number;
  /** 按本体筛（同上，值域来自 `/domain/ontology`）；不传则全部混合（材料会占满名额）。 */
  ontology?: string;
  /**
   * 只看该年起首次出现的关系（B7-5）。
   *
   * **必须在后端筛，不能拿回来本地筛**：子图是按度数取 top-N 的，
   * 2004 年的关系度数天然低、进不了 top-N，本地筛会让早期年份一片空白。
   */
  yearFrom?: number;
  yearTo?: number;
}): Promise<GraphSubgraph> {
  const { data } = await http.get<GraphSubgraph>(`/domain/graph/subgraph`, {
    params: {
      center_id: params?.centerId ?? undefined,
      max_nodes: params?.maxNodes ?? 80,
      ontology: params?.ontology ?? undefined,
      year_from: params?.yearFrom ?? undefined,
      year_to: params?.yearTo ?? undefined,
    },
  });
  return data;
}
