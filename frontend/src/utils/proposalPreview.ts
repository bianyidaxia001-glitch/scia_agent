/**
 * 开题报告「整篇预览」的组装逻辑（I3-4，2026-12-20）。
 *
 * ## 为什么单独抽成纯函数
 *
 * 预览要回答三件「错了不报错、只是看起来像一篇完整的报告」的事：
 *
 * 1. **章要齐**：后端 `sections` 是 6 个正文章（研究背景 → 进度安排），
 *    第 7 章「参考文献」不在 `sections` 里（它是 `references` 数组）。
 *    预览必须把参考文献拼成第 7 章、排在文末 —— 少拼或拼错位，
 *    打印出来就是一份「没有参考文献」的开题报告。
 * 2. **空章要显形**：缺的章不能消失（也不能看起来像正文），要写「待补充：<hint>」，
 *    占位文本（后端可能塞了一句说明）与正文分开渲染 —— 和页面上的口径一致。
 * 3. **统计只算真内容**：字数不含参考文献、不含占位；「N / 7 章有内容」把参考文献
 *    也算一章（有文献才算有）。
 *
 * 页面（章节卡片）与预览用同一份口径；docx 导出在后端自己拼，不看这里。
 */

import type { ProposalDetail } from "@/api/proposal";

/** 与页面/后端同口径的最小字段集合（方便测试构造）。 */
export interface ProposalPreviewInput {
  title: string;
  topic_plan_title?: string;
  idea_title?: string | null;
  review_title?: string | null;
  sections: ReadonlyArray<{
    key: string;
    heading: string;
    status: string;
    content?: string;
    hint?: string;
  }>;
  references: ReadonlyArray<{ document_id: string; text: string }>;
}

export interface PreviewChapter {
  key: string;
  heading: string;
  /** 章序号（1 起）：正文章按后端顺序 1..6，参考文献是最后一章。 */
  order: number;
  kind: "text" | "references";
  /** 是否缺（status=missing，或参考文献为空）。 */
  missing: boolean;
  /** 正文段落（按空行拆、去首尾空白）；缺章 / 参考文献为空数组。 */
  paragraphs: string[];
  /** 参考文献条目（已带 `[n]` 前缀，原样渲染）；正文章为空数组。 */
  items: string[];
  /** 缺章时「去哪补」；不缺为空串。 */
  hint: string;
  /** 缺章时后端给的占位文本（可能为空）。 */
  placeholder: string;
  /** 这一章正文的字数（去首尾空白后；参考文献记 0）。 */
  chars: number;
}

export interface ProposalPreviewModel {
  chapters: PreviewChapter[];
  /** 共几章（正文章 + 参考文献）。 */
  totalSections: number;
  /** 有内容的章数（参考文献有文献才算有）。 */
  filledCount: number;
  /** 缺的章数（含空的参考文献章）。 */
  missingCount: number;
  /** 正文字数：只算有内容的文本章（不含参考文献、不含占位）。 */
  totalChars: number;
  /** 参考文献条数。 */
  referenceCount: number;
}

/** 参考文献章为空时的提示（与页面 `ProposalView` 现有文案一致）。 */
export const REFS_EMPTY_HINT =
  "暂无参考文献：这份选题方案还没有关联文献（可在「构思 → 选题」生成方案时勾选文献，或换一份带文献的综述）。";

/**
 * 把一段正文拆成段落：按空行（`\n\n` 或更多空行）拆，去掉每段首尾空白与空段。
 *
 * 为什么不用 `split("\n\n")` 直接遍历：正文里偶发三个换行会拆出一个空串段，
 * 渲染成 `<p></p>` 会多出空行（打印时最明显）。
 */
export function chapterParagraphs(content: string | null | undefined): string[] {
  const raw = content ?? "";
  return raw
    .split(/\n\s*\n/)
    .map((block) => block.trim())
    .filter((block) => block !== "");
}

/** 字数：去掉所有空白后的字符数（与「正文字数」的直觉一致 —— 换行不算字）。 */
function charCount(paragraphs: readonly string[]): number {
  return paragraphs.reduce((sum, p) => sum + p.replace(/\s/g, "").length, 0);
}

/**
 * 拼出整篇预览的模型：正文章按后端顺序 → 参考文献拼成最后一章。
 */
export function buildProposalPreview(detail: ProposalPreviewInput): ProposalPreviewModel {
  const chapters: PreviewChapter[] = [];

  for (const section of detail.sections ?? []) {
    const missing = section.status === "missing";
    const paragraphs = missing ? [] : chapterParagraphs(section.content);
    // 说了 ok 但内容是空的：也算缺（不能渲染成一个只有标题、下面什么都没有的章）
    const effectivelyMissing = missing || paragraphs.length === 0;
    chapters.push({
      key: section.key,
      heading: section.heading,
      order: chapters.length + 1,
      kind: "text",
      missing: effectivelyMissing,
      paragraphs,
      items: [],
      hint: (section.hint ?? "").trim(),
      placeholder: effectivelyMissing ? (section.content ?? "").trim() : "",
      chars: charCount(paragraphs),
    });
  }

  const refs = (detail.references ?? []).map((item) => item.text);
  chapters.push({
    key: "references",
    heading: "参考文献",
    order: chapters.length + 1,
    kind: "references",
    missing: refs.length === 0,
    paragraphs: [],
    items: refs,
    hint: refs.length === 0 ? REFS_EMPTY_HINT : "",
    placeholder: "",
    chars: 0,
  });

  const textChapters = chapters.filter((c) => c.kind === "text");
  const textFilled = textChapters.filter((c) => !c.missing);

  return {
    chapters,
    totalSections: chapters.length,
    filledCount: chapters.filter((c) => !c.missing).length,
    missingCount: chapters.filter((c) => c.missing).length,
    totalChars: textFilled.reduce((sum, c) => sum + c.chars, 0),
    referenceCount: refs.length,
  };
}

/**
 * 预览工具栏的一行读数：「4 / 7 章有内容 · 正文 1,234 字 · 参考文献 15 条」
 * + 有缺章时追加「· 缺 3 章」。数字加千分位（15000 字比 15000 好读）。
 */
export function previewStatsLine(model: ProposalPreviewModel): string {
  const parts: string[] = [];
  parts.push(`${model.filledCount} / ${model.totalSections} 章有内容`);
  parts.push(`正文 ${model.totalChars.toLocaleString("en-US")} 字`);
  if (model.referenceCount > 0) {
    parts.push(`参考文献 ${model.referenceCount} 条`);
  }
  if (model.missingCount > 0) {
    parts.push(`缺 ${model.missingCount} 章`);
  }
  return parts.join(" · ");
}

/** 开题报告的来源行（选题方案 ｜ 研究方案 ｜ 综述）—— 预览标题下方一行小字。 */
export function previewSourcesLine(detail: ProposalPreviewInput): string {
  const parts: string[] = [];
  if (detail.topic_plan_title) parts.push(`选题方案：${detail.topic_plan_title}`);
  if (detail.idea_title) parts.push(`研究方案：${detail.idea_title}`);
  if (detail.review_title) parts.push(`综述：${detail.review_title}`);
  return parts.join(" ｜ ");
}

/** 把 `ProposalDetail` 当输入（结构兼容，仅为了在组件里少转一层）。 */
export type ProposalPreviewDetail = ProposalDetail;
