/**
 * 大纲统计口径（B3）的单测。
 *
 * 三条都在守「同一个数字不要有两个算法」：
 * 字数走纯文本、引用只数标记、完成只能人标。
 * 每一条配一个反向用例 —— 只写正向的话，把判据改坏也测不出来。
 */

import { describe, expect, it } from "vitest";

import {
  buildSectionStat,
  countCitationMarks,
  hasLegacyCitationText,
  plainCharCount,
  SECTION_STATUS_LABELS,
  sectionStatusOf,
} from "@/utils/sectionStats";

describe("plainCharCount", () => {
  it("不把 HTML 标签算进字数", () => {
    // `<p></p>` 是 7 个字符、0 个字。用 content.length 会显示「7 字」。
    expect(plainCharCount("<p></p>")).toBe(0);
    expect(plainCharCount("<p>abc</p>")).toBe(3);
  });

  it("段落之间算换行（与后端 plain_chars 同口径）", () => {
    const chars = plainCharCount("<p>a</p><p>b</p>");
    // 后端 html_to_plain 产出 "a\n\nb"，长度 4
    expect(chars).toBe(4);
  });

  it("空值不抛错", () => {
    expect(plainCharCount("")).toBe(0);
    expect(plainCharCount(null)).toBe(0);
    expect(plainCharCount(undefined)).toBe(0);
  });

  it("实体解码后再计字（&amp; 算 1 个字，不是 5 个）", () => {
    expect(plainCharCount("<p>a&amp;b</p>")).toBe(3);
  });
});

describe("countCitationMarks", () => {
  it("只数 data-cite-id，不数纯文本 [n]", () => {
    const html =
      '<p>文献 [1] 指出<span data-cite-id="doc-a">[2]</span>这是标记</p>';
    expect(countCitationMarks(html)).toBe(1);
    // 反向确认：正则会把 [1] 也算上，所以这条断言能区分两种实现
    expect((html.match(/\[\d+\]/g) ?? []).length).toBe(2);
  });

  it("未解析的引用（空 data-cite-id）也算一处", () => {
    expect(
      countCitationMarks('<p><span data-cite-id="" data-cite-unresolved="1">[3]</span></p>'),
    ).toBe(1);
  });

  it("多处标记全部计入", () => {
    const html =
      '<p><span data-cite-id="a">[1]</span><span data-cite-id="b">[2]</span></p>';
    expect(countCitationMarks(html)).toBe(2);
  });

  it("没有标记是 0，不是 NaN", () => {
    expect(countCitationMarks("<p>纯文本</p>")).toBe(0);
    expect(countCitationMarks("")).toBe(0);
    expect(countCitationMarks(null)).toBe(0);
  });
});

describe("hasLegacyCitationText", () => {
  it("只有纯文本 [n] 时返回 true（界面要提示「不计入」）", () => {
    expect(hasLegacyCitationText("<p>文献 [1] 说</p>", 0)).toBe(true);
  });

  it("已有标记时不返回 true —— 否则提示是错的", () => {
    const html = '<p>[1] 与 <span data-cite-id="a">[2]</span></p>';
    expect(hasLegacyCitationText(html, 2)).toBe(false);
  });

  it("连 [n] 都没有时返回 false", () => {
    expect(hasLegacyCitationText("<p>没有引用</p>", 0)).toBe(false);
  });
});

describe("sectionStatusOf", () => {
  it("0 字且未标记 → 空", () => {
    expect(sectionStatusOf(0, false)).toBe("empty");
  });

  it("有字未标记 → 草稿", () => {
    expect(sectionStatusOf(1200, false)).toBe("draft");
  });

  it("标记完成 → 完成（即使 0 字也一样）", () => {
    // 允许：作者可能故意把一章留空并标完成（例如本章不适用）
    expect(sectionStatusOf(0, true)).toBe("complete");
    expect(sectionStatusOf(900, true)).toBe("complete");
  });

  it("三种状态都有中文标签，没有漏的", () => {
    expect(SECTION_STATUS_LABELS.empty).toBe("空");
    expect(SECTION_STATUS_LABELS.draft).toBe("草稿");
    expect(SECTION_STATUS_LABELS.complete).toBe("完成");
  });
});

describe("buildSectionStat", () => {
  it("一次算出四项，且互相一致", () => {
    const stat = buildSectionStat(
      '<p>正文<span data-cite-id="x">[1]</span></p>',
      false,
    );
    expect(stat.chars).toBeGreaterThan(0);
    expect(stat.cites).toBe(1);
    expect(stat.status).toBe("draft");
    expect(stat.legacyCitations).toBe(false);
  });

  it("空章节四项全是初值", () => {
    expect(buildSectionStat("", false)).toEqual({
      chars: 0,
      cites: 0,
      status: "empty",
      legacyCitations: false,
    });
  });
});
