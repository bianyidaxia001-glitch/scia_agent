/**
 * IDR 评分的显示规则（2026-11-22 从 `IdeaView.vue` 抽出）。
 *
 * 详情抽屉与列表页都要用：列表用小标签、详情用进度条与综合分标签，
 * 但「多少分算好」必须只有一处定义 —— 否则两边会慢慢调出门槛不一致。
 */

/** 评分色：低饱和状态色（成功绿 / 警示琥珀 / 错误红），禁艳色。 */
export function scoreColor(value: number): string {
  if (value >= 0.75) {
    return "#16a34a";
  }
  return value >= 0.5 ? "#d97706" : "#dc2626";
}

/** 评分标签浅底样式：同色系浅底 + 深字，替代 effect="dark" 的实心色块。 */
export function scoreTagStyle(value: number): Record<string, string> {
  const tones: Record<string, { bg: string; fg: string }> = {
    "#16a34a": { bg: "#f0fdf4", fg: "#16a34a" },
    "#d97706": { bg: "#fffbeb", fg: "#b45309" },
    "#dc2626": { bg: "#fef2f2", fg: "#dc2626" },
  };
  return tones[scoreColor(value)] ?? { bg: "#f2f3f5", fg: "#4e5969" };
}

/** 0–1 的分值显示成百分比；null 显示「—」（拿不到 ≠ 0 分）。 */
export function pct(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}
