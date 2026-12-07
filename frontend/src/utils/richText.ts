/**
 * 富文本与纯文本的双向转换（B4-11）。
 *
 * ## 为什么需要这一层
 *
 * 论文正文在库里是**一列 `content`**，B4-11 之前存纯文本，之后存富文本 HTML。
 * 于是同一列里会同时存在两种形态：
 *
 * - 老稿子：纯文本，`\n\n` 分段；
 * - 新稿子：Tiptap 序列化的 HTML，`<p>` 分段。
 *
 * 下游有五个消费者，它们对「纯文本」和「HTML」的要求各不相同：
 *
 * | 消费者 | 要什么 | 为什么 |
 * |---|---|---|
 * | 编辑器 | HTML | Tiptap 只吃 HTML / JSON |
 * | 分屏预览 | **安全** HTML | 走 `v-html`，必须消毒 |
 * | 版本对比（`PaperSectionHistory`） | 纯文本 | 对 HTML 做字符 diff，标签会把差异淹掉 |
 * | 选中改写（`useRewrite`） | 纯文本 | 锚点校验靠字符比对，HTML 标签会被算进字数 |
 * | 导出 Word（后端） | 段落序列 | `python-docx` 只能逐段加文本 |
 *
 * 所以**判断「这一列到底是哪种形态」必须只有一处实现**（`isRichHtml`），
 * 否则五个消费者各写一套，早晚有一处判错 —— 而判错的后果是静默的：
 * 纯文本被当 HTML 消毒后 `<` 消失，或者 HTML 被当纯文本转义后满屏 `&lt;p&gt;`。
 *
 * ## 为什么判定看「首个块级标签」而不是「含不含 `<`」
 *
 * 正文里出现 `a < b`、`p < 0.05` 太正常了，`includes("<")` 会把这类稿子全部误判。
 * Tiptap 序列化的首字符必然是块级容器（`<p>` / `<h2>` / `<ul>` …），
 * 用「开头就是块级标签」判，误判率接近零。
 */

import { escapeHtml, textToParagraphHtml } from "./paperRender";

/**
 * Tiptap 会产出的块级容器。
 *
 * 只列块级：行内标签（`<strong>` / `<em>`）单独出现在开头是不可能的，
 * 出现在开头说明用户手打了一个数学不等式，不该被判成富文本。
 */
const BLOCK_START =
  // `img` / `figure` 也是块级起点（B4-16c 补）：Tiptap 的 Image 配了
  // `inline: false`，所以「章首第一屏就是一张图」时正文**以 `<img` 开头**。
  // 漏了它，这段会被判成纯文本 → `toPlainText` 原样返回带标签的字符串，
  // 编辑区和字数统计里都会出现一串 HTML。
  /^\s*<(p|h[1-6]|ul|ol|blockquote|pre|table|div|hr|img|figure)(\s[^>]*)?\/?>/i;

/**
 * 判定一段 `content` 是富文本 HTML 还是纯文本。
 *
 * 判据只有一条：**去掉前导空白后，开头是不是一个块级标签**。
 * 空字符串判为纯文本（空内容没有形态可言）。
 */
export function isRichHtml(content: string): boolean {
  return BLOCK_START.test(String(content ?? ""));
}

/** 需要在前后断开成段落的块级标签。 */
const BLOCK_TAGS = new Set([
  "P",
  "DIV",
  "H1",
  "H2",
  "H3",
  "H4",
  "H5",
  "H6",
  "BLOCKQUOTE",
  "PRE",
  "LI",
  "TR",
  "FIGURE",
  "FIGCAPTION",
]);

/**
 * HTML → 纯文本，段落之间用 `\n\n`（与后端 `to_docx` 的口径一致）。
 *
 * 用 `DOMParser` 而不是正则：正则解 HTML 遇到属性里的 `>`、嵌套同名标签、
 * CDATA 就会错，而错法是静默的（少几段读不出来）。
 *
 * **不追求还原排版**：这个函数只服务于 diff 与锚点校验，
 * 项目符号、序号、缩进全部丢掉 —— 它们不同版本之间本来也不会变，
 * 留着只会让 diff 多出一堆噪音。
 */
export function htmlToPlain(html: string): string {
  const raw = String(html ?? "");
  if (raw.trim() === "") return "";

  // jsdom / 浏览器都有 DOMParser；没有 DOM 的环境（SSR 构建期）直接降级成去标签，
  // 不抛错 —— 这个函数在任何环境下都不应该让页面白屏
  const Parser = typeof DOMParser === "undefined" ? null : DOMParser;
  if (Parser === null) {
    return raw
      .replace(/<br\s*\/?>/gi, "\n")
      .replace(/<\/(p|div|h[1-6]|li|tr|blockquote|pre)>/gi, "\n\n")
      .replace(/<[^>]*>/g, "")
      .replace(/&nbsp;/g, " ")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&amp;/g, "&")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  const doc = new Parser().parseFromString(raw, "text/html");
  const parts: string[] = [];
  collectText(doc.body, parts);

  return parts
    .join("")
    // 实体解码后 `&nbsp;` 是 U+00A0。不换成普通空格的话，diff 会把它算成字符变化，
    // 而人眼完全看不出差别 —— 表现为「明明没改却显示改了 3 个字」
    .replace(/\u00a0/g, " ")
    // 三个以上换行收成两个：块级标签连续结束时（`</ul></li></p>`）会叠出空段
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/** 递归收集文本节点，块级元素结束后补 `\n\n`。 */
function collectText(node: Node, out: string[]): void {
  node.childNodes.forEach((child) => {
    if (child.nodeType === 3 /* Node.TEXT_NODE */) {
      out.push(child.textContent ?? "");
      return;
    }
    if (child.nodeType !== 1 /* Node.ELEMENT_NODE */) return;

    const el = child as Element;
    const tag = el.tagName.toUpperCase();
    if (tag === "BR") {
      out.push("\n");
      return;
    }
    // script / style 不该出现在正文里；万一有也不把它的内容算成正文
    if (tag === "SCRIPT" || tag === "STYLE") return;

    collectText(el, out);
    if (BLOCK_TAGS.has(tag)) out.push("\n\n");
  });
}

/**
 * 存储值 → 编辑器可用的 HTML。
 *
 * 纯文本也要转成段落 HTML：Tiptap 拿到不含标签的字符串会当成**单个文本节点**
 * （整章变一段，换行全丢），不会自己按 `\n\n` 切段。
 */
export function toEditorHtml(content: string): string {
  const raw = String(content ?? "");
  if (raw.trim() === "") return "";
  if (isRichHtml(raw)) return raw;
  return textToParagraphHtml(raw);
}

/**
 * 编辑器输出 → 存储值。
 *
 * Tiptap 的空文档序列化是 `<p></p>`。原样存进去会让「空章节」判定失效
 * （`to_docx` 里 `if not body: continue` 跳不过去，导出 Word 多一堆空标题），
 * 所以在这里归一成空串。
 */
export function fromEditorHtml(html: string): string {
  const raw = String(html ?? "");
  // 只有空段落 / 空 div / 只有换行，都算空
  const stripped = raw
    .replace(/<p[^>]*>\s*(<br\s*\/?>\s*)*<\/p>/gi, "")
    .replace(/<[^>]*>/g, "")
    .replace(/&nbsp;/g, " ")
    .replace(/\u00a0/g, " ")
    .trim();
  if (stripped === "") return "";
  return raw;
}

/**
 * 存储值 → 纯文本（不管它原来是哪种形态）。
 *
 * 字数统计、diff、改写锚点都用这个，不要直接用 `.length` ——
 * HTML 的 `.length` 把标签也算进去了，`<p>` 会莫名贡献 3 个字。
 */
export function toPlainText(content: string): string {
  const raw = String(content ?? "");
  if (!isRichHtml(raw)) return raw;
  return htmlToPlain(raw);
}

/**
 * 纯文本片段 → 可安全塞进 HTML 的片段（转义）。
 *
 * 改写结果、引用标记这类**用户可见的纯文本**要插进富文本时走这里，
 * 否则正文里的 `a < b` 会被浏览器吃掉一半。
 */
export function plainFragmentToHtml(text: string): string {
  return escapeHtml(text).replace(/\n/g, "<br />");
}
