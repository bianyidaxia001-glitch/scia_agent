/**
 * 综述整篇编辑的草稿操作（B4-7）。
 *
 * 三条都是「看起来对、其实错了」的写法，且错了不报错：
 * 年份留空写成 0 年、移动一节错位一格、判改动把本地字段也算进去。
 */

import { describe, expect, it } from "vitest";

import { draftSignature, moveItem, parseTimelineYear } from "@/utils/reviewDraft";

describe("parseTimelineYear", () => {
  it("正常年份", () => {
    expect(parseTimelineYear("2021")).toBe(2021);
    expect(parseTimelineYear(" 2019 ")).toBe(2019);
    expect(parseTimelineYear(2018)).toBe(2018);
  });

  it("**空串不能变成 0 年**", () => {
    // Number("") === 0 —— 用 Number 直接转会把「留空」写成 0，时间线排序全乱
    expect(parseTimelineYear("")).toBeNull();
    expect(parseTimelineYear("   ")).toBeNull();
    expect(parseTimelineYear(null)).toBeNull();
  });

  it("非数字与全零都归到 null", () => {
    expect(parseTimelineYear("待定")).toBeNull();
    expect(parseTimelineYear("0")).toBeNull();
    expect(parseTimelineYear("0000")).toBeNull();
  });

  it("带杂字符时取数字部分（粘贴「2020年」是常见操作）", () => {
    expect(parseTimelineYear("2020年")).toBe(2020);
    expect(parseTimelineYear("约 2017")).toBe(2017);
  });
});

describe("moveItem", () => {
  const items = ["a", "b", "c", "d"];

  it("向下移一格", () => {
    expect(moveItem(items, 1, 2)).toEqual(["a", "c", "b", "d"]);
  });

  it("向上移一格", () => {
    expect(moveItem(items, 2, 1)).toEqual(["a", "c", "b", "d"]);
  });

  it("移到首尾", () => {
    expect(moveItem(items, 3, 0)).toEqual(["d", "a", "b", "c"]);
    expect(moveItem(items, 0, 3)).toEqual(["b", "c", "d", "a"]);
  });

  it("**不改原数组**（草稿要能对比改动）", () => {
    const source = [...items];
    moveItem(source, 0, 3);
    expect(source).toEqual(items);
  });

  it("越界与同位置原样返回", () => {
    expect(moveItem(items, 0, 0)).toEqual(items);
    expect(moveItem(items, -1, 2)).toEqual(items);
    expect(moveItem(items, 9, 2)).toEqual(items);
    expect(moveItem(items, 1, 9)).toEqual(items);
  });
});

describe("draftSignature", () => {
  const base = {
    title: "标题",
    sections: [
      { heading: "一", content: "正文一" },
      { heading: "二", content: "正文二" },
    ],
    gaps: ["空白一"],
    timeline: [{ year: 2020, event: "起步" }],
  };

  it("同样内容签名相同", () => {
    expect(draftSignature({ ...base })).toBe(draftSignature({ ...structuredClone(base) }));
  });

  it("首尾空白不算改动（否则点取消会被多问一次）", () => {
    expect(
      draftSignature({ ...base, title: " 标题 ", sections: [{ heading: " 一 ", content: "正文一 " }, base.sections[1]] }),
    ).toBe(draftSignature(base));
  });

  it("空白的研究空白条目不进签名", () => {
    expect(draftSignature({ ...base, gaps: ["空白一", "   ", ""] })).toBe(draftSignature(base));
  });

  it("事件为空的时间线条目不进签名", () => {
    expect(
      draftSignature({ ...base, timeline: [{ year: 2020, event: "起步" }, { year: 1999, event: "  " }] }),
    ).toBe(draftSignature(base));
  });

  it("**本地字段（uid / trace）不影响签名**", () => {
    // 编辑态的草稿带 uid、trace，但这两个不提交。算进签名的话，
    // 一进编辑态就显示「有改动」，保存按钮永远亮着
    const withLocal = {
      title: base.title,
      sections: base.sections.map((item, index) => ({ ...item, uid: index + 1, trace: ["第 1 行"] })),
      gaps: base.gaps,
      timeline: base.timeline,
    };
    expect(draftSignature(withLocal)).toBe(draftSignature(base));
  });

  it("真的改了正文就不同", () => {
    expect(
      draftSignature({ ...base, sections: [{ heading: "一", content: "改过" }, base.sections[1]] }),
    ).not.toBe(draftSignature(base));
  });

  it("加了节 / 删了节都不同", () => {
    expect(
      draftSignature({ ...base, sections: [...base.sections, { heading: "三", content: "新" }] }),
    ).not.toBe(draftSignature(base));
    expect(draftSignature({ ...base, sections: [base.sections[0]] })).not.toBe(draftSignature(base));
  });

  it("节重排后不同（顺序是内容的一部分）", () => {
    expect(
      draftSignature({ ...base, sections: [base.sections[1], base.sections[0]] }),
    ).not.toBe(draftSignature(base));
  });
});
