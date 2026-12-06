/**
 * 智能分类（B3-6）的纯逻辑。
 *
 * ## 为什么这些判断值得单测
 *
 * 三处都是「错了不报错、只有真点才看出」：
 *
 * 1. **高亮判定**：如果按「上次点了哪个」记，用户点完分类再改搜索框，
 *    高亮还亮着 —— 界面说「你在看金融分类」而列表已经是全库了；
 * 2. **条件为空不保存**：存一个「全部文献」的分类毫无意义，
 *    而且它与「全部」按钮重复，侧栏会多一条永远不用的项；
 * 3. **条件摘要**：保存对话框要让人一眼确认「我存的是什么」。
 *    摘要漏了星标，用户会以为存的是「金融」而不是「金融 + 星标」。
 */
import { describe, expect, it } from "vitest";

import { describeSavedQuery, isSameQuery, isQueryEmpty } from "@/utils/savedSearch";
import type { SavedSearchQuery } from "@/types/api";

function query(overrides: Partial<SavedSearchQuery> = {}): SavedSearchQuery {
  return {
    q: "",
    tag: "",
    starred: false,
    year: null,
    project_id: "",
    sort: "",
    order: "asc",
    ...overrides,
  };
}

describe("isSameQuery", () => {
  it("完全一样 → true", () => {
    const q = query({ q: "激光", starred: true });
    expect(isSameQuery(q, { ...q })).toBe(true);
  });

  it("只差 star 就 → false（高亮必须跟着掉）", () => {
    expect(isSameQuery(query({ q: "激光" }), query({ q: "激光", starred: true }))).toBe(false);
  });

  it("只差排序也 → false（排序是视图的一部分）", () => {
    expect(isSameQuery(query({ sort: "year" }), query({ sort: "" }))).toBe(false);
  });

  it("全空与全空相等", () => {
    expect(isSameQuery(query(), query())).toBe(true);
  });
});

describe("isQueryEmpty", () => {
  it("全空 → true（不该让它被保存）", () => {
    expect(isQueryEmpty(query())).toBe(true);
  });

  it("只有排序 → 不算空（按年份排也是一种视图）", () => {
    expect(isQueryEmpty(query({ sort: "year" }))).toBe(false);
  });

  it("只有星标 → 不算空", () => {
    expect(isQueryEmpty(query({ starred: true }))).toBe(false);
  });
});

describe("describeSavedQuery", () => {
  it("列出全部生效条件", () => {
    const text = describeSavedQuery(
      query({ q: "激光", tag: "材料科学", starred: true }),
      [],
    );
    expect(text).toContain("激光");
    expect(text).toContain("材料科学");
    expect(text).toContain("星标");
  });

  it("项目名从列表里取（显示名字不是 UUID）", () => {
    const text = describeSavedQuery(query({ project_id: "p1" }), [
      { id: "p1", name: "激光增材制造" } as never,
    ]);
    expect(text).toContain("激光增材制造");
    expect(text).not.toContain("p1");
  });

  it("项目已被删：明确说「已删除」，不显示悬空 UUID", () => {
    const text = describeSavedQuery(query({ project_id: "gone" }), []);
    expect(text).toContain("已删除");
    expect(text).not.toContain("gone");
  });

  it("「未分类」不当作方向名去查表", () => {
    const text = describeSavedQuery(query({ project_id: "none" }), []);
    expect(text).toContain("未分类");
    expect(text).not.toContain("已删除");
  });

  it("无条件时说「全部文献」", () => {
    expect(describeSavedQuery(query(), [])).toBe("全部文献");
  });
});
