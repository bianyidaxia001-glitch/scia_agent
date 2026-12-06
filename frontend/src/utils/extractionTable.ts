/**
 * 抽取表（B4-1）的纯逻辑：三态口径、概览文案、维度校验。
 *
 * 这些函数放在这里而不是组件里，是因为它们**决定用户看到什么字**：
 * 「原文未写」「无来源」「有来源」这三种说法在表格、导出、提示里必须是同一份，
 * 各写各的迟早出现「同一格在表格里叫未写、在导出里叫空」。
 */
import type { ExtractionCell, ExtractionRow, ExtractionTable } from "@/types/api";

/** 默认维度：与后端 `review_extract.DEFAULT_DIMENSIONS` 一致。 */
export const DEFAULT_DIMENSIONS = ["方法", "样本", "结论", "局限"];

/** 上限：与后端 `review_extract.MAX_DIMENSIONS` 一致（schema 会挡，这里是提前拦）。 */
export const MAX_DIMENSIONS = 6;

/** 单个维度名长度上限，与后端 schema 一致。 */
export const MAX_DIMENSION_CHARS = 12;

/**
 * 单元格状态的中文口径 —— **只在这一处定义**。
 *
 * 五种状态不是分类癖：每一句都对应一个不同的下一步动作。
 * - 有来源：可以直接用；
 * - 无来源：内容看着对，但得回原文核对；
 * - 原文未写：原文没有，要补就得自己查文献；
 * - 人工填写：同事补的，出问题找改的人；
 * - 人工清空：人判断这里不该有内容，别再问「为什么是空的」。
 */
export function cellStatusLabel(status: ExtractionCell["status"]): string {
  if (status === "ok") return "有来源";
  if (status === "not_reported") return "原文未写";
  if (status === "edited") return "人工填写";
  if (status === "cleared") return "人工清空";
  return "无来源";
}

/** 「改动过」的两种状态：界面要加标记，导出要加说明。 */
export function isManuallyEdited(status: ExtractionCell["status"]): boolean {
  return status === "edited" || status === "cleared";
}

/**
 * 保存后应该是什么状态。
 *
 * **只用于界面上的即时反馈**（保存中/已改）；真值以后端返回为准。
 * 两处都算一遍是因为「点了保存到响应回来」这段空窗期必须有个显示，
 * 空窗里显示旧状态会让人以为没保存。
 */
export function predictStatus(text: string): Extract<ExtractionCell["status"], "edited" | "cleared"> {
  return text.trim() === "" ? "cleared" : "edited";
}

/** 修改记录里「旧 → 新」的一句话，例：`原文未写 → 人工填写`。 */
export function describeStatusChange(
  oldStatus: ExtractionCell["status"],
  newStatus: ExtractionCell["status"],
): string {
  return `${cellStatusLabel(oldStatus)} → ${cellStatusLabel(newStatus)}`;
}

/**
 * 取一格的单元格，缺了就当成「原文未写」。
 *
 * 为什么不直接 `row.cells[dimension]`：`dimensions` 与 `cells` 的键理论上一致，
 * 但历史数据（以及以后有人改了配置）会出现对不上的情况 —— 那就用 `undefined`
 * 去渲染，模板里立刻报错白屏。这里给一个明确的兜底值。
 */
export function cellOf(row: ExtractionRow, dimension: string): ExtractionCell {
  return (
    row.cells[dimension] ?? {
      text: "",
      keys: [],
      invalid_keys: [],
      status: "not_reported",
    }
  );
}

/** 这张表有没有可显示的内容（unavailable 或 0 行都要走空态）。 */
export function isTableUsable(table: ExtractionTable | null | undefined): boolean {
  return Boolean(table && table.status === "ok" && table.rows.length > 0);
}

/**
 * 概览一行：`12 篇文献 · 48 格 · 39 格有来源 · 5 格无来源 · 4 格原文未写`。
 *
 * 只列**非零**的计数：全是 0 的「0 格无来源」是噪音，而 0 与「没有这一项」
 * 在用户眼里是一回事。
 */
export function summarizeTable(table: ExtractionTable | null | undefined): string {
  if (!isTableUsable(table)) return "";
  const summary = (table as ExtractionTable).summary;
  const parts = [`${summary.documents} 篇文献`, `${summary.cells} 格`];
  if (summary.ok > 0) parts.push(`${summary.ok} 格有来源`);
  if (summary.unsourced > 0) parts.push(`${summary.unsourced} 格无来源`);
  if (summary.not_reported > 0) parts.push(`${summary.not_reported} 格原文未写`);
  // 人工改过的单独列：混进上面任何一项都会让「原文写的」和「人补的」分不清
  if ((summary.edited ?? 0) > 0) parts.push(`${summary.edited} 格人工填写`);
  if ((summary.cleared ?? 0) > 0) parts.push(`${summary.cleared} 格人工清空`);
  return parts.join(" · ");
}

export interface DimensionCheck {
  ok: boolean;
  /** 不通过的原因（直接展示给用户，别写成英文或错误码） */
  reason: string;
}

/**
 * 提交前校验维度。
 *
 * **不静默截断**：用户配了 8 列却只出 6 列、配了 20 个字的名字却被砍成 12 个，
 * 而界面上没有任何提示 —— 那是「我配的和系统用的不是一回事」。
 * 后端 schema 同样会 422，两边口径一致。
 */
export function checkDimensions(raw: string[]): DimensionCheck {
  const cleaned = raw.map((item) => item.trim()).filter((item) => item !== "");
  if (cleaned.length === 0) {
    return { ok: false, reason: "至少保留一个维度" };
  }
  if (cleaned.length > MAX_DIMENSIONS) {
    return { ok: false, reason: `最多 ${MAX_DIMENSIONS} 个维度（横向再宽就比不动了）` };
  }
  const seen = new Set<string>();
  for (const item of cleaned) {
    if (item.length > MAX_DIMENSION_CHARS) {
      return { ok: false, reason: `「${item}」太长，维度名最多 ${MAX_DIMENSION_CHARS} 个字符` };
    }
    if (seen.has(item)) {
      return { ok: false, reason: `「${item}」重复了` };
    }
    seen.add(item);
  }
  return { ok: true, reason: "" };
}
