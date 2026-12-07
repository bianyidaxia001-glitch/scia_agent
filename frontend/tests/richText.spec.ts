import { describe, expect, it } from "vitest";

import {
  fromEditorHtml,
  htmlToPlain,
  isRichHtml,
  plainFragmentToHtml,
  toEditorHtml,
  toPlainText,
} from "@/utils/richText";

/**
 * 富文本 / 纯文本双形态（B4-11）。
 *
 * 这一层的每个函数都被下游至少一个消费者依赖，判错的**后果是静默的**：
 *
 * - `isRichHtml` 把纯文本误判成 HTML → 消毒后 `p < 0.05` 里的 `<` 消失；
 * - `isRichHtml` 把 HTML 误判成纯文本 → 预览里满屏 `&lt;p&gt;`；
 * - `htmlToPlain` 段落分隔算错 → 版本对比把「整章改了一段」显示成「改了整章」。
 *
 * 所以测试重点不在「能不能跑」，在**误判边界**上。
 */

describe("isRichHtml", () => {
  it("Tiptap 序列化的段落是富文本", () => {
    expect(isRichHtml("<p>熔池温度显著升高。</p>")).toBe(true);
  });

  it("各级标题、列表、引用块都是富文本", () => {
    for (const tag of ["h1", "h2", "h3", "h4", "ul", "ol", "blockquote", "pre", "div", "table"]) {
      expect(isRichHtml(`<${tag}>x</${tag}>`)).toBe(true);
    }
  });

  it("前导空白不影响判定", () => {
    // 从 Word / 网页粘进来的内容常带换行与缩进
    expect(isRichHtml("\n\n  <p>正文</p>")).toBe(true);
  });

  it("带属性的块级标签也是富文本", () => {
    expect(isRichHtml('<p style="text-indent:2em">正文</p>')).toBe(true);
  });

  it("**以插图开头**的章也算富文本（B4-16c 补）", () => {
    // Tiptap 的 Image 是块级节点，所以「章首第一屏就是一张图」时
    // content 以 `<img` 开头。判成纯文本的话，编辑器里会出现一串
    // 字面量 `<img src="data:image/png;base64,...">`，字数也跟着虚高
    expect(isRichHtml('<img src="data:image/png;base64,AAA">')).toBe(true);
    expect(isRichHtml('<img src="data:image/png;base64,AAA"><p>图 1 · 示意</p>')).toBe(true);
    expect(isRichHtml('<figure><img src="x.png"></figure>')).toBe(true);
  });

  it("自闭合的 `<img />` 也认", () => {
    expect(isRichHtml('<img src="x.png" />')).toBe(true);
  });

  // ---- 以下是最容易误判的边界 ----

  it("正文里的数学不等式不是富文本", () => {
    // 论文里写「p < 0.05」「a < b」极其常见。用 includes("<") 判会全部误判，
    // 而这些稿子一旦被判成 HTML，消毒会把 `< 0.05 显著...` 整段吃掉
    expect(isRichHtml("回归系数 p < 0.05，差异显著。")).toBe(false);
    expect(isRichHtml("当 a < b 时成立")).toBe(false);
  });

  it("开头是行内标签不算富文本", () => {
    // `<strong>` 单独出现在开头说明用户手打了一个标记，不是 Tiptap 的输出
    // （Tiptap 的块级容器永远在最外层）
    expect(isRichHtml("<strong>加粗</strong>不是块级")).toBe(false);
  });

  it("空串与空白串不是富文本", () => {
    expect(isRichHtml("")).toBe(false);
    expect(isRichHtml("   \n\n  ")).toBe(false);
  });

  it("纯文本段落不是富文本", () => {
    expect(isRichHtml("第一段\n\n第二段")).toBe(false);
  });
});

describe("htmlToPlain", () => {
  it("段落之间是空行（与后端 to_docx 的 \\n\\n 口径一致）", () => {
    expect(htmlToPlain("<p>第一段</p><p>第二段</p>")).toBe("第一段\n\n第二段");
  });

  it("段内 <br> 是单换行", () => {
    expect(htmlToPlain("<p>第一行<br>第二行</p>")).toBe("第一行\n第二行");
  });

  it("列表逐项成段", () => {
    expect(htmlToPlain("<ul><li>甲</li><li>乙</li></ul>")).toBe("甲\n\n乙");
  });

  it("标题也算块级，与正文分开", () => {
    expect(htmlToPlain("<h2>方法</h2><p>本文采用……</p>")).toBe("方法\n\n本文采用……");
  });

  it("实体被解码", () => {
    // 富文本里 `&lt;` 是转义过的 `<`，纯文本要还原成真实字符，
    // 否则版本对比会把「同一句话」判成不同
    expect(htmlToPlain("<p>p &lt; 0.05</p>")).toBe("p < 0.05");
  });

  it("&nbsp; 变成普通空格", () => {
    // 不换的话它有宽度、进 diff 算改动，而人眼完全看不出差别
    // —— 表现为「明明没改却显示改了 3 个字」
    expect(htmlToPlain("<p>前&nbsp;后</p>")).toBe("前 后");
  });

  it("空段落不产生空行", () => {
    expect(htmlToPlain("<p>甲</p><p></p><p>乙</p>")).toBe("甲\n\n乙");
  });

  it("script / style 的内容不算正文", () => {
    expect(htmlToPlain("<p>正文</p><script>alert(1)</script>")).toBe("正文");
    expect(htmlToPlain("<style>p{color:red}</style><p>正文</p>")).toBe("正文");
  });

  it("空输入返回空串", () => {
    expect(htmlToPlain("")).toBe("");
    expect(htmlToPlain("   ")).toBe("");
  });

  it("三层嵌套的块级不会叠出第三个换行", () => {
    // `</li></ul></blockquote>` 连续收尾会叠出 `\n\n\n\n`
    expect(htmlToPlain("<blockquote><ul><li>引用里的一条</li></ul></blockquote>")).toBe(
      "引用里的一条",
    );
  });
});

describe("toEditorHtml", () => {
  it("纯文本按空行切成段落", () => {
    expect(toEditorHtml("第一段\n\n第二段")).toBe("<p>第一段</p><p>第二段</p>");
  });

  it("纯文本里的 < 被转义（不会变成标签）", () => {
    expect(toEditorHtml("p < 0.05")).toBe("<p>p &lt; 0.05</p>");
  });

  it("已是富文本则原样返回", () => {
    const html = "<h2>方法</h2><p>正文</p>";
    expect(toEditorHtml(html)).toBe(html);
  });

  it("空值返回空串", () => {
    expect(toEditorHtml("")).toBe("");
    expect(toEditorHtml("  \n ")).toBe("");
  });
});

describe("fromEditorHtml", () => {
  it("空段落归一成空串", () => {
    // Tiptap 的空文档序列化就是 <p></p>。原样存进去 → 空章节判非空
    // → 导出 Word 多出一堆只有标题的空章
    expect(fromEditorHtml("<p></p>")).toBe("");
  });

  it("只剩 <br> 的空段落也归一成空串", () => {
    expect(fromEditorHtml("<p><br></p>")).toBe("");
    expect(fromEditorHtml("<p><br /></p>")).toBe("");
  });

  it("&nbsp; 占位算空", () => {
    expect(fromEditorHtml("<p>&nbsp;</p>")).toBe("");
  });

  it("有内容则原样保留（含标签）", () => {
    const html = "<p>正文</p>";
    expect(fromEditorHtml(html)).toBe(html);
  });

  it("纯文本原样通过", () => {
    // 老稿子的纯文本经过编辑器时不该被改写成 HTML（值没变就不该标脏）
    expect(fromEditorHtml("老稿子正文")).toBe("老稿子正文");
  });

  it("多个空段落全是空", () => {
    expect(fromEditorHtml("<p></p><p></p><p><br></p>")).toBe("");
  });
});

describe("toPlainText", () => {
  it("富文本取纯文本", () => {
    expect(toPlainText("<p>甲</p><p>乙</p>")).toBe("甲\n\n乙");
  });

  it("纯文本原样返回", () => {
    expect(toPlainText("甲\n\n乙")).toBe("甲\n\n乙");
  });

  it("字数不含标签", () => {
    // `.length` 会把 `<p>` 的 3 个字符算进去，导致字数虚高
    expect(toPlainText("<p>四个汉字</p>").length).toBe(4);
  });

  it("空值返回空串", () => {
    expect(toPlainText("")).toBe("");
  });
});

describe("plainFragmentToHtml", () => {
  it("转义会破坏结构的字符", () => {
    expect(plainFragmentToHtml("a < b & c")).toBe("a &lt; b &amp; c");
  });

  it("换行变 <br>", () => {
    expect(plainFragmentToHtml("甲\n乙")).toBe("甲<br />乙");
  });

  it("普通中文原样", () => {
    expect(plainFragmentToHtml("熔池温度")).toBe("熔池温度");
  });
});
