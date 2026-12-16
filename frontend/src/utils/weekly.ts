/**
 * 组会一页纸的展示工具（P6，2026-12-16）。
 *
 * 纯函数：时间窗文案、一行摘要 —— 给单测钉住。
 * 正文（可复制的 `text`）由后端拼好，前端不再拼第二份。
 */

import type { WeeklySheet } from "@/api/weekly";

/** 可选的三个时间窗（界面用前两个；30 天是「本月」）。 */
export const WEEKLY_RANGES = [7, 30] as const;

/** 「近 7 天」/「近 30 天」。 */
export function rangeLabel(days: number): string {
  return `近 ${days} 天`;
}

/**
 * 一行摘要：`读 2 篇 · 记 5 条 · 生成 1 项 · 实验 0 个`。
 *
 * 用于对话框标题右侧（一眼看出这段时间有没有东西）。空窗口时返回「这段时间没有记录」。
 */
export function weeklyHeadline(sheet: WeeklySheet): string {
  if (sheet.empty) return "这段时间没有记录";
  const generated = Object.values(sheet.generated).reduce((sum, value) => sum + value, 0);
  return [
    `读 ${sheet.reading.documents} 篇`,
    `记 ${sheet.reading.notes + sheet.reading.annotations} 条`,
    `生成 ${generated} 项`,
    `实验 ${sheet.experiments.touched} 个`,
  ].join(" · ");
}
