/**
 * 论文编辑器查找的纯逻辑（W2-2，2026-12-20）。
 *
 * ## 为什么这些判断要抽出来
 *
 * ProseMirror 的文档不是一长串字符串，而是「段落 → 文本节点（可能被加粗 / 斜体 /
 * 引用标记切开）」的树。查找要把「跨节点的命中」也算上（「企业|违规」中间隔着
 * 一个加粗边界就查不到，是典型的静默漏查），还要把命中位置换算回文档位置，
 * 才能做高亮 decoration 和替换。
 *
 * 这一段是纯函数：输入「一个块里的文本节点 + 它们的起始位置」，输出「命中的
 * [from, to) 文档区间」。不依赖 ProseMirror 实例，可以直接单测。
 *
 * ## 口径
 *
 * - **忽略大小写**（与阅读器 M1-6 的 `utils/textFind.ts` 一致）；
 * - **不重叠**：`aaaa` 里找 `aa` 是 2 处，不是 3 处；
 * - **只在单个块内匹配**（段落 / 标题 / 单元格各自为界）—— 跨段落不算命中；
 * - 替换当前 / 全部 的「当前」用 1 起的全局编号（与 `第 N / 共 M 条` 一致）。
 */

/** 一个文本节点：`text` 是它的文字，`pos` 是它在 ProseMirror 文档里的起始位置。 */
export interface FindSegment {
  text: string;
  pos: number;
}

/** 一处命中：文档位置区间 `[from, to)`。 */
export interface FindMatch {
  from: number;
  to: number;
}

/** 查询词规范化：只去首尾空白；空串 = 不查。 */
export function normalizeFindQuery(query: string): string {
  return query.trim();
}

/**
 * 在一个块（段落 / 标题 / 单元格）里找全部命中。
 *
 * ## 为什么不能逐文本节点各找各的
 *
 * 加粗一个词之后，ProseMirror 会把句子切成「前段普通文本」「加粗文本」「后段普通文本」
 * 三个节点。用户搜「企业违规」而「违规」恰好被加粗时，逐节点查会漏掉 ——
 * 界面上显示「无匹配」，用户以为稿子里没这个词，这是**错的**。
 *
 * 所以先把块内文本拼起来找，再把拼接串的下标映射回各节点的文档位置：
 * 命中的起点落在哪个节点，`from` 就是那个节点的 `pos` + 节点内偏移。
 */
export function findMatchesInSegments(segments: FindSegment[], query: string): FindMatch[] {
  const q = normalizeFindQuery(query).toLowerCase();
  if (q === "" || segments.length === 0) return [];

  let concat = "";
  const starts: number[] = [];
  for (const seg of segments) {
    starts.push(concat.length);
    concat += seg.text;
  }
  const lower = concat.toLowerCase();

  /** 拼接串下标 → 文档位置：找最后一个 start ≤ index 的节点 */
  const toDocPos = (index: number): number => {
    for (let k = segments.length - 1; k >= 0; k -= 1) {
      if (index >= starts[k]) return segments[k].pos + (index - starts[k]);
    }
    return segments[0].pos;
  };

  const out: FindMatch[] = [];
  let from = 0;
  for (;;) {
    const at = lower.indexOf(q, from);
    if (at < 0) break;
    out.push({ from: toDocPos(at), to: toDocPos(at + q.length) });
    from = at + q.length;
  }
  return out;
}

/**
 * 把 `current` 夹到合法的 1..total 范围内。
 * - `total === 0` → 0（没有命中时不该有「当前」）；
 * - 越界（替换 / 换章后总数变小）→ 回到 1（从头再来，Word 也是回第一条）。
 */
export function clampFindCurrent(current: number, total: number): number {
  if (total <= 0) return 0;
  if (!Number.isFinite(current) || current < 1 || current > total) return 1;
  return Math.trunc(current);
}

/** 下一处 / 上一处（循环）：到末尾再往后回到 1，到 1 再往前回到 total。 */
export function stepFindCurrent(current: number, total: number, delta: 1 | -1): number {
  if (total <= 0) return 0;
  const safe = clampFindCurrent(current, total);
  return ((safe - 1 + delta + total) % total) + 1;
}

/** 查找栏上的计数文案（与阅读器 M1-6 同一套口径）。 */
export function findCountLabel(query: string, current: number, total: number): string {
  if (normalizeFindQuery(query) === "") return "输入要查的词";
  if (total === 0) return "无匹配";
  const shown = clampFindCurrent(current, total);
  return `第 ${shown} / 共 ${total} 条`;
}
