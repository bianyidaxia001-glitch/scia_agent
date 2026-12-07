import { describe, expect, it } from "vitest";

import {
  countSectionCaptions,
  insertFigureHtml,
  parseCaptionNumber,
  renumberDocumentCaptions,
  renumberSectionCaptions,
  stripCaptionNumber,
  withCaptionNumber,
} from "@/utils/figureCaption";
import { renderSectionHtml } from "@/utils/paperRender";

/**
 * 图注编号（B4-16a）。
 *
 * 这一层最贵的错法是**把正文句子当图注改号**：中文论文里
 * 「图 3 所示为不同扫描策略下的熔池形貌。」这种段落极常见，
 * 一旦被当成图注重排，读者看到的「图 1」指的其实是第 3 张图 ——
 * 比不编号更糟，而且作者要到校对阶段才会发现。
 *
 * 所以判据是**结构位置**（紧跟 `<img>` 的那一段），不是「段落以 图 N 开头」。
 */

const PNG = "data:image/png;base64,iVBORw0KGgo=";

describe("parseCaptionNumber / stripCaptionNumber / withCaptionNumber", () => {
  it("识别常见写法", () => {
    expect(parseCaptionNumber("图 1 · 熔池形貌")).toBe(1);
    expect(parseCaptionNumber("图12 残余应力")).toBe(12);
    expect(parseCaptionNumber("  图 3：示意")).toBe(3);
  });

  it("不是图注的返回 null", () => {
    expect(parseCaptionNumber("如图所示")).toBeNull();
    expect(parseCaptionNumber("图A 示意")).toBeNull();
    expect(parseCaptionNumber("")).toBeNull();
  });

  it("剥号只去前缀不做别的", () => {
    expect(stripCaptionNumber("图 2 · 熔池形貌")).toBe("熔池形貌");
    expect(stripCaptionNumber("图2：残余应力对比")).toBe("残余应力对比");
    expect(stripCaptionNumber("熔池形貌")).toBe("熔池形貌");
  });

  it("套号统一成「图 N · 正文」", () => {
    // 分隔符统一：`图 2：` 与 `图 2·` 混着写时，重排后要一致
    expect(withCaptionNumber("图 2：熔池形貌", 1)).toBe("图 1 · 熔池形貌");
    expect(withCaptionNumber("熔池形貌", 3)).toBe("图 3 · 熔池形貌");
  });

  it("正文为空时只留编号", () => {
    expect(withCaptionNumber("图 1", 5)).toBe("图 5");
    expect(withCaptionNumber("   ", 2)).toBe("图 2");
  });
});

describe("insertFigureHtml", () => {
  it("图**不包** `<p>`，图注另起一段", () => {
    /* Tiptap 的 Image 是块级节点：写成 `<p><img></p>` 会被 ProseMirror
       规范成顶层 `<img>`（`<p>` 被丢掉）。所以直接产出后者，
       让「前端生成的 HTML」与「库里的 HTML」一致。 */
    const { imageHtml, captionHtml } = insertFigureHtml({
      src: PNG,
      alt: "熔池形貌",
      figureId: "f-1",
    });
    expect(imageHtml).toBe(`<img src="${PNG}" alt="熔池形貌" data-fig-id="f-1">`);
    expect(captionHtml).toBe("<p>图 1 · 熔池形貌</p>");
  });

  it("没有图库 id 时不写 data-fig-id", () => {
    const { imageHtml } = insertFigureHtml({ src: PNG, alt: "x", figureId: null });
    expect(imageHtml).not.toContain("data-fig-id");
  });

  it("标题里的引号被转义（否则 HTML 结构会断）", () => {
    const { imageHtml } = insertFigureHtml({
      src: PNG,
      alt: '含"引号"的标题',
      figureId: null,
    });
    expect(imageHtml).toContain("&quot;");
    expect(imageHtml).not.toContain('alt="含"引号"');
  });
});

describe("renumberSectionCaptions：只认结构位置", () => {
  it("块级 img（Tiptap 实际产出）后面的图注会被重编号", () => {
    const html = `<img src="${PNG}" alt="a"><p>图 9 · 熔池形貌</p>`;
    const { html: next, count } = renumberSectionCaptions(html, 3);
    expect(count).toBe(1);
    expect(next).toContain("<p>图 3 · 熔池形貌</p>");
  });

  it("**正文句子以「图 N」开头不会被当图注**", () => {
    // 这是本文件存在的核心理由：中文论文里这种句子极常见
    const html = "<p>图 3 所示为不同扫描策略下的熔池形貌。可以看出……</p>";
    const { html: next, count } = renumberSectionCaptions(html, 1);
    expect(count).toBe(0);
    expect(next).toBe(html);
  });

  it("没有图注的段不受影响", () => {
    const html = "<p>普通正文</p><p>图 2 不是图注因为没有图在前面</p>";
    const { html: next } = renumberSectionCaptions(html, 1);
    expect(next).toBe(html);
  });

  it("包在 `<p>` 里的 img 也认（手工写 / 粘贴进来的形态）", () => {
    const html = `<p><img src="${PNG}" alt="a"></p><p>图 9 · 熔池形貌</p>`;
    const { html: next, count } = renumberSectionCaptions(html, 2);
    expect(count).toBe(1);
    expect(next).toContain("<p>图 2 · 熔池形貌</p>");
  });

  it("多张图按顺序连续编号", () => {
    const html =
      `<img src="${PNG}" alt="a"><p>图 5 · 甲</p>` +
      `<p>中间正文</p>` +
      `<img src="${PNG}" alt="b"><p>图 8 · 乙</p>`;
    const { html: next, count } = renumberSectionCaptions(html, 1);
    expect(count).toBe(2);
    expect(next).toContain("<p>图 1 · 甲</p>");
    expect(next).toContain("<p>图 2 · 乙</p>");
  });

  it("startNumber 生效（跨章连续编号）", () => {
    const html = `<img src="${PNG}" alt="a"><p>图 1 · 甲</p>`;
    const { html: next } = renumberSectionCaptions(html, 7);
    expect(next).toContain("<p>图 7 · 甲</p>");
  });

  it("连续调用两次结果一致（不能有 lastIndex 残留）", () => {
    // 带 g 的正则复用实例时第二次从中间开始扫 —— 表现为「只重排后半段」
    const html =
      `<img src="${PNG}" alt="a"><p>图 1 · 甲</p>` +
      `<img src="${PNG}" alt="b"><p>图 2 · 乙</p>`;
    const first = renumberSectionCaptions(html, 1);
    const second = renumberSectionCaptions(html, 1);
    expect(second).toEqual(first);
  });

  it("空串与无图的 HTML 原样返回", () => {
    expect(renumberSectionCaptions("", 1).count).toBe(0);
    expect(renumberSectionCaptions("<p>纯文字</p>", 1).html).toBe("<p>纯文字</p>");
  });
});

describe("countSectionCaptions", () => {
  it("数的是图注不是 img 标签数", () => {
    // 用户从别处粘进来的图标、公式截图不该占图号
    const html = `<img src="${PNG}" alt="a"><p>图 1 · 甲</p>`;
    expect(countSectionCaptions(html)).toBe(1);
  });

  it("没有图注返回 0", () => {
    expect(countSectionCaptions("<p>纯文字</p>")).toBe(0);
  });
});

describe("renumberDocumentCaptions", () => {
  const sections = [
    // 故意写错成 图 4：s1 本来就是第 1 张，重排后应当变成 图 1（会进 changed）
    { id: "s1", content: `<img src="${PNG}" alt="a"><p>图 4 · 甲</p>` },
    { id: "s2", content: "<p>没有图的章</p>" },
    {
      id: "s3",
      // 也故意写错（图 7 / 图 8）：这样才能验证「跨章从 2 开始连续」
      content:
        `<img src="${PNG}" alt="b"><p>图 7 · 乙</p>` +
        `<img src="${PNG}" alt="c"><p>图 8 · 丙</p>`,
    },
  ];

  it("跨章连续编号", () => {
    const { changed, total } = renumberDocumentCaptions(sections);
    expect(total).toBe(3);
    expect(changed.get("s1")).toContain("图 1 · 甲");
    // s3 的号从 2 起（前面已有 1 张）
    expect(changed.get("s3")).toContain("图 2 · 乙");
    expect(changed.get("s3")).toContain("图 3 · 丙");
  });

  it("**只返回真的变了的章**（全刷版本号会让别的标签页 409）", () => {
    const { changed } = renumberDocumentCaptions(sections);
    expect(changed.has("s2")).toBe(false);
  });

  it("已经在正确状态时 changed 为空", () => {
    const { changed, total } = renumberDocumentCaptions([
      { id: "a", content: `<img src="${PNG}" alt="x"><p>图 1 · 甲</p>` },
    ]);
    expect(total).toBe(1);
    expect(changed.size).toBe(0);
  });

  it("打乱号码后能修回来", () => {
    const broken = [
      { id: "a", content: `<img src="${PNG}" alt="x"><p>图 5 · 甲</p>` },
      { id: "b", content: `<img src="${PNG}" alt="y"><p>图 9 · 乙</p>` },
    ];
    const { changed } = renumberDocumentCaptions(broken);
    expect(changed.get("a")).toContain("图 1 · 甲");
    expect(changed.get("b")).toContain("图 2 · 乙");
  });
});

describe("预览渲染：插图能过消毒白名单", () => {
  it("data:image 的 img 保留下来", () => {
    // 白名单里不放 src 的话，插图在分屏预览里是空白 —— 而编辑器里看得见，
    // 用户会以为是预览的 bug
    const html = renderSectionHtml(
      `<img src="${PNG}" alt="熔池形貌" data-fig-id="f-1"><p>图 1 · 熔池形貌</p>`,
      { treatAsHtml: true },
    );
    expect(html).toContain("<img");
    expect(html).toContain("data:image/png");
    expect(html).toContain("熔池形貌");
  });

  it("**javascript: 的 src 被剥掉**", () => {
    // 放开 src 就等于放开了一条执行通道
    const html = renderSectionHtml(
      '<p><img src="javascript:alert(1)"></p>',
      { treatAsHtml: true },
    );
    expect(html.toLowerCase()).not.toContain("javascript:");
  });

  it("**外链 http 图被剥掉**（把「谁看了这稿子」送给第三方）", () => {
    const html = renderSectionHtml(
      '<p><img src="https://tracker.example.com/p.png"></p>',
      { treatAsHtml: true },
    );
    expect(html).not.toContain("tracker.example.com");
  });

  it("data:text/html 不算图片", () => {
    const html = renderSectionHtml(
      '<p><img src="data:text/html;base64,PHNjcmlwdD4="></p>',
      { treatAsHtml: true },
    );
    expect(html).not.toContain("data:text/html");
  });

  it("表格的 colspan / rowspan 还在", () => {
    const html = renderSectionHtml(
      '<table><tbody><tr><td colspan="2" rowspan="3">x</td></tr></tbody></table>',
      { treatAsHtml: true },
    );
    expect(html).toContain('colspan="2"');
    expect(html).toContain('rowspan="3"');
  });

  it("table / tr / td 都在白名单里（否则插的表预览里消失）", () => {
    const html = renderSectionHtml(
      "<table><thead><tr><th>a</th></tr></thead><tbody><tr><td>b</td></tr></tbody></table>",
      { treatAsHtml: true },
    );
    expect(html).toContain("<table");
    expect(html).toContain("<th");
    expect(html).toContain("<td");
  });

  it("style / class 仍被剥掉", () => {
    const html = renderSectionHtml(
      `<p style="position:fixed" class="x"><img src="${PNG}" class="y"></p>`,
      { treatAsHtml: true },
    );
    expect(html).not.toContain("position:fixed");
    expect(html).not.toContain('class="x"');
    expect(html).not.toContain('class="y"');
  });
});
