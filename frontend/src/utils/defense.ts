/**
 * 答辩模拟的展示工具（P2，2026-12-16）。
 *
 * 纯函数：风险文案、风险排序、关键概念解析、待办计数、来源文案 —— 都给单测钉住。
 * 风险三档与后端 `services/defense.py` 同口径：high / medium / low。
 */

export const RISK_LEVELS = ["high", "medium", "low"] as const;

/** 风险等级的渲染权重（越小越靠前）。未知档排最后。 */
export function riskRank(level: string): number {
  const index = (RISK_LEVELS as readonly string[]).indexOf(level);
  return index === -1 ? RISK_LEVELS.length : index;
}

/** 「高风险」/「中风险」/「低风险」；认不出 → 「中风险」（与后端兜底一致）。 */
export function riskLabel(level: string): string {
  switch (level) {
    case "high":
      return "高风险";
    case "medium":
      return "中风险";
    case "low":
      return "低风险";
    default:
      return "中风险";
  }
}

/** 来源类型的中文名。 */
export function sourceTypeLabel(sourceType: string): string {
  if (sourceType === "paper") return "论文草稿";
  if (sourceType === "review") return "文献综述";
  return sourceType;
}

/**
 * 「关键概念」输入 → 数组。
 *
 * 支持中英文逗号、顿号、分号分隔；去空白、去重；最多 5 条（与后端一致）。
 * 空串 → []。
 */
export function parseConcepts(raw: string): string[] {
  const result: string[] = [];
  for (const piece of String(raw ?? "").split(/[,，、;；\n]/)) {
    const text = piece.trim();
    if (text === "" || result.includes(text)) continue;
    result.push(text);
    if (result.length >= 5) break;
  }
  return result;
}

/** 必答题（加入待办）的条数。 */
export function todoCount(questions: ReadonlyArray<{ todo?: boolean }>): number {
  return questions.filter((item) => item.todo === true).length;
}

/** 题目类型（用于空状态提示的「这是哪一篇」）。 */
export function sourceSummary(
  sourceType: string,
  sourceTitle: string,
  sourceId: string,
): string {
  const label = sourceTypeLabel(sourceType);
  return sourceTitle ? `${label}「${sourceTitle}」` : `${label}（${sourceId.slice(0, 8)}…）`;
}
