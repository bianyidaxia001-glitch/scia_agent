/**
 * 选中段落改写（C03）的前端纯逻辑。
 *
 * 抽出来单测的原因：`PaperView.vue` 里的替换动作有一处特别容易写错 ——
 * **采纳时要用「发起请求那一刻」的选区，不能用当前选区**。用户点完「改写选中」
 * 弹窗打开后，焦点已经不在 textarea 上了，`savedSelection` 可能被 blur 重置；
 * 而且用户完全可能在等结果的几秒里点了别处。若用「当前选区」去替换，
 * 就会把改写结果塞进错误的位置，甚至覆盖掉完全无关的段落。
 *
 * 这里把「按锚点替换」做成纯函数，用测试钉住越界与顺序问题。
 */

/** 替换锚点：发请求时锁定的原文与它在大文本里的位置。 */
export interface RewriteAnchor {
  text: string;
  start: number;
  end: number;
}

export interface ReplaceOutcome {
  /** 替换后的全文。 */
  content: string;
  /** 替换后光标该落的字符位置（= start + 新文本长度）。 */
  caret: number;
  /** 锚点与当前内容对不上时置 true，调用点应拒绝替换并提示重试。 */
  stale: boolean;
}

/**
 * 把 `anchor` 位置处的文本换成 `replacement`。
 *
 * **会先校验锚点仍然有效**：`content.slice(start, end) === anchor.text`。
 * 不等就说明用户在这期间改了那段文字（或者切了章节），此时按旧坐标替换
 * 只会破坏正文。这种情况下返回 `stale: true` 且原样返回 content，
 * 让调用点提示「正文已变化，请重新选中」—— 宁可让人多点一次，
 * 也不要把改写结果写到错的地方。
 */
export function replaceAnchor(
  content: string,
  anchor: RewriteAnchor,
  replacement: string,
): ReplaceOutcome {
  const { start, end, text } = anchor;

  // 越界检查要在 slice 之前做：slice 对越界索引会静默截断，
  // 不检查的话「锚点在 500 但正文只剩 100 字」会变成一次无声的尾部追加。
  if (start < 0 || end > content.length || start > end) {
    return { content, caret: start, stale: true };
  }
  if (content.slice(start, end) !== text) {
    return { content, caret: start, stale: true };
  }

  const next = content.slice(0, start) + replacement + content.slice(end);
  return { content: next, caret: start + replacement.length, stale: false };
}

/**
 * 从正文里截出选区文本，用于发请求。
 *
 * 独立成函数是因为「选区是否可用」有两条判据（`valid` 与 `end > start`），
 * 两处都写容易漏。空选区返回空串，调用点据此拦掉请求。
 */
export function readSelection(
  content: string,
  selection: { start: number; end: number; valid: boolean },
): string {
  if (!selection.valid || selection.end <= selection.start) {
    return "";
  }
  return content.slice(selection.start, selection.end);
}

/** 单次改写上限，与后端 `PaperRewriteRequest.text` 的 max_length 对齐。 */
export const MAX_REWRITE_CHARS = 4000;

/** 句子边界。用来判断选区是不是从半句中间切开的。 */
const BOUNDARY = /[。！？；：，、\n]/;

/**
 * 选区边界是否「切在词中间」。
 *
 * 实测踩到的场景：用户选中 12 个字，正好切在「孔隙挺」中间，改写后变成
 * 「孔隙较多。多的，说明…」——替换本身没错（就是原样替换那 12 字），但读起来
 * 明显是断的，用户会以为是 bug。
 *
 * 这里只在**两侧都有相邻字符、且都不是标点**时返回 true，让界面提醒一句
 * 「选区似乎切在句中，建议对齐到句末」。不阻断操作 —— 用户可能就是想在词中间
 * 改一个术语，拦掉反而碍事。
 */
export function isMidWordSelection(
  content: string,
  selection: { start: number; end: number },
): boolean {
  const { start, end } = selection;
  if (start <= 0 || end >= content.length) {
    // 贴着头尾不算「切在中间」
    return false;
  }
  const before = content[start - 1];
  const after = content[end];
  return !BOUNDARY.test(before) && !BOUNDARY.test(after);
}

/**
 * 改动量描述。给弹窗上的「+12 / -30」用。
 *
 * 后端也返回 `char_delta`，但前端自己算一遍能在结果回来前就显示，
 * 且两边算法一致（都按字符数）时可以对账。
 */
export function describeDelta(before: number, after: number): { text: string; direction: "up" | "down" | "same" } {
  const delta = after - before;
  if (delta === 0) {
    return { text: "0", direction: "same" };
  }
  return {
    text: delta > 0 ? `+${delta}` : String(delta),
    direction: delta > 0 ? "up" : "down",
  };
}
