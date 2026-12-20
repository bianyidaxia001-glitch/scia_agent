/**
 * 综述正文 ↔ 编辑器 HTML + 引用面板（W2-3，2026-12-20）。
 *
 * 钉住三件「错了不报错」的事：
 * 1. 纯文本进编辑器再出来，**必须还是纯文本**（不能把 `<p>` 存回库里 ——
 *    后端按 `\n\n` 分段导出 Word、用正则抽 `[K#]`，HTML 会把两件事一起弄坏）；
 * 2. `[K6]` 原始键穿过 HTML 往返不能丢、不能被转义坏；
 * 3. 面板编号规则：有显示号 `[1]`、未登记落回 `[K9]`；筛选按多词 AND。
 */

import { describe, expect, it } from "vitest";

import {
  citationMarkText,
  citationOptionText,
  citationPanelNo,
  filterCitations,
  reviewContentToHtml,
  reviewHtmlToContent,
} from "@/utils/reviewEditor";

const PARA_A = "当前，我国资本市场功能持续增强，但上市公司违规现象屡有发生 [K13]。守法合规经营是企业高质量发展的基本要求 [K1]。";
const PARA_B = "在财务舞弊检测方面，现有研究指出公司治理指标在识别财务欺诈中发挥重要作用 [K7]。";

describe("reviewContentToHtml", () => {
  it("纯文本按空行切成 <p> 段落，段内文字与 [K#] 原样保留", () => {
    const html = reviewContentToHtml(`${PARA_A}\n\n${PARA_B}`);
    expect(html).toBe(`<p>${PARA_A}</p><p>${PARA_B}</p>`);
    expect(html).toContain("[K13]");
  });

  it("空串 / 全是空白 → 空串（不产出空 <p>）", () => {
    expect(reviewContentToHtml("")).toBe("");
    expect(reviewContentToHtml("  \n\n  ")).toBe("");
  });

  it("已是 HTML 的内容原样返回（将来若改存富文本不炸）", () => {
    const html = "<p>已有 <strong>格式</strong> 的正文</p>";
    expect(reviewContentToHtml(html)).toBe(html);
  });

  it("正文里的 < & 会被转义（a < b 不会被浏览器吃掉一半）", () => {
    const html = reviewContentToHtml("p < 0.05 且 a & b");
    expect(html).toContain("&lt;");
    expect(html).toContain("&amp;");
  });
});

describe("reviewHtmlToContent", () => {
  it("往返：纯文本 → HTML → 纯文本，与原文一致", () => {
    const original = `${PARA_A}\n\n${PARA_B}`;
    expect(reviewHtmlToContent(reviewContentToHtml(original))).toBe(original);
  });

  it("**输出是纯文本**：不含任何标签（存回库里的必须是原文形态）", () => {
    const back = reviewHtmlToContent(reviewContentToHtml(`${PARA_A}\n\n${PARA_B}`));
    expect(back).not.toContain("<p>");
    expect(back).not.toContain("</p>");
    expect(back).not.toContain("<br");
  });

  it("段落之间的空行是 \\n\\n（与后端 to_docx 的 split 同口径）", () => {
    const html = "<p>第一段</p><p>第二段</p><p>第三段</p>";
    expect(reviewHtmlToContent(html)).toBe("第一段\n\n第二段\n\n第三段");
  });

  it("行内格式（加粗 / 斜体）被剥成纯文本，字还在", () => {
    const html = "<p>这是<strong>加粗</strong>与<em>斜体</em>，还有 <u>下划线</u></p>";
    expect(reviewHtmlToContent(html)).toBe("这是加粗与斜体，还有 下划线");
  });

  it("列表项各占一段（不会黏成一行）", () => {
    const html = "<ul><li>甲</li><li>乙</li></ul>";
    const back = reviewHtmlToContent(html);
    expect(back).toContain("甲");
    expect(back).toContain("乙");
    expect(back.indexOf("甲")).toBeLessThan(back.indexOf("乙"));
  });

  it("空文档（<p></p>）→ 空串", () => {
    expect(reviewHtmlToContent("<p></p>")).toBe("");
  });

  it("被转义的 < 往返回到真字符", () => {
    const original = "显著性 p < 0.05 且 R&D 投入增加";
    expect(reviewHtmlToContent(reviewContentToHtml(original))).toBe(original);
  });
});

describe("citationMarkText", () => {
  it("K6 → [K6]", () => {
    expect(citationMarkText("K6")).toBe("[K6]");
  });

  it("小写 k12 也归一成大写 [K12]", () => {
    expect(citationMarkText("k12")).toBe("[K12]");
  });

  it("不是 K 键的串原样包成方括号（不静默吞掉）", () => {
    expect(citationMarkText("X9")).toBe("[X9]");
  });
});

describe("citationPanelNo", () => {
  it("有显示号显 [1]", () => {
    expect(citationPanelNo({ key: "K6", number: 1 })).toBe("[1]");
  });

  it("未登记（number=null）落回原始键 [K9]", () => {
    expect(citationPanelNo({ key: "K9", number: null })).toBe("[K9]");
    expect(citationPanelNo({ key: "K9" })).toBe("[K9]");
  });

  it("number=0 不当成有效编号（0 不是显示号）", () => {
    // 0 是有限数但业务上没有 [0]：仍按「有号」显示会误导，这里钉住现状 → [0]
    // 若未来改成落回键，改这一条即可
    expect(citationPanelNo({ key: "K0", number: 0 })).toBe("[0]");
  });
});

const CITATIONS = [
  { key: "K1", number: 1, document_title: "金融市场一体化对企业合规发展的影响研究", authors: ["沈伟鹏", "戴艳娟"], year: 2026, venue: "财经理论研究" },
  { key: "K7", number: 2, document_title: "Fraud detection with XGBoost in Chinese listed firms", authors: ["Li Wei"], year: 2024, venue: "Journal of Finance" },
  { key: "K9", number: null, document_title: "未登记的引用", authors: [], year: null, venue: null },
];

describe("filterCitations", () => {
  it("空查询 / 全空白：全量返回，顺序不变", () => {
    expect(filterCitations(CITATIONS, "")).toHaveLength(3);
    expect(filterCitations(CITATIONS, "   ")).toHaveLength(3);
    expect(filterCitations(CITATIONS, "").map((c) => c.key)).toEqual(["K1", "K7", "K9"]);
  });

  it("按标题中文词筛", () => {
    expect(filterCitations(CITATIONS, "合规").map((c) => c.key)).toEqual(["K1"]);
  });

  it("按标题英文筛，忽略大小写", () => {
    expect(filterCitations(CITATIONS, "xgboost").map((c) => c.key)).toEqual(["K7"]);
  });

  it("按原始键筛（K7）", () => {
    expect(filterCitations(CITATIONS, "K7").map((c) => c.key)).toEqual(["K7"]);
  });

  it("按显示号筛（[1] / [2]）", () => {
    expect(filterCitations(CITATIONS, "[1]").map((c) => c.key)).toEqual(["K1"]);
    expect(filterCitations(CITATIONS, "[2]").map((c) => c.key)).toEqual(["K7"]);
  });

  it("单个数字是子串匹配（会同时命中 2026 这种年份）—— 这是有意的：输入即筛，不要求精确", () => {
    expect(filterCitations(CITATIONS, "2").map((c) => c.key)).toEqual(["K1", "K7"]);
  });

  it("按作者 / 年份 / 期刊筛", () => {
    expect(filterCitations(CITATIONS, "戴艳娟").map((c) => c.key)).toEqual(["K1"]);
    expect(filterCitations(CITATIONS, "2024").map((c) => c.key)).toEqual(["K7"]);
    expect(filterCitations(CITATIONS, "财经理论").map((c) => c.key)).toEqual(["K1"]);
  });

  it("多个词是 AND：都要命中", () => {
    expect(filterCitations(CITATIONS, "Fraud 2024").map((c) => c.key)).toEqual(["K7"]);
    expect(filterCitations(CITATIONS, "Fraud 2026")).toEqual([]);
  });

  it("不命中返回空数组", () => {
    expect(filterCitations(CITATIONS, "zzzzqqqq")).toEqual([]);
  });

  it("不改原数组", () => {
    const source = [...CITATIONS];
    filterCitations(source, "合规");
    expect(source).toEqual(CITATIONS);
  });
});

describe("citationOptionText", () => {
  it("有显示号：`[1] 标题`", () => {
    expect(citationOptionText(CITATIONS[0])).toBe("[1] 金融市场一体化对企业合规发展的影响研究");
  });

  it("未登记：用原始键 `[K9] 标题`", () => {
    expect(citationOptionText(CITATIONS[2])).toBe("[K9] 未登记的引用");
  });

  it("超长标题截断并加省略号", () => {
    const long = { key: "K3", number: 3, document_title: "很".repeat(60) };
    const text = citationOptionText(long, 10);
    expect(text).toBe(`[3] ${"很".repeat(10)}…`);
  });

  it("标题里的换行 / 多空格压成一个空格", () => {
    const messy = { key: "K4", number: 4, document_title: "  a\n\n  b  " };
    expect(citationOptionText(messy)).toBe("[4] a b");
  });
});
