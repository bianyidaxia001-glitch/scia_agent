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
  // B4-16a：插图。`figure` / `figcaption` 留着是因为 Tiptap 的 Image 扩展在某些
  // 粘贴路径下会产出 `<figure>` 包裹；我们自己的插图是 `<p><img></p><p>图注</p>`。
  "figure",
  "figcaption",
  "img",
];

const ALLOWED_ATTR = [
  "colspan",
  "rowspan",
  // B4-16a：插图要 `src`（dataURL）与 `alt`（图注文本的镜像，也用于无障碍）。
  // `data-fig-id` 是图库 id，导出 Word 时按它去取原图（B4-16c）。
  "src",
  "alt",
  "data-fig-id",
  // A1：引用标记。`data-cite-id` 是「这条引用指向哪篇文献」的唯一联系，
  // 被剥掉之后引用就退化成普通文字 `[1]`：点不了、查不到、删了池也不知道。
  // 单独点名放行，理由同 `data-fig-id`（`ALLOW_DATA_ATTR` 保持 false）。
  "data-cite-id",
  // 未解析标记。**必须一起放行** —— 否则刷新一次「这条引用的文献不在库里」
  // 的灰底提示就消失了，用户会以为它自己修好了。
  "data-cite-unresolved",
  // A5：交叉引用。三个属性缺一不可，理由同 `data-cite-id`：
  //   - `data-xref-kind` 丢了 → 渲染时按 fig 处理，「表 2」显示成「图 ?」；
  //   - `data-xref-id` 丢了 → 退化成普通文字，改号再也改不到它；
  //   - `data-xref-unresolved` 丢了 → 「目标不在了」的灰底不再出现。
  // 三个都是静默失效（页面能看、数字错），所以必须点名放行。
  "data-xref-kind",
  "data-xref-id",
  "data-xref-unresolved",
  // A5：表格的稳定 id（交叉引用「表 2」靠它）。**老内容没有这个属性**，
  // 那些表不参与编号、也不能被引用 —— 详见 `utils/xref.ts` 文件头。
  "data-tab-id",
];

/**
 * 允许的 URI 形态。
 *
 * ## 为什么必须显式限制 `img src`
 *
 * `src` 一旦进白名单，`src="javascript:..."` 就成了一条执行通道。
 * DOMPurify 默认会拦 `javascript:`，但**默认放行 `data:`** —— 而 `data:text/html`
 * 可以在某些浏览器的 `<img>` 之外被复用成页面。
 *
 * 所以只放行两类：
 * 1. `data:image/*` —— 我们自己插入的 dataURL；
 * 2. 相对路径 / 站内绝对路径 —— 万一将来改成「src 指向接口地址」。
 *
 * **不放行 `http(s):`**：预览里加载外链图等于把「谁看了这份稿子、什么时候看的」
 * 送给第三方服务器，而论文预览是私有内容。
 */
const ALLOWED_URI_REGEXP = /^(?:data:image\/[a-z+]+;base64,|\/(?!\/)|[\w.-]+(?:\/[\w.-]+)*$)/i;

/**
 * 消毒。所有要 `v-html` 的内容都必须先过这里。
 *
 * ## 为什么允许 `span` / `div` 但不允许它们的属性
 *
 * Tiptap 产出的 HTML 会带 `<span>` 包裹（比如上标标记）。
 * 允许标签、剥掉属性，既能显示结构，又不会让 `style` / `class` 进来。
 */
export function sanitizeHtml(html: string): string {
  return enforceImageSrc(DOMPurify.sanitize(String(html ?? ""), {
    ALLOWED_TAGS,
    ALLOWED_ATTR,
    // 剥掉所有 `on*` 与 `javascript:` —— DOMPurify 默认会做，这里显式声明意图
    FORBID_ATTR: ["style", "class", "id", "onerror", "onload", "onclick"],
    // 不允许注释与处理指令（它们没有渲染价值，只是噪音）。
    // ⚠️ 但 `data-fig-id` 要活下来：它是插图与图库原图之间的唯一联系，
    // 被剥掉之后导出 Word 就拿不到高清原图。所以 `ALLOW_DATA_ATTR` 保持 false、
    // 单独在 `ALLOWED_ATTR` 里点名放行这一个属性。
    ALLOW_DATA_ATTR: false,
    ALLOWED_URI_REGEXP,
    KEEP_CONTENT: true,
  }));
}

/**
 * 只允许 `data:image/*` 与站内相对路径的 `<img src>`，其余整张图丢掉。
 *
 * ## 为什么 `ALLOWED_URI_REGEXP` 还不够（实测踩到）
 *
 * DOMPurify 内部有一张 **`DATA_URI_TAGS`** 白名单（audio / video / img / source…），
 * 命中它的标签可以带 `data:` URI，**走的是另一条分支、不看
 * `ALLOWED_URI_REGEXP`**。所以 `src="data:text/html;base64,…"` 会被放行 ——
 * 实测确认（`tests/figureCaption.spec.ts` 的「data:text/html 不算图片」）。
 *
 * 配置项里没有开关能关掉那张表，所以这里做一道后置校验：
 * 解析一遍、逐张看图、不合格就移除。
 *
 * ## 为什么用 `<template>` 而不是 `DOMParser`
 *
 * `<template>` 的内容是惰性的：解析期间**不会加载图片、不会执行脚本**
 * （`DOMParser` 的 `text/html` 也不执行脚本，但会创建 document，
 * 在某些环境下触发额外的资源解析）。这里只要一个「能查能删」的容器。
 */
function enforceImageSrc(html: string): string {
  if (!/<img/i.test(html)) return html;
  const host = document.createElement("template");
  host.innerHTML = html;
  const images = Array.from(host.content.querySelectorAll("img"));
  let removed = 0;
  for (const image of images) {
    const src = image.getAttribute("src") ?? "";
    if (!ALLOWED_URI_REGEXP.test(src)) {
      image.remove();
      removed += 1;
    }
  }
  // 一张都没删就返回原串：省一次序列化，也让「没插图」的常见路径零开销
  return removed === 0 ? html : host.innerHTML;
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
