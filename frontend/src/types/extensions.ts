/**
 * 扩展能力的类型定义（A/B/C/D 组）。
 *
 * 从 `types/api.ts` 拆出来的原因：原文件已 1500+ 行，且这四组类型属于
 * 「新增能力」而非核心领域模型，独立成文件后改动面更清楚。
 * 对外仍由 `@/types/api` 统一导出，调用方无需改 import 路径。
 */

/* ---------------- A 组：文献获取扩展 ---------------- */

/** 检索命中自动入库的只读状态（A-1）。开关与阈值由服务端环境变量控制。 */
export interface AutoImportStatus {
  enabled: boolean;
  min_score: number;
  max_hits: number;
  pending: number;
  eligible: number;
  last_imported: number | null;
  last_at: string | null;
}

/** 一条引文候选（A-2，尚未入库）。 */
export interface CitationCandidate {
  key: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  doi: string | null;
  url: string | null;
  abstract: string | null;
  sources: string[];
  seed_titles: string[];
  in_library: boolean;
  /** 导入时要回传的指针（B3-12）。为 null 表示无法重取元数据 → 不可勾选 */
  source: string | null;
  external_id: string | null;
}

/** 引文扩展中的失败项：不静默跳过，让用户知道为什么少了结果。 */
export interface CitationFailure {
  seed_title: string;
  source: string;
  reason: string;
  kind: string;
}

export interface CitationExpandResult {
  candidates: CitationCandidate[];
  seeds: number;
  queries: number;
  failed: CitationFailure[];
  truncated: boolean;
  direction: string;
  depth: number;
}

/** 引文候选导入失败的一条（B3-12）。 */
export interface CitationImportFailure {
  source: string;
  external_id: string;
  reason: string;
  kind: string;
}

/**
 * 引文候选入库结果（B3-12）。
 *
 * 结构对齐 `ImportResult`（created / duplicates / possible_duplicates / message），
 * 但**多一个 `failed`**：抓元数据会失败（源上已删、无 DOI、限流），
 * 而导入路径不会静默跳过 —— 用户勾了 5 条只进 3 条时必须知道为什么。
 */
export interface CitationImportResult {
  created: { id: string; title: string }[];
  duplicates: { id: string; title: string; reason: string }[];
  possible_duplicates: { id: string; title: string; reason: string }[];
  failed: CitationImportFailure[];
  message: string;
}

/** 一个主题簇（A-3）。 */
export interface TopicCluster {
  label: string;
  keywords: string[];
  all_terms: string[];
  doc_count: number;
  doc_ids: string[];
  heat: number;
  avg_terms: number;
}

export interface TopicClusterResult {
  documents: number;
  labeled: number;
  unlabeled: number;
  terms: number;
  clusters: TopicCluster[];
  isolated_documents: number;
  note: string;
}

/* ---------------- B 组：RAG 扩展 ---------------- */

/** 引用片段的原文回溯结果（B-1）。highlight 为相对 text 的偏移。 */
export interface CitationContext {
  origin: string;
  title: string;
  chunk_index: number;
  text: string;
  char_start: number;
  char_end: number;
  char_count: number;
  text_source: string;
  highlight: { start: number; end: number } | null;
  context_before: string;
  context_after: string;
  note: string;
}

/* ---------------- D 组：图谱可视化 ---------------- */

export interface GraphNode {
  id: string;
  name: string;
  type: string;
  degree: number;
  mentions: number;
  /**
   * 这个实体最早出现在哪一年（B7-5）。
   *
   * `null` = 它参与的边都没有年份证据（那批边拿不到 evidence 里的文献）。
   * **不要当成 0 或最早年**：那会让早期凭空多出一批节点。
   */
  first_year: number | null;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  predicate: string;
  bidirectional: boolean;
  support_count: number;
  /** 支撑文献里最早的一年（B7-5）。`null` = 无年份证据。 */
  first_year: number | null;
}

export interface GraphSubgraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  center_id: string | null;
  truncated: boolean;
  total_nodes: number;
  total_edges: number;
  limit: number;
}

/** 某一年有多少条关系（B7-5 滑块刻度）。 */
export interface GraphYearBucket {
  year: number;
  relations: number;
}

/**
 * 年份索引（B7-5）。
 *
 * ## 为什么要单独一个接口
 *
 * 滑块要在**首次渲染之前**知道范围。塞进 subgraph 的话，前端必须先拿一次
 * 全图才知道滑块多宽 —— 而 subgraph 是按度数截断的，`total_edges` 是截断后的
 * 数，做不出真实刻度。
 */
export interface GraphYears {
  buckets: GraphYearBucket[];
  relations_with_year: number;
  year_from: number | null;
  year_to: number | null;
  /**
   * 没有年份证据的边。
   *
   * 它们**不属于任何一年**：塞进最早那一年会让早期曲线失真，
   * 直接丢掉又会让「关系总数」对不上。UI 上单独说明一句。
   */
  relations_without_year: number;
}

/* ---------------- 引用网络（B3-23） ----------------
 *
 * 与 `CitationExpandResult` 的区别：那个是**列表**（勾选入库用，没有边），
 * 这个是**图**（种子 + 邻居 + 边）。两者形状不同，不能共用模型。
 */

/** 图上的一个节点。 */
export interface CitationGraphNode {
  /** 图内唯一 id：种子的 `doc:<uuid>`，或候选的去重键 */
  id: string;
  label: string;
  /** `seed` 只有一个，其余是 `candidate` */
  kind: "seed" | "candidate";
  year: number | null;
  venue: string | null;
  /** 已经在文献库里（B3-24 起可点节点跳详情） */
  in_library: boolean;
  /** 在库里的那篇文献 id */
  document_id: string | null;
}

/** 图上的一条边。`label` 是中文关系（引用了 / 被引用） */
export interface CitationGraphLink {
  source: string;
  target: string;
  label: string;
}

/** 一张种子图。 */
export interface CitationGraph {
  seed: CitationGraphNode;
  /** 不含种子 —— 种子的样式与位置由前端单独处理 */
  nodes: CitationGraphNode[];
  links: CitationGraphLink[];
  direction: "references" | "citations";
  /** 各源失败明细，不静默跳过 */
  failed: { seed_title: string; source: string; reason: string; kind: string }[];
  truncated: boolean;
}
