/**
 * 执行步骤的纯函数（B5-19）。
 *
 * ## 为什么这些逻辑要单独拿出来
 *
 * 「2/5 完成」「完成于 12-07 14:05」「方案卡片上写什么」三件事都是纯计算，
 * 但它们的错法都不报错：
 * - 进度用 `filter(done).length / length` 算，空数组时得 NaN，界面上是「NaN/0」；
 * - 完成时间直接用 `new Date(iso)`，iOS 不认「2026-12-07T14:05:00」这种无时区格式，
 *   得 Invalid Date（而这个项目的时间戳一律带 +00:00，必须走 `parseApiTime`）；
 * - 方案摘要取 `combinations[0].parameters[0]`，方案没有组合时直接抛
 *   `Cannot read properties of undefined`。
 *
 * 放在这里就能被测试钉住，而不用挂载整个实验页。
 */

import { parseApiTime } from "@/utils/format";
import type { ExperimentStep } from "@/api/experiments";
import type { ExperimentPlan } from "@/types/api";

export interface StepProgress {
  done: number;
  total: number;
  /** 0–100 的整数；total 为 0 时是 0，不是 NaN。 */
  percent: number;
  /** 全部完成。空列表不算完成 —— 「0/0 全部完成」会让人以为做完了。 */
  allDone: boolean;
  /** 给页签角标用的短文本；没有步骤时是空串（不显示角标）。 */
  badge: string;
}

/** 进度。空步骤是「0 条」，不是「全部完成」。 */
export function stepProgress(steps: ExperimentStep[] | null | undefined): StepProgress {
  const list = steps ?? [];
  const total = list.length;
  const done = list.filter((item) => item.done).length;
  return {
    done,
    total,
    percent: total === 0 ? 0 : Math.round((done / total) * 100),
    allDone: total > 0 && done === total,
    badge: total === 0 ? "" : `${done}/${total}`,
  };
}

/**
 * 下一条待做步骤（1-based 序号），全做完或没有步骤时返回 0。
 *
 * 用于「现在该做哪一步」的提示 —— 清单长起来之后，人不想每次从第一条扫。
 */
export function nextStepNo(steps: ExperimentStep[] | null | undefined): number {
  const list = steps ?? [];
  const index = list.findIndex((item) => !item.done);
  return index < 0 ? 0 : index + 1;
}

/**
 * 完成时间的展示文本（本地时区，`MM-DD HH:mm`）。
 *
 * 不带年份：实验步骤的完成时间跨度通常是几天到几周，年份是噪声。
 * 解析失败返回空串（而不是 "Invalid Date"）—— 界面上宁可不显示。
 */
export function formatDoneAt(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = parseApiTime(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (value: number): string => String(value).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/**
 * 手动新增步骤时的文本清洗。
 *
 * 只做 trim + 截断：不清洗标点、不补句号 —— 那是用户自己的话。
 * 空文本返回空串，调用方据此禁用「加」按钮（而不是加一条空步骤进去，
 * 后端也会把它丢掉，用户看到的是「点了没反应」）。
 */
export function cleanStepText(text: string): string {
  return (text ?? "").trim().slice(0, 300);
}

export interface PlanDigest {
  /** 主标题：目标性能 + 方向 + 目标值 */
  title: string;
  /** 副标题：材料 · 证据数 · 置信度 */
  subtitle: string;
  /** 参数名与取值，逐条给前端渲染 */
  params: string[];
  /** 参数组合数量（0 表示方案还没聚合出参数） */
  comboCount: number;
}

const DIRECTION_SIGN: Record<string, string> = {
  higher_better: "≥",
  lower_better: "≤",
};

/** `620.0` 显示成 `620`，`0.5` 仍是 `0.5`。 */
function fmtNumber(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)));
}

function fmtParam(param: Record<string, unknown>): string {
  const name = String(param.name ?? "").trim();
  if (!name) return "";
  const value = String(param.recommended ?? param.most_common ?? "").trim();
  const unit = String(param.unit ?? "").trim();
  if (!value) return `${name}（未给出取值）`;
  return `${name} ${value}${unit ? ` ${unit}` : ""}`;
}

/**
 * 方案的一句话摘要，供「选择方案」列表与转步骤前确认使用。
 *
 * 不返回 HTML、不拼给后端看 —— 后端有自己的拼法（`build_steps_from_plan`），
 * 两处规则各管一处：这里管「选哪个」，那边管「照着做什么」。
 */
export function planDigest(plan: ExperimentPlan): PlanDigest {
  const prop = (plan.target_property ?? "").trim() || "未命名目标";
  const sign = DIRECTION_SIGN[plan.target_direction] ?? "";
  const title =
    plan.target_value === null || plan.target_value === undefined
      ? prop
      : `${prop} ${sign} ${fmtNumber(plan.target_value)}`.trim();

  const bits: string[] = [plan.material?.trim() || "不限材料"];
  bits.push(`${plan.support_count} 个证据分块`);
  bits.push(`置信度 ${Math.round((plan.confidence ?? 0) * 100)}%`);

  const combos = Array.isArray(plan.combinations) ? plan.combinations : [];
  const first = (combos[0] ?? {}) as Record<string, unknown>;
  const rawParams = Array.isArray(first.parameters) ? first.parameters : [];
  const params = rawParams
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    .map(fmtParam)
    .filter((text) => text !== "");

  return { title, subtitle: bits.join(" · "), params, comboCount: combos.length };
}
