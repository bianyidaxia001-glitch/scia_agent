/**
 * 列表排序的纯逻辑（B3-2）。
 *
 * ## 为什么要单测这三个函数
 *
 * 表头排序用 `sortable="custom"`，也就是**前端只负责把事件翻译成查询参数**。
 * 翻译错的话：`ascending` 传成 `asc`（后端认的是 `asc`，这里对）、
 * 三态的 `null` 没处理（残留旧排序）、翻页不归 1（用户以为排序没生效）——
 * 这些都不报错，只是行为不对，而且只有真点表头才看得出来。
 */
import { describe, expect, it } from "vitest";

import { listQueryFrom, sortStateOf } from "@/utils/documentSort";

describe("listQueryFrom", () => {
  it("默认（无排序）不传 sort/order —— 后端走原来的默认顺序", () => {
    const q = listQueryFrom({ sort: "", order: "asc" });
    expect(q.sort).toBeUndefined();
    expect(q.order).toBeUndefined();
  });

  it("有排序时两个参数都给", () => {
    expect(listQueryFrom({ sort: "year", order: "desc" })).toEqual({
      sort: "year",
      order: "desc",
    });
  });

  it("sort 为空但 order=desc 时不传 order（避免后端收到孤立参数）", () => {
    expect(listQueryFrom({ sort: "", order: "desc" })).toEqual({
      sort: undefined,
      order: undefined,
    });
  });
});

describe("sortStateOf（el-table 的 sort-change → 内部状态）", () => {
  it("ascending → order=asc", () => {
    expect(sortStateOf({ prop: "year", order: "ascending" })).toEqual({
      sort: "year",
      order: "asc",
    });
  });

  it("descending → order=desc", () => {
    expect(sortStateOf({ prop: "venue", order: "descending" })).toEqual({
      sort: "venue",
      order: "desc",
    });
  });

  it("第三态（order=null）回到默认顺序，而不是留在上一列的排序上", () => {
    // el-table 的三态是 asc → desc → null。null 时不保留 prop ——
    // 保留的话「取消排序」会变成「按这一列再排一次」，与用户意图相反
    expect(sortStateOf({ prop: "title", order: null })).toEqual({ sort: "", order: "asc" });
  });

  it("prop 为 null 也回默认", () => {
    expect(sortStateOf({ prop: null, order: null })).toEqual({ sort: "", order: "asc" });
  });

  it("未知字段被忽略（后端白名单之外的列将来若加了 sortable）", () => {
    expect(sortStateOf({ prop: "doi", order: "ascending" })).toEqual({ sort: "", order: "asc" });
  });
});

describe("可排序字段与后端白名单一致", () => {
  it("四个字段都能翻译（少一个就有一列表头点了没反应）", () => {
    for (const field of ["created_at", "year", "title", "venue"]) {
      const state = sortStateOf({ prop: field, order: "ascending" });
      expect(state.sort).toBe(field);
    }
  });
});
