/**
 * 公式渲染（B4-16b）的单元测试。
 *
 * ## 为什么这些用例大多围绕「认不认公式」
 *
 * KaTeX 自己的渲染正确性有一整个上游测试套件，我们不需要验「`\frac` 画得对不对」。
 * 真正会出问题的是**我们这层的判据**：
 *
 * - `$5 与 $6` 是金额还是公式？
 * - `$$x$$` 会不会被拆成两个行内公式？
 * - `\$100` 里的 `$` 是不是定界符？
 * - 整段一个公式 vs 公式夹在句中，编号该给谁？
 *
 * 这些判据错了，界面不会报错，只会「有的公式渲了、有的没渲」，
 * 或者「编号从 2 开始」——都是要盯很久才发现的那种。
 */
import { describe, expect, it, beforeAll } from "vitest";

import {
  __resetMathForTest,
  countBlockFormulas,
  ensureMathReady,
  isMathReady,
  mathInsertHtml,
  normalizeLatexInput,
  previewMathHtml,
  renderSectionMath,
  splitMathText,
} from "@/utils/paperMath";
import { sanitizeHtml } from "@/utils/paperRender";

/** 少写点重复的「取第 n 个 tex」。 */
function texes(text: string): string[] {
  return splitMathText(text)
    .filter((piece) => piece.tex !== undefined)
    .map((piece) => String(piece.tex));
}

beforeAll(async () => {
  // KaTeX 是动态加载的，renderToString 之前必须先 ready。
  // 测试环境里它能正常加载（纯 JS，不需要真实布局）
  const ok = await ensureMathReady();
  expect(ok).toBe(true);
});

describe("splitMathText：认不认公式", () => {
  it("行内公式 `$x$` 被认出来", () => {
    expect(texes("其中 $\\alpha+\\beta$ 表示")).toEqual(["\\alpha+\\beta"]);
  });

  it("`$$x$$` 走独立分支，**不会**被拆成两个行内公式", () => {
    // 正则左侧分支优先。若把 `\$([^$\n]+?)\$` 写在前面，`$$x$$` 会被匹成
    // 「`$` + `x` + `$`」，剩下两个孤零零的 `$` —— 页面上会多出两个美元符
    const pieces = splitMathText("$$x$$");
    expect(pieces).toHaveLength(1);
    expect(pieces[0].display).toBe(true);
    expect(pieces[0].tex).toBe("x");
  });

  it("`$5 与 $6` 不认（首尾空白 = 那是金额不是公式）", () => {
    // 这是 Markdown 的通行约定：`$5 and $6` 里的 `$` 后面跟着空格。
    // 不判这条的话，正文里写「成本 $5 与 $6」会得到一个「5 与」的公式
    expect(texes("成本 $5 与 $6 之间")).toEqual([]);
  });

  it("`\\$100` 是转义的美元，不当定界符", () => {
    expect(texes("价格 \\$100 到 \\$200")).toEqual([]);
  });

  it("未闭合的 `$` 不认（宁可原样显示，也不吃掉后半段）", () => {
    expect(texes("这里只有一个 $ 符号")).toEqual([]);
  });

  it("一个文本节点里可以有多条公式", () => {
    expect(texes("$a$ 与 $b$ 与 $$c$$")).toEqual(["a", "b", "c"]);
    expect(splitMathText("$a$ 与 $b$ 与 $$c$$").filter((p) => p.display)).toHaveLength(1);
  });

  it("普通文本原样保留，顺序不乱", () => {
    const pieces = splitMathText("前 $x$ 后");
    expect(pieces.map((piece) => piece.text ?? `<${piece.tex}>`)).toEqual([
      "前 ",
      "<x>",
      " 后",
    ]);
  });

  it("没有 `$` 时只返回一段文本（快路径）", () => {
    expect(splitMathText("纯文本，没有公式")).toEqual([{ text: "纯文本，没有公式", display: false }]);
  });
});

describe("normalizeLatexInput", () => {
  it("去掉粘进来的定界符", () => {
    expect(normalizeLatexInput("$$\\frac{a}{b}$$")).toBe("\\frac{a}{b}");
    expect(normalizeLatexInput("$x$")).toBe("x");
  });

  it("压平换行（LaTeX 里换行等于空格，真正换行要写 \\\\）", () => {
    // 不压平的话，Tiptap 会把 `\n` 序列化成 `<br>`，
    // 公式被拆进两个文本节点 → 匹配不上 → 多行公式永远渲不出来
    expect(normalizeLatexInput("a +\n  b")).toBe("a + b");
  });

  it("空输入还是空", () => {
    expect(normalizeLatexInput("")).toBe("");
    expect(normalizeLatexInput("  \n ")).toBe("");
  });
});

describe("renderSectionMath：渲染与编号", () => {
  it("独占一段的 `$$…$$` → 居中块 + 编号 (1)", () => {
    const { html, count } = renderSectionMath("<p>$$E = mc^2$$</p>", 1);
    expect(count).toBe(1);
    expect(html).toContain("paper-math--block");
    expect(html).toContain("(1)");
    // KaTeX 的输出必须真的在（不是只留了个空壳）
    expect(html).toContain("katex");
  });

  it("多个独立公式按顺序编号", () => {
    const { html, count } = renderSectionMath("<p>$$a$$</p><p>$$b$$</p>", 1);
    expect(count).toBe(2);
    expect(html).toContain("(1)");
    expect(html).toContain("(2)");
  });

  it("startNumber 生效（跨章连续编号）", () => {
    const { html } = renderSectionMath("<p>$$a$$</p>", 5);
    expect(html).toContain("(5)");
    expect(html).not.toContain("(1)");
  });

  it("行内公式不编号、不占块", () => {
    const { html, count } = renderSectionMath("<p>其中 $x$ 表示</p>", 1);
    expect(count).toBe(0);
    expect(html).not.toContain("paper-math--block");
    expect(html).toContain("其中");
  });

  it("夹在句中的 `$$…$$` 渲成 display 但**不编号**（编号只在独占一段时给）", () => {
    // 段内公式的编号没有排版位置（编号要贴整行右边缘），给它是骗人的
    const { html, count } = renderSectionMath("<p>前 $$a$$ 后</p>", 1);
    expect(count).toBe(0);
    expect(html).toContain("paper-math--display");
    expect(html).not.toContain("paper-math--block");
  });

  it("<p> 里除了公式还有别的节点时不算独立公式", () => {
    // 判据是「整段只有一个文本节点且内容是 $$…$$」。多一个空白/换行就不算，
    // 因为它已经不是「这一整段就是这条公式」了
    const { count } = renderSectionMath("<p>$$a$$<strong>注</strong></p>", 1);
    expect(count).toBe(0);
  });

  it("语法错误不抛异常，渲成 KaTeX 的错误标记", () => {
    // `throwOnError: false`：写错一个括号不该让整篇预览白屏
    const { html, count } = renderSectionMath("<p>$$\\frac{a}{$$</p>", 1);
    expect(count).toBe(1);
    expect(html).toContain("katex-error");
  });

  it("没有 `$` 的正文原样返回（不动 HTML 结构）", () => {
    const source = "<p>普通段落</p><p><strong>加粗</strong></p>";
    expect(renderSectionMath(source, 1)).toEqual({ html: source, count: 0 });
  });

  it("渲染结果不破坏已有标签结构", () => {
    const { html } = renderSectionMath("<p>前 $x$ <strong>粗</strong></p>", 1);
    expect(html).toContain("<strong>粗</strong>");
    expect(html.startsWith("<p>")).toBe(true);
  });
});

describe("countBlockFormulas 与渲染计数同口径", () => {
  it("两种输入下 counts 一致", () => {
    const cases = [
      "<p>$$a$$</p>",
      "<p>$$a$$</p><p>$$b$$</p>",
      "<p>其中 $x$ 表示</p>",
      "<p>前 $$a$$ 后</p>",
      "<p>$$a$$<strong>x</strong></p>",
    ];
    for (const source of cases) {
      const rendered = renderSectionMath(source, 1);
      expect(countBlockFormulas(source)).toBe(rendered.count);
    }
  });
});

describe("安全：不产出可执行 / 可外链的节点", () => {
  /**
   * ⚠️ 断言只能盯「产出了什么节点」，**不能盯「源码字符串有没有出现」**。
   *
   * KaTeX 会把原始 TeX 原样放进 MathML 的
   * `<annotation encoding="application/x-tex">`（供复制公式与屏幕阅读器用）。
   * 所以 `\href{javascript:...}` 的文本一定在 HTML 里 ——
   * 但它在 annotation 的**文本节点**里，浏览器不会执行、也不会当属性解析。
   * 第一版断言 `not.toContain("x.example")` 就是这么假红的（实测确认）。
   */
  it("`\\href` 不产生可点的 `<a>`（trust: false）", () => {
    // trust 是 KaTeX 的真安全开关。开了它 `\href{javascript:...}` 就是一条
    // 可执行通道，而预览是拿 v-html 直接插进 DOM 的
    const { html } = renderSectionMath("<p>$$\\href{javascript:alert(1)}{x}$$</p>", 1);
    expect(html).not.toContain("<a ");
    expect(html.toLowerCase()).not.toContain("href=\"javascript:");
  });

  it("`\\includegraphics` 不产生 `<img>`（缺省不加载外部资源）", () => {
    const { html } = renderSectionMath("<p>$$\\includegraphics{http://x.example/a.png}$$</p>", 1);
    expect(html).not.toContain("<img");
  });

  it("真实调用顺序（先消毒再渲公式）下，`onerror` 不会活到 DOM 里", () => {
    /* ## 这条验的是**顺序**，不是 KaTeX 的转义
     *
     * `renderSectionMath` 内部要 `host.innerHTML = source` —— 那一刻
     * 任何 `<img onerror>` 都会被解析成真元素。也就是说**它假定入参已消毒**。
     *
     * 实测确认过：直接喂未消毒的 HTML，`onerror` 会活下来。
     * 而真实链路（`PaperSplitPreview`）是 `renderSectionHtml`（过 DOMPurify）
     * → `renderSectionMath`，所以最终是安全的。
     *
     * 顺带说明为什么顺序不能反：KaTeX 的输出靠 `class` 排版，
     * 而 `sanitizeHtml` 不放 `class` —— 先渲后消毒会让公式变成一堆错位字符。
     */
    const dirty = "<p>$$a$$</p><img src=x onerror=alert(1)><p>后文</p>";
    const { html } = renderSectionMath(sanitizeHtml(dirty), 1);
    expect(html).not.toContain("onerror");
    // 反证：消毒没把内容搞坏 —— 公式照渲、编号照给、后文还在
    expect(html).toContain("katex");
    expect(html).toContain("(1)");
    expect(html).toContain("后文");
  });
});

describe("previewMathHtml（对话框预览）", () => {
  it("直接渲染，不经 HTML 解析 —— `x < y` 不会被吞", () => {
    // 若走 `innerHTML` 那条路，`<` 会被当标签开始，预览当场变样
    const html = previewMathHtml("x < y", false);
    expect(html).toContain("katex");
    // KaTeX 会把 `<` 渲成关系符（MathML 里是 &lt; 或 <mo>），关键是没有报错
    expect(html).not.toContain("katex-error");
  });

  it("空输入返回空串（不渲一个空壳）", () => {
    expect(previewMathHtml("", false)).toBe("");
    expect(previewMathHtml("   ", false)).toBe("");
  });

  it("独立模式带 --display 类", () => {
    expect(previewMathHtml("a", true)).toContain("paper-math--display");
    expect(previewMathHtml("a", false)).not.toContain("paper-math--display");
  });
});

describe("mathInsertHtml", () => {
  it("独立公式独占一段", () => {
    // 独占一段是它会被编号的前提（判据见 renderSectionMath）
    const html = mathInsertHtml("a+b", true);
    // A5 起末尾会带一个自动生成的 `{#label}`（交叉引用「式 (5)」靠它定位）。
    // label 是随机串，所以只断言形状，不断言具体值。
    expect(html).toMatch(/^<p>\$\$a\+b\$\$ \{#eq-[0-9a-f]{8}\}<\/p>$/);
  });

  it("独立公式的 label 每次不同（同一篇里不会撞）", () => {
    const first = mathInsertHtml("a+b", true);
    const second = mathInsertHtml("a+b", true);
    expect(first).not.toBe(second);
  });

  it("行内公式不带 label", () => {
    // 行内公式不编号，也就不需要定位符
    expect(mathInsertHtml("a+b", false)).toBe("$a+b$");
  });

  it("行内公式就是文本", () => {
    expect(mathInsertHtml("a+b", false)).toBe("$a+b$");
  });
});

describe("未加载时不渲染（降级而不是报错）", () => {
  it("reset 之后 renderSectionMath 原样返回", () => {
    // 模拟「KaTeX 还没加载完」：调用方应当拿到源码，而不是空白
    __resetMathForTest();
    expect(isMathReady()).toBe(false);
    const source = "<p>$$a$$</p>";
    expect(renderSectionMath(source, 1)).toEqual({ html: source, count: 0 });
    expect(previewMathHtml("a", false)).toBe("");
  });
});
