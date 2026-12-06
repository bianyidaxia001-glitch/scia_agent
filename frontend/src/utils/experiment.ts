/**
 * 实验记录的展示逻辑（菜单 #6 左栏）。
 *
 * 抽成纯函数便于测试。这里钉的是「显示错了也不报错」的几处：
 * 1. 状态必须翻成中文并带颜色，不能把 planning/finished 直接露给用户；
 * 2. 指标有可能是文本值（模型或用户填「未测」），不能当数字格式化；
 * 3. 工艺条件键是自由命名，要能容忍空值与嵌套结构而不崩。
 */

import type { ExperimentRecord, ExperimentStatus, MetricItem } from "@/api/experiments";

export interface StatusMeta {
  value: ExperimentStatus;
  label: string;
  /** Element Plus tag type。 */
  type: "info" | "primary" | "success" | "danger";
}

export const STATUS_META: readonly StatusMeta[] = [
  { value: "planning", label: "计划中", type: "info" },
  { value: "running", label: "进行中", type: "primary" },
  { value: "finished", label: "已完成", type: "success" },
  { value: "failed", label: "失败", type: "danger" },
] as const;

/**
 * 状态标签。未知状态按「计划中」显示，不抛错——
 * 后端以后加状态时页面不至于白屏。
 */
export function statusBadge(status: string | null | undefined): StatusMeta {
  return STATUS_META.find((s) => s.value === status) ?? STATUS_META[0];
}

/** 数值是否可格式化：排除 null / 空串 / NaN。 */
export function isNumericValue(value: unknown): boolean {
  if (value === null || value === undefined || value === "") {
    return false;
  }
  return Number.isFinite(Number(value));
}

/**
 * 单条指标显示文本，如「抗拉强度 320 MPa」「备注 未测」。
 *
 * 数值不强行补小数位：320 就显示 320，320.5 显示 320.5。
 * 单位为空时不补空格，避免出现「320 」这种尾随空格。
 */
export function formatMetric(metric: MetricItem): string {
  const name = (metric.name ?? "").trim();
  const unit = (metric.unit ?? "").trim();
  const raw = metric.value;

  if (raw === null || raw === undefined || raw === "") {
    return unit ? `${name} ${unit}`.trim() : name;
  }

  const valueText = isNumericValue(raw) ? String(Number(raw)) : String(raw);
  const withUnit = unit ? `${valueText} ${unit}` : valueText;
  return name ? `${name} ${withUnit}` : withUnit;
}

/** 能把数值转成数字的指标数量——决定这条记录能不能参与对比。 */
export function comparableMetricCount(record: ExperimentRecord): number {
  return (record.metrics ?? []).filter((m) => isNumericValue(m.value)).length;
}

export interface ConditionRow {
  label: string;
  value: string;
}

/**
 * 工艺条件摊平成可显示的键值行。
 *
 * 值为对象/数组时序列化成 JSON 字符串——不这么做会渲染成 [object Object]。
 */
export function conditionRows(conditions: Record<string, unknown> | null | undefined): ConditionRow[] {
  if (!conditions) {
    return [];
  }
  return Object.entries(conditions)
    .filter(([k]) => k.trim().length > 0)
    .map(([label, raw]) => {
      let value: string;
      if (raw === null || raw === undefined || raw === "") {
        value = "—";
      } else if (typeof raw === "object") {
        value = JSON.stringify(raw);
      } else {
        value = String(raw);
      }
      return { label, value };
    });
}

/** 统计各状态数量，用于列表上方的筛选按钮角标。 */
export function statusCounts(records: ExperimentRecord[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const r of records) {
    const key = r.status || "planning";
    counts[key] = (counts[key] ?? 0) + 1;
  }
  return counts;
}

// ---------- 对比表（菜单 #6 右栏） ----------

export interface CompareCell {
  /** 展示文本，缺失时为空字符串。 */
  text: string;
  /** 缺失（null）与真实 0 必须区分：0 是「测出来是 0」，缺失是「没数据」。 */
  missing: boolean;
}

/** 格式化对比表里的数值单元格。 */
export function formatCompareValue(
  value: number | null | undefined,
  unit: string | null | undefined
): CompareCell {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return { text: "—", missing: true };
  }
  const u = (unit ?? "").trim();
  const num = String(value);
  return { text: u ? `${num} ${u}` : num, missing: false };
}

export type CompareVerdict = "better" | "worse" | "same" | "unknown";

/**
 * 判断我的值相对文献是优还是劣。
 *
 * `higherIsBetter` 决定方向：致密度、强度是越高越好；
 * 孔隙率、误差是越低越好。搞反了会把「我更好」显示成「我落后」。
 */
export function compareVerdict(
  mine: number | null,
  literatureBest: number | null,
  higherIsBetter = true
): CompareVerdict {
  if (mine === null || literatureBest === null) {
    return "unknown";
  }
  if (mine === literatureBest) {
    return "same";
  }
  const better = higherIsBetter ? mine > literatureBest : mine < literatureBest;
  return better ? "better" : "worse";
}

/** 差值展示，带正负号；缺失时返回空。 */
export function formatDelta(
  delta: number | null | undefined,
  unit?: string | null
): string {
  if (delta === null || delta === undefined || !Number.isFinite(delta)) {
    return "";
  }
  const sign = delta > 0 ? "+" : "";
  const u = (unit ?? "").trim();
  const base = `${sign}${Number(delta.toFixed(4))}`;
  return u ? `${base} ${u}` : base;
}

/**
 * 指标名是否「越低越好」。
 *
 * 只覆盖明确的负向指标；命中不了就按「越高越好」，
 * 因为工程指标里多数（强度、致密度、硬度）确实是越高越好。
 */
const LOWER_IS_BETTER = ["孔隙", "误差", "缺陷", "粗糙度", "裂纹", "成本", "时间", "residual"];

export function isLowerBetter(metric: string): boolean {
  const m = metric.toLowerCase();
  return LOWER_IS_BETTER.some((w) => m.includes(w));
}

/**
 * 一条实验记录 → 带到论文页的「结果章取材提示」（B4-25 第 4 条链路）。
 *
 * ## 为什么要把指标也带过去
 *
 * 只带记录标题的话，用户跳到论文页还得回实验页抄一遍数字 —— 而「结果」章
 * 恰恰是最需要具体数值的一章。带过去之后，提示落在生成输入框里，
 * 用户能看见、能改、能删，比让他自己回忆强。
 *
 * ## 为什么截断
 *
 * `metrics` 走的是 URL query。10 条指标拼起来能到 400+ 字，加上中文百分号
 * 编码后 URL 会超过部分代理的上限（也难看）。取前 4 条：一张图/一张表
 * 通常也就报 3–5 个核心指标，4 条足够让作者知道「这些数从哪来」，
 * 剩下的他在论文页自己补更准确。
 *
 * ## 为什么用「；」分隔而不是逗号
 *
 * 逗号在 query 里要做百分号编码，而中文分号编码后也很长 —— 但更重要的是
 * 指标值本身可能出现中英文逗号（「0.8, 0.9」这种区间写法）。用分号切分
 * 在提示语里读起来也更像列举。
 */
export function paperResultHint(record: {
  title?: string | null;
  metrics?: MetricItem[] | null;
}): { from: string; metrics: string } {
  const title = (record.title ?? "").trim();
  // 标题也截断：它在 FlowNext 的 hint 里显示过一次，再进 URL 会重复占长度
  const from = title.length > 60 ? `${title.slice(0, 60)}…` : title;

  const items = (record.metrics ?? [])
    .slice(0, 4)
    // 空指标不占位（否则拼出「；；」）
    .map((metric) => formatMetric(metric).trim())
    .filter((text) => text !== "");

  return { from, metrics: items.join("；") };
}
