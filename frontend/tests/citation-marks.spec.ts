/**
 * 正文引用角标切分（B4-6b）。
 *
 * 这个 util 只有一条规则值得守：**它不自己算序号**。
 * 编号来自后端（`citations[].number`），这里只做「文字 → 碎片」的切分与查表。
 * 所以用例集中在切分边界与「未登记键回落到原样」两件事上 ——
 * 编号顺序的用例在后端（`test_review_citation_number.py`），别在这里重造。
 */

import { describe, expect, it } from "vitest";

import {
  buildNumberMap,
  normalizeCitationKey,
  splitCitationMarks,
  splitCitationParagraphs,
} from "@/utils/citationMarks";

const numbers = new Map([
  ["K6", 1],
  ["K2", 2],
  ["K1", 3],
]);

describe("normalizeCitationKey", () => {
  it("小写键归一成大写", () => {
    expect(normalizeCitationKey("k12")).toBe("K12");
    expect(normalizeCitationKey(" K3 ")).toBe("K3");
  });

  it("不是引用键就原样返回", () => {
    expect(normalizeCitationKey("")).toBe("");
    expect(normalizeCitationKey("K")).toBe("K");
    expect(normalizeCitationKey("K12a")).toBe("K12a");
  });
});

describe("splitCitationMarks", () => {
  it("把角标切成独立碎片并带上序号", () => {
    expect(splitCitationMarks("先说一句 [K6]。", numbers)).toEqual([
      { kind: "text", text: "先说一句 " },
      { kind: "cite", key: "K6", number: 1 },
      // 角标后面的句号必须留着 —— 丢了就是「[1]」接下一句，读起来是错的
      { kind: "text", text: "。" },
    ]);
  });

  it("连续角标之间不产生空文字碎片", () => {
    expect(splitCitationMarks("[K2][K1]", numbers)).toEqual([
      { kind: "cite", key: "K2", number: 2 },
      { kind: "cite", key: "K1", number: 3 },
    ]);
  });

  it("夹在句中的角标两侧文字都保留", () => {
    expect(splitCitationMarks("甲[K2]乙", numbers)).toEqual([
      { kind: "text", text: "甲" },
      { kind: "cite", key: "K2", number: 2 },
      { kind: "text", text: "乙" },
    ]);
  });

  it("没有角标时原样一段文字", () => {
    expect(splitCitationMarks("一句没有引用的话。", numbers)).toEqual([
      { kind: "text", text: "一句没有引用的话。" },
    ]);
  });

  it("未登记的键保留 key，number 为 null（界面回落显示 [K9]）", () => {
    expect(splitCitationMarks("编的引用 [K9]", numbers)).toEqual([
      { kind: "text", text: "编的引用 " },
      { kind: "cite", key: "K9", number: null },
    ]);
  });

  it("小写角标按大写键查表", () => {
    expect(splitCitationMarks("小写 [k2]", numbers)).toEqual([
      { kind: "text", text: "小写 " },
      { kind: "cite", key: "K2", number: 2 },
    ]);
  });

  it("方块括号里的其他内容不算角标", () => {
    // 真实正文里会出现「[注]」「[1]」这类非引用括号，只是普通文字
    expect(splitCitationMarks("见 [注] 与 [1]", numbers)).toEqual([
      { kind: "text", text: "见 [注] 与 [1]" },
    ]);
  });

  it("空串得到空数组", () => {
    expect(splitCitationMarks("", numbers)).toEqual([]);
  });
});

describe("splitCitationParagraphs", () => {
  it("按空行分段，段内再切角标", () => {
    const parts = splitCitationParagraphs("第一段 [K6]。\n\n第二段 [K2]。", numbers);
    expect(parts).toHaveLength(2);
    expect(parts[0]).toEqual([
      { kind: "text", text: "第一段 " },
      { kind: "cite", key: "K6", number: 1 },
      { kind: "text", text: "。" },
    ]);
    expect(parts[1][0]).toEqual({ kind: "text", text: "第二段 " });
  });

  it("单换行不分段（同一自然段内的折行）", () => {
    expect(splitCitationParagraphs("上半句\n下半句", numbers)).toHaveLength(1);
  });

  it("连续空行不产生空段落", () => {
    expect(splitCitationParagraphs("甲\n\n\n\n乙", numbers)).toHaveLength(2);
  });

  it("首尾空白与全空白内容", () => {
    expect(splitCitationParagraphs("  \n\n  ", numbers)).toEqual([]);
    expect(splitCitationParagraphs("", numbers)).toEqual([]);
  });
});

describe("buildNumberMap", () => {
  it("只收有编号的条目，并把小写键归一", () => {
    const map = buildNumberMap([
      { key: "k2", number: 1 },
      { key: "K3", number: null },
      { key: "K4" },
      { key: "K5", number: 2 },
    ]);
    expect([...map.entries()]).toEqual([
      ["K2", 1],
      ["K5", 2],
    ]);
  });

  it("没有引用时是空表（正文角标全部回落成 [K…]）", () => {
    expect(buildNumberMap([]).size).toBe(0);
  });
});
