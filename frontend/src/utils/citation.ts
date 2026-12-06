/**
 * 引用插入的纯函数部分（C04 前端）。
 *
 * 抽出来的理由：`PaperView.vue` 里那段「读 textarea 光标 → 插 token → 还原光标」
 * 依赖 DOM，在 jsdom 里测不可靠（`autosize` 依赖 `offsetHeight`，恒为 0）。
 * 把**文本变换**与**光标算术**拆成纯函数，就能钉住全部边界条件。
 */

import type { CitationRenumberResult } from "@/types/research";

/**
 * 在 `text` 的 `[start, end)` 处插入 `token`，返回新文本与插入后的光标位置。
 *
 * 用「替换选区」而不是「在选区前插入」：用户选中一段文字后点「插入引用」，
 * 直觉是用引用标记替换这段，而不是在起点再插一个。
 *
 * 越界兜底：`start`/`end` 可能因「编辑器内容被程序化替换过」而超出新文本长度
 * （比如切到另一章后 `savedSelection` 还是旧值），钳到合法范围而不是抛错。
 */
export function insertAtSelection(
  text: string,
  start: number,
  end: number,
  token: string,
): { text: string; caret: number } {
  const s = Math.max(0, Math.min(start, text.length));
  // end 不能小于 start：用户在奇怪顺序下拖选会得到 end < start
  const e = Math.max(s, Math.min(end, text.length));
  return {
    text: text.slice(0, s) + token + text.slice(e),
    caret: s + token.length,
  };
}

/**
 * 把重编号结果整理成一条给用户看的话。
 *
 * 用 `warning` 级别展示而不是 `success`：重编号多半伴随「有文献还没引用」
 * 或「正文有失效标记」这类需要人工确认的事，报成功会让人以为万事大吉。
 */
export function summarizeRenumber(result: CitationRenumberResult): string {
  const parts = [`已按正文出现顺序重排 ${result.citations} 条引用`];
  if (result.changed_sections.length > 0) {
    parts.push(`改写了 ${result.changed_sections.length} 个章节`);
  }
  if (result.orphans.length > 0) {
    parts.push(`${result.orphans.length} 篇文献尚未在正文中引用，已留在引用池末尾`);
  }
  parts.push(...result.warnings);
  return parts.join("；");
}

/**
 * 把后端导出的「一条 GB/T 7714」修成可直接粘贴的样子（B3-3）。
 *
 * ## 为什么要去掉 `[1]`
 *
 * `format_references` 是按编号列表输出的：`[1] 张三. 题名[J]. …`。
 * 那条编号只在「整篇参考文献表」里有意义 —— 单独复制一条粘到 Word 里，
 * 用户要的是「张三. 题名[J]. …」，而不是突然多出来的 `[1]`（他会以为是正文里的引用标记）。
 *
 * ## 为什么只处理开头
 *
 * 只在**行首**剥 `[n]`。正文里的 `[1]` 是引用标记，不能碰 ——
 * 用全局正则会把「题名里带 [1]」的怪标题也改掉。
 */
export function singleReferenceText(raw: string): string {
  // BOM 会让粘贴出来的第一个字符看不见却存在，Word 里表现为「前面有个空格删不掉」
  const text = raw.replace(/^\uFEFF/, "");
  return text.replace(/^\s*\[\d+\]\s*/, "").trim();
}
