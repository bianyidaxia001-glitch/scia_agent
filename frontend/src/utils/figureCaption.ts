/**
 * 图注编号（B4-16a）。
 *
 * ## 编号规则与 B4-12 的引用编号是同一条
 *
 * 两者都是「**按正文首次出现顺序，从 1 连续递增**」：
 *
 * - 引用：`[n]` 按章序 + 章内偏移首现；
 * - 图注：`图 n` 按章序 + 章内偏移首现。
 *
 * 但**运行期的计数器不可能共用**，原因有两条（这是有意不共用，不是漏做）：
 *
 * 1. **宿主不同**：引用编号由后端 `services/paper.py::renumber_citations` 算，
 *    因为它要连着引用池一起重排（池顺序 = 参考文献表顺序，池里的 `orphans` /
 *    `dangling` 是服务端才知道的东西）。图注编号只依赖正文，前端算就够，
 *    不需要为它多一次往返。
 * 2. **语义不同**：引用有「池里有、正文没引」（不占号）这种状态，图注没有 ——
 *    图注只有「正文里出现了这一张」。
 *
 * 所以共用的是**规则**（本文件顶部这一条），不是同一个变量。
 * 若哪天引用编号也挪到前端算，`assignByAppearance` 可以直接复用。
 *
 * ## 为什么把编号写进文字（`图 1 · 熔池形貌`）而不是渲染时算
 *
 * 试过「存纯文字、渲染时注入编号」，两个问题：
 *
 * 1. **编辑器里看不到号**：用户在写的时候就要知道「这是图几」，
 *    否则改完保存、去预览才发现号码跳了；
 * 2. **导出要再实现一遍**：Word 导出（B4-16c）走的是后端，后端得再写一遍
 *    同样的编号逻辑 —— 两份实现必然漂移。
 *
 * 写进文字之后，编号是**普通文本**，预览与导出天然一致。
 * 代价是「用户可能手改数字」，但这与「引用标记 `[n]` 也是明文」是同一个取舍。
 */

/** 图注段落的前缀：`图 1`、`图1`、`图 1 ·`、`图 1：`、`图 1  熔池形貌` 都算。 */
const CAPTION_RE = /^\s*图\s*(\d+)\s*([·:：、.．]?)\s*/;

/** 从一段文字里读出图号。不是图注返回 null。 */
export function parseCaptionNumber(text: string): number | null {
  const match = CAPTION_RE.exec(String(text ?? ""));
  if (match === null) return null;
  const value = Number(match[1]);
  return Number.isFinite(value) && value > 0 ? value : null;
}

/**
 * 去掉编号，只留正文。
 *
 * ## 为什么重排要「先去号再加号」
 *
 * 若直接改数字（`图 2` → `图 1`），分隔符会保留原样 —— 用户在 `图 2·` 与
 * `图 2：` 之间混着写的时候，重排后分隔符仍是各不相同的一坨。
 * 统一走「剥掉前缀 → 重新拼」之后，全篇格式一致。
 */
export function stripCaptionNumber(text: string): string {
  return String(text ?? "").replace(CAPTION_RE, "").trim();
}

/**
 * 套上一个图号。`number` 非正则原样返回（不做格式修正，交给调用方判）。
 *
 * 分隔符固定用 `·`（中文间隔号）：`图 1 · 熔池形貌` 在三档字号下都读得开，
 * 而 `图 1 熔池形貌` 在没有空格的环境里会糊成一起。
 */
export function withCaptionNumber(text: string, number: number): string {
  const body = stripCaptionNumber(text);
  const label = `图 ${number}`;
  return body === "" ? label : `${label} · ${body}`;
}

/**
 * 按首现顺序给一组「需要编号的文本」分配 1..N。
 *
 * 这是 B4-12 引用编号与本项图注编号**共用的那条规则**的代码形态。
 * 传进来的顺序必须已经是「文档顺序」（章序 → 章内偏移），函数不排序。
 *
 * @returns 每个元素的新编号（长度与入参一致）
 */
export function assignByAppearance<T>(items: readonly T[]): number[] {
  return items.map((_item, index) => index + 1);
}

/**
 * 图注只认「**紧跟在一张图后面**的段落」。
 *
 * ## 为什么不能只认「段落以 `图 N` 开头」
 *
 * 中文论文里 `<p>图 3 所示为不同扫描策略下的熔池形貌。……</p>` 这种
 * **正文句子**极常见（引用图之后接着解释）。只按「开头是 图 N」判，
 * 会把这类正文当成图注去改号 —— 改完读者看到「图 1 所示为……」而那张图其实是第 3 张，
 * 比不编号更糟。
 *
 * 所以判据是**结构位置**：`<img>` 之后紧邻的那一个 `<p>图 N …</p>`。
 * 这是插图功能的产出形态（见 `insertFigureHtml`），位置是确定的。
 *
 * ## 交叉引用（「如图 3 所示」）为什么不动
 *
 * 它的号码应当跟着**目标图**走，而不是跟着自己所在位置走。
 * 现在还没有「图与交叉引用」的关联数据，所以一律不改 —— **宁可不动，也不要改错**。
 * 等真做交叉引用时，替换掉这条限制。
 */

/**
 * 找出一张图（`<img>`）与它后面那一段图注。
 *
 * ## 为什么 `</p>` 是可选的
 *
 * Tiptap 的 Image 配了 `inline: false`，它是**块级节点**：写进正文时
 * `<p><img></p>` 会被规范化成**顶层的 `<img>`**（`<p>` 被丢掉，因为
 * 块节点不能装在段落里）。所以序列化出来是：
 *
 *     <img src="..."><p>图 1 · 熔池形貌</p>
 *
 * 而手工写 HTML 或从别处粘进来的形态可能是 `<p><img></p><p>图注</p>`。
 * 两种都要认，所以 `(?:\s*<\/p>)?` 这一截是可选的 —— 只写死一种，
 * 另一种的图号就永远不重排（表现为「插第二张图后两张都是 图 1」）。
 */
const IMG_THEN_CAPTION =
  /(<img\b[^>]*>(?:\s*<\/p>)?\s*<p[^>]*>)(\s*图\s*(\d+)[^<]*)(<\/p>)/g;

/**
 * 重排一段富文本里的图注编号，返回新 HTML 与本段出现的图数。
 *
 * @param startNumber 本段第一张图应该拿到的号（跨章连续编号用）
 */
export function renumberSectionCaptions(
  html: string,
  startNumber: number,
): { html: string; count: number } {
  let cursor = startNumber;
  let count = 0;
  // 每次新建正则实例：带 `g` 的模块级正则会记住 `lastIndex`，
  // 第二次调用从中间开始扫（表现为「只重排了后半段」，且第一次是对的）
  const re = new RegExp(IMG_THEN_CAPTION.source, "g");
  const next = String(html ?? "").replace(
    re,
    (_all, open: string, body: string, _num: string, close: string) => {
      const number = cursor;
      cursor += 1;
      count += 1;
      return `${open}${withCaptionNumber(body, number)}${close}`;
    },
  );
  return { html: next, count };
}

/** 数一段 HTML 里有几个图注（不重排，只统计）。 */
export function countSectionCaptions(html: string): number {
  let count = 0;
  const re = new RegExp(IMG_THEN_CAPTION.source, "g");
  while (re.exec(String(html ?? "")) !== null) count += 1;
  return count;
}

export interface RenumberedSection {
  id: string;
  content: string;
}

/**
 * 整篇重排：按传入顺序（必须是章序）逐章重编号。
 *
 * 返回 id → 新内容的映射，**只包含真的变了的章** —— 与后端引用重排
 * （`renumber_citations` 只对改过的章 `revision + 1`）同一条口径：
 * 全部章都刷一遍版本号会让前端手里的 `expected_revision` 立刻过期。
 */
export function renumberDocumentCaptions(
  sections: readonly RenumberedSection[],
): { changed: Map<string, string>; total: number } {
  const changed = new Map<string, string>();
  let cursor = 1;
  for (const section of sections) {
    const before = section.content ?? "";
    const { html, count } = renumberSectionCaptions(before, cursor);
    cursor += count;
    if (html !== before) changed.set(section.id, html);
  }
  return { changed, total: cursor - 1 };
}

/**
 * 插图的 HTML 片段（成对产出：图片 + 图注段落）。
 *
 * ## 为什么图片**不**包在 `<p>` 里
 *
 * Tiptap 的 Image 配了 `inline: false`，是块级节点 —— 块节点不能装在段落里，
 * 写成 `<p><img></p>` 时 ProseMirror 会把 `<p>` 丢掉、留下顶层 `<img>`。
 * 既然结果一定是后者，就**直接产出后者**：前端生成的 HTML 与实际存储一致，
 * 调试时不会出现「我插的是 A，库里是 B」。
 *
 * ## 为什么图注另起一段
 *
 * 同一段里放图与文字，行高会被图撑成几百像素，图注落在图下方一大片空白里 ——
 * 看起来像「图注丢了」。分成两段后，两段各自的行高独立，图注紧贴图下缘。
 *
 * `data-fig-id` 保留图库 id：导出 Word（B4-16c）要按它去取**原图**，
 * 而不是编辑器里那张降采样过的。
 */
export function insertFigureHtml(options: {
  src: string;
  alt: string;
  figureId: string | null;
}): { imageHtml: string; captionHtml: string } {
  const figAttr = options.figureId === null ? "" : ` data-fig-id="${options.figureId}"`;
  const alt = options.alt.replace(/"/g, "&quot;").replace(/</g, "&lt;");
  return {
    imageHtml: `<img src="${options.src}" alt="${alt}"${figAttr}>`,
    // 图号先占 1；插入后立刻走一次重排把它改对
    captionHtml: `<p>图 1 · ${alt}</p>`,
  };
}
