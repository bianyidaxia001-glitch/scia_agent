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
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  predicate: string;
  bidirectional: boolean;
  support_count: number;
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
