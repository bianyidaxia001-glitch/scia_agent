/**
 * 选题方案（菜单 #1）的展示逻辑。
 *
 * 抽成纯函数而不是写在组件里，是为了能测——这几条都是「错了也不报错、
 * 只是显示得不对」的地方：
 * 1. 三个维度的固定顺序与中文名；
 * 2. 模型漏给某个维度时，必须显式显示「未生成」而不是静默少一行，
 *    否则用户以为方案只有两个维度；
 * 3. 来源标签的颜色/text 必须与 source 严格对应——
 *    把推演标成文献支撑是本菜单最严重的事故。
 */

import type {
  EvidenceSource,
  PlanDimensionKey,
  TopicPlanDimension,
  TopicPlanItem,
} from "@/api/topics";

export interface DimensionMeta {
  key: PlanDimensionKey;
  label: string;
}

/** 展示顺序固定：政策 → 市场 → 社会痛点。 */
export const DIMENSION_META: readonly DimensionMeta[] = [
  { key: "policy", label: "政策" },
  { key: "market", label: "市场" },
  { key: "pain_point", label: "社会痛点" },
] as const;

export interface DimensionRow {
  key: PlanDimensionKey;
  label: string;
  /** 缺失时为 null，由 UI 显示「未生成」。 */
  dimension: TopicPlanDimension | null;
}

/**
 * 把方案的三维度展开成固定三行。
 *
 * 不直接用 `Object.entries(plan.dimensions)`：模型漏维度时会少一行，
 * 用户看不出缺了什么。这里保证永远是三行，缺的显式标出来。
 */
export function dimensionRows(plan: TopicPlanItem): DimensionRow[] {
  const dims = plan.dimensions || {};
  return DIMENSION_META.map((meta) => ({
    key: meta.key,
    label: meta.label,
    dimension: dims[meta.key] ?? null,
  }));
}

export interface SourceBadge {
  /** Element Plus 的 tag type：success=绿色，warning=琥珀色。 */
  type: "success" | "warning";
  text: string;
}

/**
 * 来源标签。只认 `literature` 一个值，其余一律按推演处理。
 *
 * 故意不用 `source === "model_inferred"` 分支：后端若新增取值（或返回脏数据），
 * 落到「推演」比落到「文献支撑」安全得多。
 */
export function sourceBadge(source: EvidenceSource | string | null | undefined): SourceBadge {
  if (source === "literature") {
    return { type: "success", text: "文献支撑" };
  }
  return { type: "warning", text: "模型推演" };
}

/** 卡片右上角的依据说明。 */
export function docIdsLabel(docIds: string[] | null | undefined): string {
  const n = docIds?.length ?? 0;
  return n > 0 ? `${n} 篇文献` : "暂无具体文献";
}

/** 批次号取前 8 位展示，完整值太长。 */
export function shortBatchId(batchId: string | null | undefined): string {
  if (!batchId) {
    return "";
  }
  return batchId.slice(0, 8);
}

/**
 * 一条方案能否作为综述主题，能就返回**清洗后的主题**，不能返回 `null`（B4-26）。
 *
 * ## 为什么卡片与页面共用这一个函数
 *
 * 卡片用它判「按钮禁不禁用」，页面用它取「跳转时带的 topic」。两处各写一遍
 * `plan.title.trim()` 会分叉：卡片判 `!title`、页面判 `trim()` 时，
 * 一条只有空格的方案会**按钮可点、点过去主题为空**，综述页收到空白主题后
 * 静默不出结果 —— 比按钮直接禁用难查得多。
 *
 * ## 为什么要 trim
 *
 * 历史批次里模型返回的标题可能带前后空白（也可能是人工粘贴进去的）。
 * 带空白原样传给综述页，用户看到输入框里「似乎有字」但检索结果为空。
 */
export function reviewTopicOfPlan(plan: { title?: string | null }): string | null {
  const topic = (plan.title ?? "").trim();
  return topic === "" ? null : topic;
}
