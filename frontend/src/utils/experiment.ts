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
