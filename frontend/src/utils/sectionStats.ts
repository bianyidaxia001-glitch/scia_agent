/**
 * 大纲视图的统计口径（B3）。
 *
 * ## 为什么单独一个文件
 *
 * 这三件事都要在「大纲表格」和「左侧章节列表」两处显示同样的数字。
 * 各写一遍的话，两侧迟早会不一致 —— 而不一致的表现是「同一章
 * 在两个地方显示不同字数」，用户不知道该信哪个，最后两个都不信。
 *
 * 抽出来的另一个原因：这三个都是纯函数，能直接单测。
 * 「引用数只数标记不数文本」这种口径，写成注释没人守得住，写成断言才行。
 */

import { htmlToPlain } from "./richText";

/**
 * 正文字数（纯文本，不含 HTML 标签）。
 *
 * **不能用 `content.length`**。富文本里 `<p></p>` 是 7 个字符、零个字，
 * 空章节会显示成「7 字」。后端 `plain_chars()` 的口径就是这个，
 * 两处不一致时「全文 N 字」会对不上。
 */
export function plainCharCount(html: string | null | undefined): number {
  return htmlToPlain(String(html ?? "")).length;
}

/**
 * 引用标记数（A1 的 inline atom mark）。
 *
 * ## 只数 `data-cite-id`，不数 `[n]` 文本
 *
 * 正文里出现 `[1]` 有两种可能：一是真正的引用标记，二是作者在写
 * 「文献 [1] 指出」这类**纯文本**（A1 之前创建的稿全是这种）。
 * 两者用正则数出来是一样的，但含义完全不同：
 *
 * - 标记能点开、能换样式、能被重编号 → 算「引用」
 * - 纯文本只是两个字符 → 算进去会让「引用数 6」里混着 3 个假引用
 *
 * 所以 `[n]` 一律不计。旧稿的引用数会显示为 0，`hasLegacyCitationText()`
 * 负责把这件事在界面上说明白，而不是让它看起来像 bug。
 */
export function countCitationMarks(html: string | null | undefined): number {
  const raw = String(html ?? "");
  if (raw === "") return 0;
  /* 未解析的引用是 `data-cite-id=""`（空串），它**仍然是**一个引用标记 ——
     作者确实在这里引了一篇（只是还没绑定）。所以按属性名计数，
     不看值是否非空。 */
  return (raw.match(/data-cite-id=/g) ?? []).length;
}

/**
 * 是否含「纯文本形式的引用」（`[1]` 这种），且没有任何真正的标记。
 *
 * 只用来决定要不要在大纲下方显示一句说明。**不参与计数**。
 *
 * 判据里带 `marks === 0` 是必要的：一篇稿同时有标记和正文里的
 * 「文献 [1]」时，说明「你的引用是纯文本」是错的。
 */
export function hasLegacyCitationText(
  html: string | null | undefined,
  marks: number,
): boolean {
  if (marks > 0) return false;
  return /\[\d+\]/.test(String(html ?? ""));
}

export type SectionStatus = "empty" | "draft" | "complete";

/**
 * 章节状态：空 / 草稿 / 完成。
 *
 * 空与草稿由字数推导（0 字 = 空），**完成只能由人标**。
 * 内容写满却还在改、和写完了不再动，在数据上完全一样 ——
 * 想靠字数阈值猜「完成」，猜错时表现为「明明还在改却标完成」，
 * 比没有这一列更误导。
 */
export function sectionStatusOf(chars: number, isComplete: boolean): SectionStatus {
  if (isComplete) return "complete";
  return chars > 0 ? "draft" : "empty";
}

export const SECTION_STATUS_LABELS: Record<SectionStatus, string> = {
  empty: "空",
  draft: "草稿",
  complete: "完成",
};

/**
 * 大纲一行需要的全部统计。
 *
 * 一次算完而不是四次遍历：章节数在十量级、每章几千字符，
 * 拆成四个 computed 会让同一段 HTML 被 `htmlToPlain` 解析四遍 ——
 * 而 `htmlToPlain` 走 DOMParser，是这里唯一的性能开销。
 */
export interface SectionStat {
  chars: number;
  cites: number;
  status: SectionStatus;
  legacyCitations: boolean;
}

export function buildSectionStat(
  content: string | null | undefined,
  isComplete: boolean,
): SectionStat {
  const chars = plainCharCount(content);
  const cites = countCitationMarks(content);
  return {
    chars,
    cites,
    status: sectionStatusOf(chars, isComplete),
    legacyCitations: hasLegacyCitationText(content, cites),
  };
}

/**
 * 兜底值：章节刚创建、`sectionStats` 还没算到它时用。
 *
 * 冻结而不是每次新建 —— 它会被模板多次读取，新建对象会让
 * Vue 每次渲染都认为值变了。**不要修改它**。
 */
export const EMPTY_SECTION_STAT: Readonly<SectionStat> = Object.freeze({
  chars: 0,
  cites: 0,
  status: "empty" as const,
  legacyCitations: false,
});
