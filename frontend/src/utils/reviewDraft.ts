/**
 * 综述整篇编辑的草稿操作（B4-7）。
 *
 * ## 为什么这些要抽出来
 *
 * 三件事都有「看起来对、其实错了」的写法，而且错了不会报错：
 *
 * 1. **年份解析**：`Number("")` 是 `0`、`Number("  ")` 也是 `0` ——
 *    用 `Number(raw)` 会把「留空」写成 0 年，时间线排序直接乱掉。
 * 2. **移动一节**：`splice(from,1)` 之后再 `splice(to,0,...)`，`to` 是**删除前**
 *    的下标，所以从下往上移时要 +1 —— 不注意就会「点上去没动」或「跨两格」。
 * 3. **判有没有改动**：整篇保存要按这个决定按钮能不能点、取消要不要拦。
 *    用对象引用或 JSON 字符串都行，但**必须只比会提交的字段** ——
 *    把 `uid`、`trace` 这类本地字段算进去，编辑态一进就显示「有改动」。
 */

/** 年份解析：空串 → `null`，纯数字 → 数字，其余先剔非数字再取。 */
export function parseTimelineYear(raw: string | number | null): number | null {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim();
  if (text === "") return null;
  const digits = text.replace(/[^\d]/g, "");
  if (digits === "") return null;
  const value = Number(digits);
  // 0 与负数都不像真实年份；`Number("0000")` 是 0，也要挡掉
  return Number.isFinite(value) && value > 0 ? value : null;
}

/** 把数组里 `from` 位置的元素挪到 `to`（返回新数组，不改原数组）。 */
export function moveItem<T>(items: readonly T[], from: number, to: number): T[] {
  if (from === to) return [...items];
  if (from < 0 || from >= items.length) return [...items];
  if (to < 0 || to >= items.length) return [...items];
  const next = [...items];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  return next;
}

export interface DraftSignatureInput {
  title: string;
  sections: readonly { heading: string; content: string }[];
  gaps: readonly string[];
  timeline: readonly { year: number | null; event: string }[];
}

/**
 * 草稿签名：**只比会提交到服务端的字段**。
 *
 * 首尾空白与空条目要先归一 —— 否则「在标题后面多打一个空格再删掉」
 * 会被算成改动，用户点取消时被多问一次。
 */
export function draftSignature(draft: DraftSignatureInput): string {
  return JSON.stringify({
    title: draft.title.trim(),
    sections: draft.sections.map((item) => [item.heading.trim(), item.content.trim()]),
    gaps: draft.gaps.map((item) => item.trim()).filter((item) => item !== ""),
    timeline: draft.timeline
      .filter((item) => item.event.trim() !== "")
      .map((item) => [item.year, item.event.trim()]),
  });
}
