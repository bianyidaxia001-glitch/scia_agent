import { describe, expect, it } from "vitest";

import {
  HIT_ROW_H,
  MAX_IMPORT_BATCH,
  deselectMany,
  hitPageSizeFor,
  isSelectable,
  lastPageOf,
  planBatch,
  resolvedIds,
  selectableIds,
  selectMany,
  summarizePage,
  toggleHit,
} from "@/utils/hit-selection";
import type { SearchHit } from "@/types/api";

/**
 * 检索命中批量勾选（C12）。
 *
 * 验收要求是「勾选 10 条能一次导入」。旧实现用 `@selection-change` 接表格的瞬时
 * 选中行，翻页/刷新即清空，而单页正好 20 条、一次检索 50 条命中，凑 10 条必须
 * 翻页 —— 所以这条验收在旧代码下走不通。这里的用例就是钉住新口径：
 * 集合跨页保留、只收可选的、超上限提前拦。
 */

function hit(id: string, libraryDuplicate = false, state: SearchHit["state"] = "new"): SearchHit {
  return {
    id,
    run_id: "run-1",
    group_id: "group-1",
    source: "crossref",
    external_id: `ext-${id}`,
    doi: null,
    title: `标题 ${id}`,
    authors: ["作者"],
    year: 2025,
    venue: null,
    abstract: null,
    url: null,
    relevance_score: 0.8,
    score_reason: null,
    library_duplicate: libraryDuplicate,
    state,
    document_id: null,
    created_at: "2026-11-11T10:00:00Z",
  };
}

/** 第 1 页 20 条，全部可选。 */
const PAGE_1 = Array.from({ length: 20 }, (_, i) => hit(`p1-${i}`));

describe("isSelectable", () => {
  it("库中已存在（library_duplicate）的命中不可勾", () => {
    expect(isSelectable(hit("a", true))).toBe(false);
  });

  it("未入库的命中可勾", () => {
    expect(isSelectable(hit("a", false))).toBe(true);
  });

  it("手工导入过的命中（state=imported）仍可勾 —— 判据只看 library_duplicate", () => {
    // 语义解释：state=imported 表示「这条已经被导入过一次」，
    // 但去重的根因是 library_duplicate，两者在检索时刻是同一件事。
    // 这条用例防止有人误把 state 也加进判据、导致两处口径打架。
    expect(isSelectable(hit("a", false, "imported"))).toBe(true);
  });
});

describe("toggleHit", () => {
  it("勾上再点一次取消", () => {
    const one = toggleHit(new Set(), hit("a"));
    expect([...one]).toEqual(["a"]);
    const two = toggleHit(one, hit("a"));
    expect([...two]).toEqual([]);
  });

  it("返回新集合，不改原集合（Vue 靠换引用触发更新）", () => {
    const original = new Set<string>();
    const next = toggleHit(original, hit("a"));
    expect(original.size).toBe(0);
    expect(next.size).toBe(1);
    expect(next).not.toBe(original);
  });

  it("对不可选的命中调用 toggle 只会把它剔掉，不会加进来", () => {
    const selected = new Set(["dup"]);
    const next = toggleHit(selected, hit("dup", true));
    expect(next.has("dup")).toBe(false);
  });
});

describe("跨页累积（C12 的核心）", () => {
  it("勾第 1 页 20 条后，集合里是 20 条", () => {
    const selected = selectMany(new Set(), selectableIds(PAGE_1));
    expect(selected.size).toBe(20);
  });

  it("验收动作：不翻页也能凑满 10 条并一次提交", () => {
    let selected = new Set<string>();
    for (const item of PAGE_1.slice(0, 10)) {
      selected = toggleHit(selected, item);
    }
    const plan = planBatch(selected);
    expect(plan.ids).toHaveLength(10);
    expect(plan.overflow).toBe(false);
  });

  it("翻页场景：第 1 页勾 8 条，第 2 页再勾 4 条，集合是 12 条且都保留", () => {
    const page2 = Array.from({ length: 20 }, (_, i) => hit(`p2-${i}`));
    let selected = new Set<string>();
    for (const item of PAGE_1.slice(0, 8)) {
      selected = toggleHit(selected, item);
    }
    for (const item of page2.slice(0, 4)) {
      selected = toggleHit(selected, item);
    }
    expect(selected.size).toBe(12);
    expect(selected.has("p1-0")).toBe(true);
    expect(selected.has("p2-3")).toBe(true);
  });

  it("刷新后回灌：集合里不在本页的 id 不受影响（selectMany 只增不减）", () => {
    const selected = selectMany(new Set(["p1-0", "p1-1"]), selectableIds(PAGE_1));
    expect(selected.size).toBe(20);
    expect(selected.has("p1-0")).toBe(true);
  });

  it("重复 selectMany 是幂等的", () => {
    const once = selectMany(new Set(), selectableIds(PAGE_1));
    const twice = selectMany(once, selectableIds(PAGE_1));
    expect(twice.size).toBe(once.size);
  });
});

describe("selectableIds 与不可选行的过滤", () => {
  it("把 library_duplicate 的命中排除在本页全选之外", () => {
    const page = [hit("a"), hit("b", true), hit("c")];
    expect(selectableIds(page)).toEqual(["a", "c"]);
  });

  it("全选本页不会把库中已有的条目算进「已选」", () => {
    const page = [hit("a"), hit("b", true), hit("c")];
    const selected = selectMany(new Set(), selectableIds(page));
    expect(selected.size).toBe(2);
    expect(selected.has("b")).toBe(false);
  });
});

describe("summarizePage", () => {
  it("一条没勾时表头不是半选", () => {
    const state = summarizePage(PAGE_1, new Set());
    expect(state.selectedOnPage).toBe(0);
    expect(state.allSelected).toBe(false);
    expect(state.headerIndeterminate).toBe(false);
    expect(state.missing).toBe(20);
  });

  it("勾了 1 条到 19 条时表头半选", () => {
    const selected = new Set(selectableIds(PAGE_1).slice(0, 3));
    const state = summarizePage(PAGE_1, selected);
    expect(state.selectedOnPage).toBe(3);
    expect(state.headerIndeterminate).toBe(true);
    expect(state.allSelected).toBe(false);
    expect(state.missing).toBe(17);
  });

  it("全部勾中时表头全选且不半选", () => {
    const selected = new Set(selectableIds(PAGE_1));
    const state = summarizePage(PAGE_1, selected);
    expect(state.allSelected).toBe(true);
    expect(state.headerIndeterminate).toBe(false);
    expect(state.missing).toBe(0);
  });

  it("页面上没有可选行时不显示「已全选」（避免空表出现勾选态）", () => {
    const page = [hit("a", true), hit("b", true)];
    const state = summarizePage(page, new Set());
    expect(state.selectableCount).toBe(0);
    expect(state.allSelected).toBe(false);
    expect(state.headerIndeterminate).toBe(false);
  });

  it("只统计本页的已选数，不把其他页的算进来", () => {
    const selected = new Set(["p1-0", "p2-0", "p2-1"]);
    const state = summarizePage(PAGE_1, selected);
    expect(state.selectedOnPage).toBe(1);
    expect(state.missing).toBe(19);
  });
});

describe("planBatch", () => {
  it("空集合时 ids 为空（调用点据此禁用按钮，不发空请求）", () => {
    const plan = planBatch(new Set());
    expect(plan.ids).toEqual([]);
    expect(plan.overflow).toBe(false);
  });

  it("正好 100 条不超限", () => {
    const ids = Array.from({ length: MAX_IMPORT_BATCH }, (_, i) => `h-${i}`);
    expect(planBatch(new Set(ids)).overflow).toBe(false);
  });

  it("101 条超限，调用点应拦在前端而不是让后端 422", () => {
    const ids = Array.from({ length: MAX_IMPORT_BATCH + 1 }, (_, i) => `h-${i}`);
    const plan = planBatch(new Set(ids));
    expect(plan.overflow).toBe(true);
    expect(plan.limit).toBe(MAX_IMPORT_BATCH);
    expect(plan.ids).toHaveLength(MAX_IMPORT_BATCH + 1);
  });

  it("保持集合的迭代顺序，便于日志复盘", () => {
    const plan = planBatch(new Set(["c", "a", "b"]));
    expect(plan.ids).toEqual(["c", "a", "b"]);
  });
});

describe("resolvedIds", () => {
  it("从 skipped 里取回已处理的 hit id（created 里是 Document，id 不可比）", () => {
    const result = {
      created: [{ id: "doc-1" }],
      skipped: [{ id: "hit-9" }],
    };
    expect(resolvedIds(result)).toEqual(["hit-9"]);
  });

  it("全部成功时返回空数组，保留未成功的勾选不清", () => {
    expect(resolvedIds({ created: [{ id: "doc-1" }, { id: "doc-2" }], skipped: [] })).toEqual([]);
  });
});

describe("deselectMany", () => {
  it("导入成功后把已处理的 id 从集合里清掉，其余保留", () => {
    const selected = new Set(["a", "b", "c"]);
    const next = deselectMany(selected, ["a"]);
    expect([...next]).toEqual(["b", "c"]);
    expect([...selected]).toEqual(["a", "b", "c"]);
  });

  it("清理不存在的 id 不报错", () => {
    expect([...deselectMany(new Set(["a"]), ["zzz"])]).toEqual(["a"]);
  });
});

describe("命中列表分页（P4-㉔）", () => {
  /**
   * 这一组钉的是"数据可达"：原来 page_size=100 写死、page 写死 1、
   * 分页条只有 layout="total"（只显示「共 N 条」、不渲染翻页控件），
   * 于是第 101 条起用户永远拿不到。不是样式问题，是数据丢失。
   */

  it("每页条数按视口高度分档：900 高给 4 条、800 高给 2 条", () => {
    expect(hitPageSizeFor(900)).toBe(4);
    expect(hitPageSizeFor(1080)).toBe(4);
    expect(hitPageSizeFor(800)).toBe(2);
    expect(hitPageSizeFor(720)).toBe(2);
  });

  it("分档必须让表格装进实测可用高度（B 档不许内层滚动）", () => {
    // DOM 实测（标题锁单行后行高恒定 48px）：
    //   1440×900 表格体 224px；1280×800 表格体 124px
    const need = (rows: number) => rows * HIT_ROW_H;
    expect(need(hitPageSizeFor(900))).toBeLessThanOrEqual(224);
    expect(need(hitPageSizeFor(800))).toBeLessThanOrEqual(124);
    // 反证计划表的 5 条：1440 也装不下（5×48=240 > 224），会立刻出现内层滚动条
    expect(need(5)).toBeGreaterThan(224);
    // 也反证 3 条在 1280 装不下（3×48=144 > 124）
    expect(need(3)).toBeGreaterThan(124);
  });

  it("120 条命中按 4 条一页是 30 页，且能翻到第 30 页", () => {
    expect(lastPageOf(120, 4)).toBe(30);
  });

  it("总页数至少为 1，0 条结果时不会出现 0/0", () => {
    expect(lastPageOf(0, 4)).toBe(1);
    expect(lastPageOf(1, 4)).toBe(1);
    expect(lastPageOf(4, 4)).toBe(1);
    expect(lastPageOf(5, 4)).toBe(2);
  });

  it("pageSize 非法时兜底为 1 页，不产生 Infinity/NaN", () => {
    expect(lastPageOf(10, 0)).toBe(1);
    expect(lastPageOf(10, -1)).toBe(1);
  });

  it("第 101 条在按 4 条分页时属于第 26 页，可被翻到", () => {
    // 第 n 条所在页 = ceil(n / pageSize)
    const pageOf = (n: number, size: number) => Math.ceil(n / size);
    expect(pageOf(101, 4)).toBe(26);
    expect(pageOf(101, 4)).toBeLessThanOrEqual(lastPageOf(347, 4));
  });
});
