/**
 * 交叉引用重排（A5）。
 *
 * 这份测试守的是**最容易静默出错**的一条链路：图号变了、引用没变。
 * 那种情况下接口 200、页面能看、单测全过，只有读者会发现「见图 3」指的是别的图。
 *
 * 所以每条用例都同时断言两件事：**目标自己的号** 与 **引用里的号**。
 */

import { describe, expect, it } from "vitest";

import {
  applyXrefNumbers,
  buildXrefNumbers,
  lookupNumber,
  renumberAllXrefs,
  renumberSectionTableCaptions,
} from "@/utils/xref";
import { xrefText, parseXrefNumber } from "@/extensions/XrefMark";

/** 造一张带图注的图。 */
function fig(figId: string, caption: string): string {
  return `<img src="data:image/png;base64,AAA" alt="x" data-fig-id="${figId}"><p>${caption}</p>`;
}

/** 造一张带表注的表（表注在上方）。 */
function tab(tabId: string, caption: string, withId = true): string {
  const attr = withId ? ` data-tab-id="${tabId}"` : "";
  return `<p>${caption}</p><table${attr}><tbody><tr><td>1</td></tr></tbody></table>`;
}

/** 造一条交叉引用。 */
function xref(kind: "fig" | "tab" | "eq", id: string, text: string): string {
  return `<p>如${text}所示。<span data-xref-kind="${kind}" data-xref-id="${id}">${text}</span></p>`;
}

/** 造一个带 label 的独立公式。 */
function eq(label: string | null, tex = "E=mc^2"): string {
  const tail = label === null ? "" : ` {#${label}}`;
  return `<p>$$${tex}$$${tail}</p>`;
}

describe("xrefText / parseXrefNumber", () => {
  it("图与表用「图 3」「表 2」，式用「式 (5)」", () => {
    expect(xrefText("fig", 3)).toBe("图 3");
    expect(xrefText("tab", 2)).toBe("表 2");
    expect(xrefText("eq", 5)).toBe("式 (5)");
  });

  it("号 <= 0 时渲染成问号，不是「图 0」", () => {
    // 「图 0」看着像个合法编号，会让人以为引用没错
    expect(xrefText("fig", 0)).toBe("图 ?");
    expect(xrefText("eq", 0)).toBe("式 (?)");
  });

  it("从文本里读回编号", () => {
    expect(parseXrefNumber("fig", "图 3")).toBe(3);
    expect(parseXrefNumber("tab", "表 12")).toBe(12);
    expect(parseXrefNumber("eq", "式 (5)")).toBe(5);
  });

  it("读不出时返回 0，不返回 1", () => {
    expect(parseXrefNumber("fig", "图 ?")).toBe(0);
    expect(parseXrefNumber("eq", "式 (?)")).toBe(0);
  });
});

describe("buildXrefNumbers", () => {
  it("图号从图注文本读，不从出现次序猜", () => {
    const numbers = buildXrefNumbers([
      { id: "s1", content: fig("f1", "图 1 · 甲") + fig("f2", "图 2 · 乙") },
    ]);
    expect(lookupNumber(numbers, "fig", "f1")).toBe(1);
    expect(lookupNumber(numbers, "fig", "f2")).toBe(2);
  });

  it("表号从表注读", () => {
    const numbers = buildXrefNumbers([{ id: "s1", content: tab("t1", "表 1 · 甲") }]);
    expect(lookupNumber(numbers, "tab", "t1")).toBe(1);
  });

  it("没有 id 的表不进映射（老内容没有 data-tab-id）", () => {
    const numbers = buildXrefNumbers([
      { id: "s1", content: tab("t1", "表 1 · 甲", false) },
    ]);
    expect(numbers.tab.size).toBe(0);
  });

  it("没有图注的图不进映射", () => {
    // 图注缺失时不该猜一个号 —— 猜错就是引用指到别的图
    const numbers = buildXrefNumbers([
      { id: "s1", content: `<img src="data:image/png;base64,AAA" data-fig-id="f1">` },
    ]);
    expect(numbers.fig.size).toBe(0);
  });

  it("公式号按出现次序算，且跨章连续", () => {
    const numbers = buildXrefNumbers([
      { id: "s1", content: eq("mass") + eq("energy") },
      { id: "s2", content: eq("force") },
    ]);
    expect(lookupNumber(numbers, "eq", "mass")).toBe(1);
    expect(lookupNumber(numbers, "eq", "energy")).toBe(2);
    // 第 2 章第一个公式是第 3 号 —— 不是 1
    expect(lookupNumber(numbers, "eq", "force")).toBe(3);
  });

  it("不带 label 的公式仍占号", () => {
    const numbers = buildXrefNumbers([
      { id: "s1", content: eq(null) + eq("second") },
    ]);
    expect(lookupNumber(numbers, "eq", "second")).toBe(2);
  });

  it("同一张图插两次时指向第一处", () => {
    /* 指向最后一处会让引用跳回文末 —— 读者的阅读顺序是从上往下 */
    const numbers = buildXrefNumbers([
      { id: "s1", content: fig("f1", "图 1 · 甲") },
      { id: "s2", content: fig("f1", "图 7 · 甲") },
    ]);
    expect(lookupNumber(numbers, "fig", "f1")).toBe(1);
  });

  it("查不到、null、空串都返回 0", () => {
    const numbers = buildXrefNumbers([]);
    expect(lookupNumber(numbers, "fig", "nope")).toBe(0);
    expect(lookupNumber(numbers, "fig", null)).toBe(0);
    expect(lookupNumber(numbers, "fig", "")).toBe(0);
  });
});

describe("applyXrefNumbers", () => {
  it("按映射改显示文本", () => {
    const numbers = buildXrefNumbers([
      { id: "s1", content: fig("f1", "图 1 · 甲") + fig("f2", "图 2 · 乙") },
    ]);
    const html = xref("fig", "f2", "图 9");
    const { html: next, changed } = applyXrefNumbers(html, numbers);
    expect(next).toContain(">图 2<");
    expect(changed).toBe(1);
  });

  it("目标不存在时标未解析并显示问号", () => {
    const { html, unresolved } = applyXrefNumbers(xref("fig", "gone", "图 3"), {
      fig: new Map(),
      tab: new Map(),
      eq: new Map(),
    });
    expect(html).toContain("图 ?");
    expect(html).toContain('data-xref-unresolved="1"');
    expect(unresolved).toBe(1);
  });

  it("目标后来补上了，未解析标记要摘掉", () => {
    /* 否则那条引用会一直显示灰底，用户一直以为它是坏的 */
    const broken = `<p><span data-xref-kind="fig" data-xref-id="f1" data-xref-unresolved="1">图 ?</span></p>`;
    const numbers = buildXrefNumbers([
      { id: "s1", content: fig("f1", "图 1 · 甲") },
    ]);
    const { html, changed } = applyXrefNumbers(broken, numbers);
    expect(html).toContain(">图 1<");
    expect(html).not.toContain("data-xref-unresolved");
    /* `changed` 是「改了几处」不是「改了几条」：这一条既改了文本（图 ? → 图 1）
       又摘了标记，所以记 2。调用方只关心 > 0（决定要不要保存），不必对上具体数。 */
    expect(changed).toBeGreaterThan(0);
  });

  it("没变化的章节原样返回（不触碰 HTML 序列化）", () => {
    // 序列化会规范化标签，无变化时不该产出一份「看起来相同但字节不同」的内容
    const stable = xref("fig", "f1", "图 1");
    const numbers = { fig: new Map([["f1", 1]]), tab: new Map(), eq: new Map() };
    const { html, changed } = applyXrefNumbers(stable, numbers);
    expect(changed).toBe(0);
    expect(html).toBe(stable);
  });

  it("没有交叉引用时早退", () => {
    const { changed } = applyXrefNumbers("<p>纯文本</p>", {
      fig: new Map(),
      tab: new Map(),
      eq: new Map(),
    });
    expect(changed).toBe(0);
  });
});

describe("renumberSectionTableCaptions", () => {
  it("表注按章内次序重排", () => {
    const html = tab("t1", "表 5 · 甲") + tab("t2", "表 9 · 乙");
    const { html: next, count } = renumberSectionTableCaptions(html, 1);
    expect(next).toContain("表 1 · 甲");
    expect(next).toContain("表 2 · 乙");
    expect(count).toBe(2);
  });

  it("起始号跨章接续", () => {
    const { html } = renumberSectionTableCaptions(tab("t1", "表 1 · 甲"), 7);
    expect(html).toContain("表 7 · 甲");
  });

  it("空格与全角冒号都能认", () => {
    const { count } = renumberSectionTableCaptions(
      `<p>表1：甲</p><table><tbody><tr><td>1</td></tr></tbody></table>`,
      1,
    );
    expect(count).toBe(1);
  });

  it("表格上方不是表注的段落不动", () => {
    const html = `<p>下面这张表说明了结果。</p><table><tbody><tr><td>1</td></tr></tbody></table>`;
    const { count } = renumberSectionTableCaptions(html, 1);
    expect(count).toBe(0);
  });
});

describe("renumberAllXrefs（端到端：图号变了引用也要变）", () => {
  it("在第 3 图前插一张新图，正文原「图 3」变「图 4」", () => {
    /* 这是方案表要求的那条验证。构造：
     *   第 1 章：图 1、图 2
     *   第 2 章：图 3（原目标），正文写「见图 3」
     * 然后往第 1 章末尾插一张新图 —— 它的图注先写成「图 3」（占位），
     * 重排后它应是图 3、原来的图 3 变图 4，而正文那条引用跟着变图 4。
     */
    const s1 = {
      id: "s1",
      content: fig("f1", "图 1 · 甲") + fig("f2", "图 2 · 乙"),
    };
    // 第 2 章原状态：图 3 + 正文「见图 3」（下面重排后它变成图 4，
    // 断言点在于那条引用有没有跟着走）

    // 用户在第 1 章末尾插了一张新图，图注先写成占位「图 3」
    const s1After = {
      id: "s1",
      content: `${s1.content}${fig("f-new", "图 3 · 新图")}`,
    };

    /* 图注重排在上游（figureCaption.renumberDocumentCaptions）已经做完 ——
       这里只跑 A5 的部分，所以先手工把 f3 的图注改成「图 4」模拟上游结果。
       这样本用例专测「引用有没有跟着走」，不把两套重排混在一起断言。 */
    const s2Renumbered = {
      id: "s2",
      content: fig("f3", "图 4 · 丙") + xref("fig", "f3", "图 3"),
    };

    const { changed } = renumberAllXrefs([s1After, s2Renumbered]);
    const out = changed.get("s2") ?? s2Renumbered.content;
    expect(out).toContain(">图 4<");
    expect(out).not.toContain(">图 3<");
  });

  it("表注与表的引用一起更新", () => {
    const s1 = {
      id: "s1",
      content: tab("t1", "表 9 · 旧号") + xref("tab", "t1", "表 9"),
    };
    const { changed } = renumberAllXrefs([s1]);
    const out = changed.get("s1") ?? s1.content;
    expect(out).toContain("表 1 · 旧号");
    expect(out).toContain(">表 1<");
  });

  it("公式引用按次序更新", () => {
    const s1 = {
      id: "s1",
      content: eq(null) + eq("second") + xref("eq", "second", "式 (9)"),
    };
    const { changed } = renumberAllXrefs([s1]);
    const out = changed.get("s1") ?? s1.content;
    expect(out).toContain("式 (2)");
  });

  it("统计未解析的引用数", () => {
    const s1 = { id: "s1", content: xref("fig", "gone", "图 1") };
    const { unresolved } = renumberAllXrefs([s1]);
    expect(unresolved).toBe(1);
  });

  it("只返回真的变了的章", () => {
    const clean = {
      id: "s1",
      content: tab("t1", "表 1 · 甲") + xref("tab", "t1", "表 1"),
    };
    const { changed } = renumberAllXrefs([clean]);
    expect(changed.size).toBe(0);
  });

  it("跨章：第 2 章的引用能指向第 1 章的表", () => {
    const s1 = { id: "s1", content: tab("t1", "表 1 · 甲") };
    const s2 = { id: "s2", content: `<p>见<span data-xref-kind="tab" data-xref-id="t1">表 ?</span></p>` };
    const { changed, unresolved } = renumberAllXrefs([s1, s2]);
    expect(changed.get("s2")).toContain(">表 1<");
    expect(unresolved).toBe(0);
  });
});
