/**
 * 综述正文 ↔ 编辑器 HTML + 引用面板的纯函数（W2-3，2026-12-20）。
 *
 * ## 为什么综述不能像论文那样直接存 HTML
 *
 * 综述的 `content` 在库里是**纯文本**（`\n\n` 分段、角标写作 `[K1]`）——
 * 后端拿它做三件事：正则抽引用键（`CITATION_RE`）、按 `\n\n` 分段导出 Word、
 * 按首次出现顺序给 `[K1]` 重新编号。若前端改存 Tiptap 的 HTML，
 * 这三件事会一起坏（导出里出现 `<p>` 标签、引用键抽不到）。
 *
 * 所以编辑器只是「穿在纯文本外面的那层皮」：
 *   进来：`reviewContentToHtml`（纯文本 → `<p>` 段落 HTML）
 *   出去：`reviewHtmlToContent`（HTML → 纯文本，与 Word 导出口径一致）
 * 库里存的仍是纯文本，后端一行不用改。
 *
 * ## 引用编号的两种写法
 *
 * - **原始键** `[K6]`：正文里写的（也是存进库里的），插入时插这个；
 * - **显示号** `[1]`：后端按首次出现顺序算的 `citation.number`，只用于给人看。
 * 插入时必须插原始键 —— 插 `[1]` 后端正则认不出来，引用校验会当它不存在。
 */

import { textToParagraphHtml } from "./paperRender";
import { htmlToPlain, isRichHtml } from "./richText";

/** 综述一节正文（库里的纯文本 / 已存 HTML）→ 编辑器 HTML。 */
export function reviewContentToHtml(content: string): string {
  const raw = String(content ?? "");
  if (raw.trim() === "") return "";
  if (isRichHtml(raw)) return raw;
  return textToParagraphHtml(raw);
}

/**
 * 编辑器 HTML → 回存用的纯文本。
 *
 * `htmlToPlain` 把每个块级标签（`<p>` / `<li>` / `<h2>` …）结束都收成 `\n\n`，
 * 并把 3 个以上换行收成 2 个 —— 与后端 `to_docx` 的 `body.split("\n\n")` 同口径。
 */
export function reviewHtmlToContent(html: string): string {
  return htmlToPlain(html);
}

/** 引用键 → 正文里的写法：`K6` / `k6` → `[K6]`。 */
export function citationMarkText(key: string): string {
  const text = String(key ?? "").trim();
  const match = /^[Kk](\d+)$/.exec(text);
  return match ? `[K${match[1]}]` : `[${text}]`;
}

/** 引用面板条目要的最小字段（`ReviewCitation` 满足它）。 */
export interface CitationPanelLike {
  key: string;
  number?: number | null;
  document_title?: string | null;
  authors?: readonly string[] | null;
  year?: number | null;
  venue?: string | null;
}

/** 面板上的编号：有显示号显 `[1]`，未登记（模型编的键）显原始键 `[K9]`。 */
export function citationPanelNo(citation: { key: string; number?: number | null }): string {
  const n = citation.number;
  return typeof n === "number" && Number.isFinite(n) ? `[${n}]` : `[${citation.key}]`;
}

/**
 * 筛选引用：按「空格分开的每个词都要命中」匹配
 * 编号 / 原始键 / 标题 / 作者 / 年份 / 期刊。空查询 = 全量（原顺序）。
 */
export function filterCitations<T extends CitationPanelLike>(
  citations: readonly T[],
  rawQuery: string,
): T[] {
  const query = String(rawQuery ?? "").trim().toLowerCase();
  if (query === "") return [...citations];
  const tokens = query.split(/\s+/).filter((token) => token !== "");
  return citations.filter((citation) => {
    const number = citation.number;
    const haystack = [
      citation.key,
      typeof number === "number" && Number.isFinite(number) ? `[${number}] ${number}` : "",
      citation.document_title ?? "",
      (citation.authors ?? []).join(" "),
      citation.year === null || citation.year === undefined ? "" : String(citation.year),
      citation.venue ?? "",
    ]
      .join(" ")
      .toLowerCase();
    return tokens.every((token) => haystack.includes(token));
  });
}

/** 「插入引用 ▾」下拉里的标签：`[1] 标题前 N 字…`（太长就截断）。 */
export function citationOptionText(citation: CitationPanelLike, max = 36): string {
  const title = String(citation.document_title ?? "")
    .replace(/\s+/g, " ")
    .trim();
  const short = title.length > max ? `${title.slice(0, max)}…` : title;
  return `${citationPanelNo(citation)} ${short}`.trim();
}
