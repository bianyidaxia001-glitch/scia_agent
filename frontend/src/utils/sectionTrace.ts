/**
 * 综述章节的「依据」展示（B4-4）。
 *
 * 这一节的正文到底依据哪几行表格 —— 是分节撰写换来的核心能力，
 * 也是用户唯一能验证「这段不是编的」的入口。所以口径必须集中：
 * 三处（章节下的小字、悬停提示、空依据的说明）各写一句话，
 * 迟早出现「一处说 2 篇、一处说 3 篇」。
 */
import type { ReviewSection, SectionSource } from "@/types/api";

/** 一条依据的展示文字：`第 3 行 · 论文明细…`。 */
export function sourceLabel(source: SectionSource): string {
  const title = source.title.trim() === "" ? "未命名文献" : source.title;
  return `第 ${source.row_number} 行 · ${title}`;
}

/** 依据的来源说明（悬停用）。`both` 不代表更准，只代表两种证据都有。 */
export function sourceViaLabel(via: SectionSource["via"]): string {
  if (via === "declared") return "模型声明用过";
  if (via === "cited") return "正文引用了该篇";
  return "声明与引用均有";
}

/**
 * 一句话概括这一节的依据：`依据 2 行：第 1 行、第 3 行`。
 *
 * 没有依据时返回空串 —— 空依据的说明由 `missingTraceHint` 负责，
 * 两者混在一句里会让「没有依据」和「依据为空数组」看起来一样。
 */
export function traceSummary(section: ReviewSection): string {
  const sources = section.used_documents ?? [];
  if (sources.length === 0) return "";
  const rows = sources
    .map((item) => item.row_number)
    .filter((value) => Number.isInteger(value) && value > 0)
    .sort((a, b) => a - b);
  if (rows.length === 0) return `依据 ${sources.length} 篇`;
  return `依据 ${sources.length} 篇（第 ${rows.join("、")} 行）`;
}

/**
 * 没有依据时该说什么。
 *
 * ## 三态必须分开（判定依据是 `traceAvailable`，不是章节字段）
 *
 * - **老综述**（一次生成，从未记录过依据）：不提示。对旧数据喊「没有依据」
 *   是最烦人的假阳性 —— 它当时根本没有这个能力；
 * - **有追溯能力但抽取表不可用**：说「抽取表未生成」，用户知道该重新生成；
 * - **有表但这一节没用上**：提醒核对，这多半意味着模型在自由发挥。
 *
 * 注意：`used_documents` 在接口上**一律是数组**（缺失时后端补 `[]`），
 * 所以不能靠 `undefined` 判断老数据 —— 那是接不到的信号。
 */
export function missingTraceHint(
  section: ReviewSection,
  traceAvailable: boolean,
  tableAvailable: boolean,
): string {
  if (!traceAvailable) return "";
  if ((section.used_documents ?? []).length > 0) return "";
  if (!tableAvailable) return "抽取表未生成，本节没有表格依据";
  return "本节未记录表格依据（模型未回 used_rows，正文里也没有可归属的引用）";
}

/**
 * 本节给过但没用到的行号 —— 「给了 8 行只用了 2 行」是个质量信号：
 * 说明这一节的内容很薄，或者模型在自由发挥。
 */
export function unusedRows(section: ReviewSection): number[] {
  const used = new Set((section.used_documents ?? []).map((item) => item.row_number));
  return (section.row_pool ?? []).filter((row) => !used.has(row));
}

/**
 * 依据行 → 表格高亮用的行号集合。
 *
 * 只要行号，不要文献 id：同一篇文献在表里只有一行，而行号是表格的坐标。
 */
export function highlightRows(section: ReviewSection): number[] {
  return (section.used_documents ?? [])
    .map((item) => item.row_number)
    .filter((value) => Number.isInteger(value) && value > 0);
}
