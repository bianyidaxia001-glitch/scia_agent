import { describe, expect, it } from "vitest";

import { escapeHtml, renderMarkdown } from "@/utils/markdown";

/**
 * 轻量 Markdown 渲染 —— 模型答复要能读。
 *
 * 这里钉三件事：
 *
 * 1. **转义在前**：模型输出是不可信文本，`<img onerror>` 之类必须变成纯文字。
 *    整段先转义、之后只插入本模块的白名单标签，`v-html` 才安全。
 * 2. **表格要认**：模型爱把检索结果排成 `年份 | 标题 | score`，
 *    不支持的话竖线和 `|---|` 会原样显示，读起来像乱码。
 * 3. **半截不炸**：SSE 边收边渲染时输入必然是不完整的，
 *    未闭合的 `**` 与未闭合的列表都不能产出半个标签。
 */

describe("escapeHtml", () => {
  it("尖括号与引号都被转义", () => {
    expect(escapeHtml('<img src=x onerror="alert(1)">')).toBe(
      "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;",
    );
  });

  it("& 先换，不会出现二次转义", () => {
    // 若先换 < 再换 &，`&lt;` 会被再换成 `&amp;lt;`
    expect(escapeHtml("a & <b>")).toBe("a &amp; &lt;b&gt;");
  });
});

describe("renderMarkdown 安全性", () => {
  it("模型给的 HTML 标签不会被执行", () => {
    const html = renderMarkdown('<script>alert(1)</script>');
    expect(html).not.toContain("<script");
    expect(html).toContain("&lt;script&gt;");
  });

  it("表格单元格里的标签同样被转义", () => {
    const html = renderMarkdown(
      ["| 指标 | 值 |", "|---|---|", "| <b>x</b> | 1 |"].join("\n"),
    );
    expect(html).not.toContain("<b>");
    expect(html).toContain("&lt;b&gt;");
  });
});

describe("renderMarkdown 结构", () => {
  it("标题降两级：模型用 # 起手时不该比页面标题还大", () => {
    // # → h3、## → h4、### → h5、#### 及更深封顶 h6
    expect(renderMarkdown("# 结论")).toContain("<h3>结论</h3>");
    expect(renderMarkdown("## 小节")).toContain("<h4>小节</h4>");
    expect(renderMarkdown("### 深层")).toContain("<h5>深层</h5>");
    expect(renderMarkdown("##### 极深")).toContain("<h6>极深</h6>");
  });

  it("加粗与行内代码", () => {
    const html = renderMarkdown("命中 **10 条**，字段 `chunk_index`");
    expect(html).toContain("<strong>10 条</strong>");
    expect(html).toContain("<code>chunk_index</code>");
  });

  it("无序与有序列表分开成 ul / ol", () => {
    const ul = renderMarkdown("- 甲\n- 乙");
    expect(ul).toBe("<ul><li>甲</li><li>乙</li></ul>");
    const ol = renderMarkdown("1. 甲\n2. 乙");
    expect(ol).toBe("<ol><li>甲</li><li>乙</li></ol>");
  });

  it("列表里混进普通段落时先闭合列表", () => {
    const html = renderMarkdown("- 甲\n普通段落");
    expect(html).toBe("<ul><li>甲</li></ul><p>普通段落</p>");
  });

  it("相邻两块列表不合并成一个", () => {
    const html = renderMarkdown("- 甲\n\n1. 乙");
    expect(html).toBe("<ul><li>甲</li></ul><ol><li>乙</li></ol>");
  });

  it("[K3] 引用标记转成上标", () => {
    expect(renderMarkdown("见文献[K3]")).toContain('<sup class="md-mark" data-cite="K3">3</sup>');
  });
});

describe("renderMarkdown 表格", () => {
  it("表头 / 分隔行 / 数据行组成 table", () => {
    const html = renderMarkdown(
      ["| 年份 | 标题 | score |", "|---|---|---|", "| 2023 | 孔隙成因 | 13.0 |"].join("\n"),
    );
    expect(html).toContain("<table>");
    expect(html).toContain("<th");
    expect(html).toContain("年份");
    expect(html).toContain("孔隙成因");
    // 分隔行不该出现在输出里
    expect(html).not.toContain("|---");
  });

  it("冒号决定对齐", () => {
    const html = renderMarkdown(["| 左 | 中 | 右 |", "|:--|:-:|--:|", "| a | b | c |"].join("\n"));
    expect(html).toContain('style="text-align:left"');
    expect(html).toContain('style="text-align:center"');
    expect(html).toContain('style="text-align:right"');
  });

  it("数据行少于表头时补空单元格，不塌行", () => {
    const html = renderMarkdown(["| a | b | c |", "|---|---|---|", "| 1 |"].join("\n"));
    expect((html.match(/<td/g) ?? []).length).toBe(3);
  });

  it("只有竖线没有分隔行时不当表格（普通正文里的 | 不算）", () => {
    const html = renderMarkdown("| 这一行 | 只是正文 |");
    expect(html).not.toContain("<table>");
    expect(html).toContain("<p>");
  });
});

describe("renderMarkdown 半截输入", () => {
  it("未闭合的 ** 不产出半个 strong", () => {
    const html = renderMarkdown("命中 **10 条");
    expect(html).not.toContain("<strong>");
    expect(html).toContain("**10 条");
  });

  it("未闭合的列表在结尾自动闭合", () => {
    expect(renderMarkdown("- 甲\n- 乙")).toBe("<ul><li>甲</li><li>乙</li></ul>");
  });

  it("空输入返回空串而不是空标签", () => {
    expect(renderMarkdown("")).toBe("");
  });
});
