/**
 * 论文公式渲染（B4-16b）。
 *
 * ## 口径：源码态存 `$...$`，渲染态才出公式
 *
 * v3 已定「不做所见即所得公式面板」（WYSIWYG 要 MathLive ≈800KB 且要改 Tiptap
 * schema）。所以正文里存的就是 **LaTeX 源码**：
 *
 * | 写法 | 含义 | 渲染结果 |
 * |---|---|---|
 * | `$\alpha+\beta$` | 行内公式 | 与文字同行的公式 |
 * | `$$\frac{a}{b}$$` 独占一段 | 独立公式 | 居中 + 右侧编号 `(1)` |
 * | `$$\frac{a}{b}$$` 夹在句中 | 段内 display 公式 | 居中但**不编号** |
 *
 * ## 编号不写进正文
 *
 * 与图号（`utils/figureCaption.ts`）同一条口径：编号在渲染时按**首现顺序**算。
 * 写进正文的话，在中间插一个公式就要手工把后面所有号 +1，漏一个就重号 ——
 * 而「重号」在投稿时是硬伤。
 *
 * 代价是「正文里搜 `(3)` 搜不到」——这是可接受的，因为读者看的是排版结果，
 * 作者改的是公式本身。导出 Word（B4-16c）会按同一口径重新算一遍。
 *
 * ## 为什么必须在 `sanitizeHtml` **之后**做
 *
 * KaTeX 的输出是一堆 `<span class="katex">` / `<span class="mord">`。
 * `paperRender.sanitizeHtml` 的白名单**不放 `class`**（理由见那边的注释），
 * 先渲后消毒会把 KaTeX 的排版类名全剥光 —— 页面上会出现一堆错位的字符，
 * 看起来像「公式渲染坏了」，实际是 class 没了。
 *
 * 所以顺序固定：**消毒 → 渲公式**。渲出来的 HTML 不再过 DOMPurify，
 * 因为它是 KaTeX 生成的受控输出（见下面的安全配置）。
 *
 * ## 安全配置
 *
 * - `trust: false`：禁掉 `\href`、`\includegraphics`、`\htmlClass` 等能引入
 *   外部资源或注入属性的命令。**这是 KaTeX 唯一的安全开关**，不能开。
 * - `throwOnError: false`：写错一个括号就让整页预览崩掉是不可接受的。
 *   渲染成红色错误文本，用户自己看得见、也不影响别的内容。
 * - `maxSize: 50`：`\rule{1000em}{1000em}` 能把页面撑成一个空白长条，
 *   限制单侧最大 50em。
 * - `maxExpand: 1000`：默认值，防 `\def` 递归展开把浏览器卡死。
 * - `strict: false`：中文混在公式里、`$x$` 里写全角标点时不去控制台刷警告。
 *   **它不是安全开关**（安全只看 `trust`），只影响「要不要抱怨写法不规范」。
 */
import { ref } from "vue";
// KaTeX 的样式（约 23KB，字体按 unicode-range 分片按需下载）。
// **静态引入**而不是跟着 JS 一起动态 import：动态引 CSS 在测试环境会抛，
// 而 23KB 的代价远小于「公式没字体、渲染成一堆错位字符」的风险。
import "katex/dist/katex.min.css";

/** KaTeX 的 API 面（只声明用到的部分，避免把整包类型拖进主 bundle 的类型图）。 */
interface KatexApi {
  renderToString: (tex: string, options?: Record<string, unknown>) => string;
}

/**
 * 是否已可渲染公式。
 *
 * ## 为什么用一个模块级 ref，而不是让调用方自己管状态
 *
 * 公式是**所有预览位置都要用**的能力（分屏预览、将来的导出预览、阅读模式）。
 * 每个调用点各写一遍「加载 → 设 flag → 触发重算」不现实，也必然有人漏。
 *
 * 放在这里的副作用是「utils 里出现了 vue 的 ref」——但它的语义是
 * **「一份共享的加载状态」**，比做成一个只包一个 ref 的 composable 更直接。
 * computed 里读它会自动建立依赖，加载完成后预览自己重算。
 */
export const mathReady = ref(false);

let katex: KatexApi | null = null;
let loading: Promise<boolean> | null = null;

/**
 * 加载 KaTeX。**动态 import**：约 280KB 的解析器不该进首屏主包
 * （论文页不是每个人每次都开）。
 *
 * CSS 是静态引入的（见文件顶部）：23KB，且它引用的字体文件带
 * `unicode-range` 分片 —— 浏览器只下载页面上真正用到的几个字形，
 * 不是「一次拉 60 个 woff2」。所以没必要为它做动态化，
 * 反而动态引 CSS 在测试环境里会抛错。
 */
export function ensureMathReady(): Promise<boolean> {
  if (katex !== null) return Promise.resolve(true);
  if (loading !== null) return loading;
  loading = (async () => {
    try {
      const mod = (await import("katex")) as unknown as {
        default?: KatexApi;
      } & KatexApi;
      // ESM 与 CJS 两种导出形态：Vite 走 `.mjs` 拿到的是 default，
      // 而某些测试环境的转译会直接给模块对象
      katex = mod.default ?? mod;
      mathReady.value = true;
      return true;
    } catch {
      // 加载失败**允许重试**：一次网络抖动不该让整个会话都没有公式
      loading = null;
      return false;
    }
  })();
  return loading;
}

/** 同步问「现在能不能渲」。不能渲时调用方应原样输出源码。 */
export function isMathReady(): boolean {
  return katex !== null;
}

/** 仅供测试：把单例重置回未加载态（模块级状态不重置会让用例相互污染）。 */
export function __resetMathForTest(): void {
  katex = null;
  loading = null;
  mathReady.value = false;
}

/**
 * 公式定界符。
 *
 * ## 为什么 `$$` 写在 `$` 前面
 *
 * 正则的**左侧分支优先**。反过来写的话 `$$x$$` 会被 `\$([^$\n]+?)\$`
 * 匹配成「一个空公式 + 内容 + 一个空公式」—— 行内正则不允许内容里有 `$`，
 * 所以 `$$x$$` 里的第一个 `$` 后面紧跟 `$`，第一个分支匹配失败，
 * 第二个分支从第二个 `$` 开始匹配 `x`、再遇到 `$` 收尾，得到 `$x$` 的行内公式，
 * 剩下的 `$` 变成普通字符。**渲染结果少一对定界符、还多出一个孤零零的 `$`。**
 *
 * ## 为什么行内公式不允许换行
 *
 * `$a\nb$` 在论文里几乎总是「漏了收尾的 `$`」而不是真想写跨行行内公式。
 * 限制不跨行，能把「一个漏写的 `$` 吃掉后面半页」这种事故限制在同一段里。
 */
const MATH_PATTERN = /\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$/g;

/** 一段文本里「独占整段」的独立公式。 */
/**
 * 整段只有一个独立公式。
 *
 * ## 末尾为什么允许 `{#label}`（A5）
 *
 * 交叉引用「式 (5)」需要一个**稳定的定位符**才能找到目标公式，
 * 而公式本身是纯文本 `$$…$$`，没有任何属性可挂。所以约定
 * `$$E=mc^2$$ {#eq-mass}` —— `{#…}` 写在 `$$` **外面**，是 LaTeX 的
 * `\label{}` 惯例的 HTML 化写法，写论文的人认这个。
 *
 * 不这么做的两条替代方案都是死路：
 * - 用「第几个公式」当 id：在中间插一个公式，后面所有引用全部指错，且不报错；
 * - 用公式内容的哈希：`x` 改成 `x'` 就断链，同样静默。
 *
 * ## 三处显示的差别（**别搞混**）
 *
 * | 位置 | 看到什么 |
 * |---|---|
 * | 编辑区 | `$$…$$ {#eq-mass}` 全都在 —— 编辑区本来就是源码态 |
 * | 预览 / 导出 | 只剩渲染好的公式 + 右侧 `(5)`，`{#…}` 被剥掉 |
 * | 存库 | 带 `{#…}` 的源码 |
 *
 * 编辑区能看到 `{#eq-mass}` 是**有意的**：那里显示的就是 LaTeX 源码，
 * 与 `$$` 本身同理。代价是用户可能误删 —— 删了之后引用变「式 (?)」，
 * 而不是静默指到别的公式，这是可接受的失败方式。
 *
 * 正则与 `utils/xref.ts` 的 `EQ_PARAGRAPH` 必须保持一致 —— 不一致会出现
 * 「渲染成公式了但没编号」或反过来的错位。
 */
const WHOLE_BLOCK_PATTERN = /^\s*\$\$([\s\S]+?)\$\$\s*(?:\{#[^}\s]*\})?\s*$/;

interface Piece {
  /** 普通文本（已确定不是公式） */
  text?: string;
  /** 公式源码（不含定界符） */
  tex?: string;
  display: boolean;
}

/**
 * 把一段文本切成「普通文本 / 行内公式 / 独立公式」的片段序列。
 *
 * ## 为什么要自己切、不用 `String.replace`
 *
 * 三个判据都需要**上下文**，正则的回调拿不到：
 *
 * 1. `\$100`（转义的美元）不是公式 —— 要看匹配位置的前一个字符；
 * 2. `$5 与 $6` 不是公式 —— 要看首尾是否空白（Markdown 的通行约定）；
 * 3. 「整段只有一个 `$$…$$`」才编号 —— 要看整段是不是就这一个公式。
 *
 * 而且替换结果是 **DOM 节点**（要往里塞 KaTeX 输出），字符串 replace
 * 之后再 `innerHTML` 解析一遍会让 KaTeX 的输出被二次解析（`<span>` 里
 * 的 `<annotation>` 会被 HTML 解析器改写）。
 */
export function splitMathText(text: string): Piece[] {
  const pieces: Piece[] = [];
  const source = String(text ?? "");
  if (source === "") return pieces;

  let cursor = 0;
  const re = new RegExp(MATH_PATTERN.source, "g");
  let match: RegExpExecArray | null = re.exec(source);
  while (match !== null) {
    const [whole, displayTex, inlineTex] = match;
    const prev = match.index > 0 ? source[match.index - 1] : "";
    const escaped = prev === "\\";
    // 行内公式：首尾不能是空白。`$ 5 $` 是「美元金额」的常见写法，
    // 而 LaTeX 本身也不把 `$ x $` 当公式（会报 "missing $ inserted"）
    const inlineOk =
      inlineTex !== undefined && inlineTex.trim() === inlineTex && inlineTex.trim() !== "";
    const usable = !escaped && (displayTex !== undefined || inlineOk);

    if (!usable) {
      // 不认：把这一段原样留着，继续往后找（从 `whole` 之后接着扫，
      // 不能停在原地 —— 否则 `$5 与 $6` 会让扫描器卡在第一个 `$` 上）
      match = re.exec(source);
      continue;
    }

    if (match.index > cursor) {
      pieces.push({ text: source.slice(cursor, match.index), display: false });
    }
    pieces.push({
      tex: displayTex ?? inlineTex,
      display: displayTex !== undefined,
    });
    cursor = match.index + whole.length;
    match = re.exec(source);
  }

  if (cursor < source.length) {
    pieces.push({ text: source.slice(cursor), display: false });
  }
  return pieces;
}

/** 一段文本里有没有可以渲染的公式（用来跳过大多数不含公式的节点）。 */
export function hasMath(text: string): boolean {
  return splitMathText(text).some((piece) => piece.tex !== undefined);
}

/**
 * 数一段 HTML 里有几个**独立公式**（要编号的那种）。不渲染，只数。
 *
 * 与 `renderSectionMath` 用同一个判据（整段只有一个 `$$…$$`），
 * 所以「数的个数」与「渲出来的编号个数」不会分叉。
 */
export function countBlockFormulas(html: string): number {
  const source = String(html ?? "");
  if (!source.includes("$$")) return 0;
  const host = document.createElement("template");
  host.innerHTML = source;
  let count = 0;
  for (const paragraph of Array.from(host.content.querySelectorAll("p"))) {
    const text = paragraph.textContent ?? "";
    if (WHOLE_BLOCK_PATTERN.test(text)) count += 1;
  }
  return count;
}

function renderOne(tex: string, displayMode: boolean): string {
  if (katex === null) return "";
  try {
    return katex.renderToString(tex, {
      displayMode,
      throwOnError: false,
      trust: false,
      strict: false,
      maxSize: 50,
      maxExpand: 1000,
      // 不加 `errorColor`：KaTeX 的默认红（#cc0000）是内联样式写死的，
      // 换成主题色要 `!important` 覆盖 inline style，为一条错误提示不值当
    });
  } catch {
    // `throwOnError: false` 已经兜住语法错误，这里兜的是「KaTeX 内部异常」
    // （极端嵌套输入）。兜住它，别让一整章预览因为一个公式消失
    return "";
  }
}

/**
 * 把一段**已消毒的** HTML 里的公式渲染成 KaTeX 输出。
 *
 * @param startNumber 本段第一个独立公式的编号（跨章连续用）
 * @returns 新 HTML + 本段渲染了几个独立公式（调用方据此推进下一章的起始号）
 *
 * ## ⚠️ 入参必须是**已消毒**的 HTML
 *
 * 函数内部要 `host.innerHTML = source` 才能按文本节点找公式，
 * 那一刻任何 `<img onerror>` 都会被解析成真元素。也就是说它**不做消毒**，
 * 假定调用方已经过 `sanitizeHtml`。
 *
 * 实测确认过：直接喂未消毒的 HTML，`onerror` 会活到 DOM 里。
 * 真实链路是 `renderSectionHtml`（过 DOMPurify）→ 本函数，所以安全 ——
 * 但将来若有人从别处调它（比如「把存下来的 HTML 直接渲预览」），
 * 这条前提必须显式检查。`tests/paperMath.spec.ts` 有一条用例守着这个顺序。
 *
 * ## 为什么返回计数而不是让调用方自己数
 *
 * 「渲染时算出来的编号」与「事后数的个数」用两套代码，早晚不一致。
 * 让渲染过程自己报数，编号的连续性就有了唯一来源。
 */
export function renderSectionMath(
  html: string,
  startNumber = 1,
): { html: string; count: number } {
  const source = String(html ?? "");
  // 不 ready 时原样返回：调用方（预览）会读到 `mathReady`，加载完自动重算
  if (katex === null || !source.includes("$")) return { html: source, count: 0 };

  const host = document.createElement("template");
  host.innerHTML = source;

  let next = startNumber;
  let count = 0;

  // 先收集再改：TreeWalker 在遍历过程中改 DOM 会跳节点
  const walker = document.createTreeWalker(host.content, NodeFilter.SHOW_TEXT);
  const textNodes: Text[] = [];
  while (walker.nextNode() !== null) textNodes.push(walker.currentNode as Text);

  /** 缺省命名空间下创建元素：`document.createElement` 在 XHTML 环境会出问题 */
  const make = (tag: string, className: string, inner = ""): HTMLElement => {
    const element = document.createElement(tag);
    element.className = className;
    if (inner !== "") element.innerHTML = inner;
    return element;
  };

  for (const node of textNodes) {
    const text = node.nodeValue ?? "";
    if (!text.includes("$")) continue;

    const parent = node.parentElement;
    const isWholeParagraph =
      parent !== null &&
      parent.tagName === "P" &&
      parent.childNodes.length === 1 &&
      WHOLE_BLOCK_PATTERN.test(text);

    // ---- 独立公式：整段只有一个 `$$…$$` ----
    if (isWholeParagraph && parent !== null) {
      const tex = (WHOLE_BLOCK_PATTERN.exec(text) ?? [])[1] ?? "";
      const rendered = renderOne(tex, true);
      if (rendered === "") continue;
      const block = make("div", "paper-math paper-math--block");
      block.appendChild(make("span", "paper-math__body", rendered));
      block.appendChild(make("span", "paper-math__num", `(${next})`));
      next += 1;
      count += 1;
      parent.replaceWith(block);
      continue;
    }

    // ---- 段内：逐段替换成 span（行内或段内 display） ----
    const pieces = splitMathText(text);
    if (!pieces.some((piece) => piece.tex !== undefined)) continue;

    const fragment = document.createDocumentFragment();
    for (const piece of pieces) {
      if (piece.tex === undefined) {
        fragment.appendChild(document.createTextNode(piece.text ?? ""));
        continue;
      }
      const rendered = renderOne(piece.tex, piece.display);
      if (rendered === "") {
        // 渲不出来（KaTeX 内部异常）就把源码原样留着 —— 比留一个空白好，
        // 用户看得见自己写的是什么，也方便改
        fragment.appendChild(document.createTextNode(piece.display ? `$$${piece.tex}$$` : `$${piece.tex}$`));
        continue;
      }
      fragment.appendChild(
        make("span", piece.display ? "paper-math paper-math--display" : "paper-math", rendered),
      );
    }
    node.replaceWith(fragment);
  }

  return { html: host.innerHTML, count };
}

/**
 * 给输入框做实时预览用：直接渲一段 LaTeX，**不走 HTML 解析**。
 *
 * ## 为什么不让对话框复用 `renderSectionMath`
 *
 * 那条路要把源码拼成 HTML 再 `innerHTML` 解析 —— 而用户此刻输入的正是
 * 任意 LaTeX，`x < y` 里的 `<` 会被当标签开始，预览当场变样。
 * 这里直接调 `renderToString`，源码从头到尾只是字符串。
 *
 * 编号也不给：预览是「看看这一条长什么样」，编号由正文里它在第几位决定。
 */
export function previewMathHtml(latex: string, display: boolean): string {
  const body = normalizeLatexInput(latex);
  if (body === "" || katex === null) return "";
  const rendered = renderOne(body, display);
  if (rendered === "") return "";
  return `<span class="paper-math${display ? " paper-math--display" : ""}">${rendered}</span>`;
}

/**
 * 整理用户输入的 LaTeX：去掉可能被一起粘进来的定界符，压平换行。
 *
 * ## 为什么要压平换行
 *
 * 编辑器是 Tiptap 的段落，**段落里放不下裸换行** —— 多行输入的 `\n`
 * 会被序列化成 `<br>`。而公式识别是在**单个文本节点**里做的，
 * `$$` 与收尾 `$$` 之间隔着 `<br>` 就是两个文本节点，匹配不上，
 * 表现为「多行公式插进去没渲染，还是源码」。
 *
 * LaTeX 里换行本来就等价于空格（真正换行要写 `\\`），所以压成空格不改变语义。
 */
export function normalizeLatexInput(raw: string): string {
  return String(raw ?? "")
    .replace(/^\s*\$\$?/, "")
    .replace(/\$\$?\s*$/, "")
    .replace(/\s*\n\s*/g, " ")
    .trim();
}

/**
 * 生成要插入编辑器的 HTML。
 *
 * 独立公式插成 `<p>$$…$$</p>`：ProseMirror 会把 `insertContent` 的块级内容
 * 拆开当前段落，公式因此独占一段 —— 而「独占一段」正是它会被编号的前提
 * （见 `renderSectionMath` 的判据）。
 */
export function mathInsertHtml(latex: string, display: boolean): string {
  const body = normalizeLatexInput(latex);
  if (display) return `<p>$$${body}$$ {#${newEqLabel()}}</p>`;
  return `$${body}$`;
}

/**
 * 生成一个公式 label（A5）。
 *
 * ## 为什么要自动生成而不是让用户填
 *
 * 用户不知道「label」是什么，弹一个输入框问「给这个公式起个名字」
 * 会让插入公式变成两步。而交叉引用要能用，label 就必须存在。
 *
 * ## 为什么是 `eq-` + 8 位十六进制
 *
 * - 短：正文里 `{#eq-a1b2c3d4}` 不至于太吵；
 * - 稳：内容怎么改都不变（改公式不会碰 `$$` 外面那截）；
 * - 不撞：同一篇论文里有几十个公式，8 位十六进制足够。
 *
 * `crypto.randomUUID` 在非安全上下文（http 局域网部署）里不存在，
 * 所以退回 `Math.random` —— 这个 id 只需要篇内不撞。
 */
export function newEqLabel(): string {
  const raw =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 8)
      : Math.random().toString(16).slice(2, 10);
  return `eq-${raw}`;
}
