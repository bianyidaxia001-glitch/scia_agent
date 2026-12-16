/**
 * 开题报告的展示工具（P3，2026-12-16）。
 *
 * 纯函数：缺章统计、覆盖度文案、章状态判断 —— 给单测钉住。
 * 章节 key 与后端 `services/proposal.py` 的 `SECTION_KEYS` 同序。
 */

export interface ProposalSectionLike {
  key: string;
  heading: string;
  status: string;
  content?: string;
  hint?: string;
}

/** 该章是否缺（等待补充）。 */
export function isMissing(section: ProposalSectionLike): boolean {
  return section.status === "missing";
}

/** 缺的章标题（按 order）。 */
export function missingHeadings(sections: ReadonlyArray<ProposalSectionLike>): string[] {
  return sections.filter(isMissing).map((item) => item.heading);
}

/**
 * 覆盖度文案：
 * - 全有 → 「6 章齐全」
 * - 缺 → 「缺 3 章：文献综述、研究问题、研究方法」
 */
export function coverageLabel(sections: ReadonlyArray<ProposalSectionLike>): string {
  if (sections.length === 0) return "";
  const missing = missingHeadings(sections);
  if (missing.length === 0) return `${sections.length} 章齐全`;
  return `缺 ${missing.length} 章：${missing.join("、")}`;
}

/** 来源行：「选题方案：X · 研究方案：Y · 综述：Z」（缺的跳过）。 */
export function sourcesLine(detail: {
  topic_plan_title: string;
  idea_title?: string | null;
  review_title?: string | null;
}): string {
  const parts: string[] = [`选题方案：${detail.topic_plan_title}`];
  if (detail.idea_title) parts.push(`研究方案：${detail.idea_title}`);
  if (detail.review_title) parts.push(`综述：${detail.review_title}`);
  return parts.join(" ｜ ");
}
