/**
 * 趋势雷达的展示工具（P7，2026-12-16）。
 *
 * 纯函数：窗口文案、峰值说明、趋势中文字、单列说明 —— 图表外的文字都能被单测钉住。
 */

import type { TrendDirection, TrendHotTerm, TrendRadar } from "@/api/library";
import { CHART_COLORS } from "@/utils/chart-theme";

/** 可选的窗口（近 3 年 / 近 5 年）。默认 5 年，与计划口径一致。 */
export const TREND_YEAR_OPTIONS = [3, 5] as const;

/**
 * 6 个方向的分类色。
 *
 * 色盲安全调色板 Okabe–Ito（与 `constants/figure.ts` 的 okabe 主题同源），
 * 跳过 `#F0E442`（黄）—— 它在纸色底上对比不足，在 `figure.ts` 的注释里也有同样结论。
 * 第一个用墨色 `CHART_COLORS[0]`：与全站「一图一墨」一致，通常也是文献最多的方向。
 */
export const DIRECTION_COLORS = [
  CHART_COLORS[0],
  "#0072B2",
  "#D55E00",
  "#009E73",
  "#CC79A7",
  "#E69F00",
];

/** 「2022–2026」/ 单个年份。 */
export function windowLabel(years: ReadonlyArray<number>): string {
  if (years.length === 0) return "";
  if (years.length === 1) return String(years[0]);
  return `${years[0]}–${years[years.length - 1]}`;
}

/** 热点词的趋势中文：up → 升温，down → 降温，其余 → 持平。 */
export function trendLabel(trend: string): string {
  if (trend === "up") return "升温";
  if (trend === "down") return "降温";
  return "持平";
}

/** 峰值说明：`峰值 2025 年（17 篇）`；窗口内 0 篇时 `窗口内 0 篇`。 */
export function directionPeak(direction: TrendDirection): string {
  if (direction.peak_year === null || direction.peak_count === 0) return "窗口内 0 篇";
  return `峰值 ${direction.peak_year} 年（${direction.peak_count} 篇）`;
}

/**
 * 单列说明：「年份为空 0 篇 · 早于窗口 249 篇」。
 * 这两个数**不进图**（见后端 `NOTE`）；单独写出来是为了让人知道它们没被吞掉。
 */
export function separatedLine(radar: Pick<TrendRadar, "no_year" | "older">): string {
  return `年份为空 ${radar.no_year} 篇 · 早于窗口 ${radar.older} 篇（不混入上面的年份）`;
}

/** 热词的趋势语义（与 `trendLabel` 对应，用于样式/排序）。 */
export function trendTone(term: Pick<TrendHotTerm, "trend">): "up" | "down" | "flat" {
  if (term.trend === "up") return "up";
  if (term.trend === "down") return "down";
  return "flat";
}
