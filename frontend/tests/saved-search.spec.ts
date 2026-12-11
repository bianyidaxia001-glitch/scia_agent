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
    has_file: null,
    year: null,
    year_from: null,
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

/* ============================================================
 * C3：把「有全文」「起始年份」也纳入智能分类
 *
 * 这一组的错法是**存了一半**：分类看起来存好了，点回来筛选丢了一项。
 * 不报错、不高亮错，只有对着条件数一遍才发现。所以逐项都测。
 * ============================================================ */

describe("C3 · has_file 参与比较与摘要", () => {
  it("「有全文」与「不筛」不等价", () => {
    expect(isSameQuery(query({ has_file: true }), query())).toBe(false);
  });

  it("「仅摘要」与「不筛」不等价", () => {
    /* 这条最容易写错：`false` 是假值，用 `if (query.has_file)` 判会把
       「仅摘要」当成「没筛」—— 于是侧栏两条不同的分类互相高亮。 */
    expect(isSameQuery(query({ has_file: false }), query())).toBe(false);
  });

  it("「有全文」与「仅摘要」不等价", () => {
    expect(isSameQuery(query({ has_file: true }), query({ has_file: false }))).toBe(false);
  });

  it("老数据缺字段（undefined）等价于「不筛」", () => {
    // 老 query_json 没有这个 key；它不能被读成「仅摘要」
    const legacy = { ...query() } as Partial<SavedSearchQuery>;
    delete legacy.has_file;
    expect(isSameQuery(legacy as SavedSearchQuery, query())).toBe(true);
  });

  it("摘要里「有全文」与「仅摘要」说法不同", () => {
    expect(describeSavedQuery(query({ has_file: true }), [])).toContain("有全文");
    expect(describeSavedQuery(query({ has_file: false }), [])).toContain("仅摘要");
    // 不能都叫「原文」，那样两条分类的摘要一模一样
    expect(describeSavedQuery(query({ has_file: true }), [])).not.toBe(
      describeSavedQuery(query({ has_file: false }), []),
    );
  });
});

describe("C3 · year_from 参与比较与摘要", () => {
  it("起始年份不同就不等价", () => {
    expect(isSameQuery(query({ year_from: 2024 }), query({ year_from: 2022 }))).toBe(false);
    expect(isSameQuery(query({ year_from: 2024 }), query())).toBe(false);
  });

  it("摘要写「2024 年及以后」而不是「2024 年」", () => {
    /* 「2024 年」会被读成「正好 2024 年」，与实际筛选（≥2024）不符 ——
       用户会以为分类只筛了一年，进而不信任它。 */
    const text = describeSavedQuery(query({ year_from: 2024 }), []);
    expect(text).toContain("2024");
    expect(text).toContain("及以后");
  });

  it("旧字段 year 仍能描述（老数据可读）", () => {
    const text = describeSavedQuery(query({ year: 2019 }), []);
    expect(text).toContain("2019");
    expect(text).not.toContain("及以后");
  });
});

describe("C3 · isQueryEmpty 认得新字段", () => {
  it("只有「有全文」也不算空（要允许存）", () => {
    expect(isQueryEmpty(query({ has_file: true }))).toBe(false);
  });

  it("只有「起始年份」也不算空", () => {
    expect(isQueryEmpty(query({ year_from: 2024 }))).toBe(false);
  });

  it("「仅摘要」不是空条件", () => {
    // 若写成 `!query.has_file`，「仅摘要」会被判成空 → 用户存不上，且提示「没筛什么」
    expect(isQueryEmpty(query({ has_file: false }))).toBe(false);
  });
});

describe("C3 · 验证口径：三条件组合的摘要", () => {
  it("「2024 及以后 + 有全文 + 星标」三项都在摘要里", () => {
    const text = describeSavedQuery(
      query({ year_from: 2024, has_file: true, starred: true }),
      [],
    );
    expect(text).toContain("2024 年及以后");
    expect(text).toContain("有全文");
    expect(text).toContain("星标");
  });
});
