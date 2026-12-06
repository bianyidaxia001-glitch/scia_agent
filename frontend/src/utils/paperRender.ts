/**
 * 论文预览的 HTML 渲染（B4-10）。
 *
 * ## 为什么分成「转 HTML」与「消毒」两步
 *
 * 正文现在是**纯文本**，将来 B4-11 换成 Tiptap 之后会是**富文本 HTML**。
 * 两条路都要能渲染，所以：
 *
 * 1. `textToParagraphHtml` 只负责纯文本 → 段落 HTML（**全程转义**，
 *    这一步本身不产生 XSS）；
 * 2. 统一在最后过一道 `sanitizeHtml`（DOMPurify）。
 *
 * 为什么要多做第 2 步：现在的纯文本路径**本来不需要** v-html（用插值就够），
 * 但预览是「近似 Word 版式」的富内容容器，一旦将来支持富文本或用户粘进来的
 * 带标签内容，`v-html` 就是存储型 XSS 通道（项目有共享可见性、
 * 导师/同门能看别人的稿子）。**安全红线不能等到功能需要时才补** ——
 * 那时已经有一批带标签的正文存在库里了。
 *
 * ## 为什么段落按空行切，而不是按单换行
 *
 * 后端存的正文是「`\n\n` 分段、段内 `\n` 换行」的口径（`to_docx` 也是这么切的）。
 * 按单换行切会把作者用 Shift+Enter 写的软换行拆成独立段落，读起来每行都缩进。
 */
import DOMPurify from "dompurify";

/**
 * 纯文本正文 → 段落 HTML。
 *
 * - 多个连续空行合并成一个段落分隔（`\n\n\n` 与 `\n\n` 等价）；
 * - 段内的单个 `\n` 渲染成 `<br>`；
 * - **所有文本都经过转义**：`<`、`>`、`&` 等原样显示，不会被当成标签。
 *
 * 参考文献章特殊：每行一条 `[n] ...`，按行输出而不是按空行分段 ——
 * 按空行切的话一整串参考文献会变成一个巨大的段落，行距全乱。
 */
export function textToParagraphHtml(text: string, options: { perLine?: boolean } = {}): string {
  const raw = String(text ?? "");
  if (raw.trim() === "") return "";

  if (options.perLine === true) {
    // 逐行一条（参考文献）：保留空行跳过，每条一个 <p>
    return raw
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line !== "")
      .map((line) => `<p>${escapeHtml(line)}</p>`)
      .join("");
  }

  return raw
    .split(/\n{2,}/)
    .map((block) => block.trim())
    .filter((block) => block !== "")
    .map((block) => {
      // 段内软换行 → <br>。先转义再拼 <br>，顺序不能反 ——
      // 反了的话 `<br>` 会被再转义一次，页面上出现字面量 "&lt;br&gt;"
      const withBreaks = block
        .split("\n")
        .map((line) => escapeHtml(line.trim()))
        .join("<br />");
      return `<p>${withBreaks}</p>`;
    })
    .join("");
}

/** 最小 HTML 转义。只处理会影响解析的五个字符，够用且不引入依赖。 */
export function escapeHtml(text: string): string {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * 允许的标签与属性白名单。
 *
 * ## 为什么白名单这么窄
 *
 * 预览只需要「段落、换行、加粗、斜体、上下标、列表、表格」——
 * 这些是学术正文会用到的最小集合。**不放 `style`、不放 `class`、不放 `a`**：
 *
 * - `style` 能做的破坏比想象的多（`position: fixed` 能盖住整个界面、
 *   `background: url(...)` 能发起外链请求做埋点）；
 * - `class` 会与项目自己的 `.paper-split__*` 撞名，把预览的排版搅乱；
 * - `a` 在预览里点了会跳走，而预览是「看排版」的场景，不需要外链。
 *
 * B4-11 换 Tiptap 之后若确实需要链接，再单独评审放不放 ——
 * 而不是现在先放开、以后收紧（收紧会破坏已有数据）。
 */
const ALLOWED_TAGS = [
  "p",
  "br",
  "strong",
  "b",
  "em",
  "i",
  "u",
  "s",
  "sub",
  "sup",
  "ul",
  "ol",
  "li",
  "blockquote",
  "h1",
  "h2",
  "h3",
  "h4",
  "table",
  "thead",
  "tbody",
  "tr",
  "th",
  "td",
  "code",
  "pre",
  "span",
  "div",
];

const ALLOWED_ATTR = ["colspan", "rowspan"];

/**
 * 消毒。所有要 `v-html` 的内容都必须先过这里。
 *
 * ## 为什么允许 `span` / `div` 但不允许它们的属性
 *
 * Tiptap 产出的 HTML 会带 `<span>` 包裹（比如上标标记）。
 * 允许标签、剥掉属性，既能显示结构，又不会让 `style` / `class` 进来。
 */
export function sanitizeHtml(html: string): string {
  return DOMPurify.sanitize(String(html ?? ""), {
    ALLOWED_TAGS,
    ALLOWED_ATTR,
    // 剥掉所有 `on*` 与 `javascript:` —— DOMPurify 默认会做，这里显式声明意图
    FORBID_ATTR: ["style", "class", "id", "onerror", "onload", "onclick"],
    // 不允许注释与处理指令（它们没有渲染价值，只是噪音）
    ALLOW_DATA_ATTR: false,
    KEEP_CONTENT: true,
  });
}

/** 一步到位：纯文本/HTML → 安全 HTML。 */
export function renderSectionHtml(
  content: string,
  options: { perLine?: boolean; treatAsHtml?: boolean } = {},
): string {
  const raw = String(content ?? "");
  if (raw.trim() === "") return "";
  // 富文本路径（B4-11 之后）：直接消毒，不再转义
  if (options.treatAsHtml === true) return sanitizeHtml(raw);
  return sanitizeHtml(textToParagraphHtml(raw, { perLine: options.perLine === true }));
}
