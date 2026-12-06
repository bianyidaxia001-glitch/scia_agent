import { describe, expect, it } from "vitest";

import {
  collectMarkOrder,
  describeRenumber,
  needsRenumber,
} from "@/utils/citationNumber";

/**
 * 引用编号的连续性判定（B4-12）。
 *
 * 这一层的错法全是**静默**的：判错了不报错，编号只是静静地不连续，
 * 而验收的人要逐条数过去才能发现。所以重点在边界：
 * `[2][1][3]`（顺序错但集合没问题）、越界标记、重复标记。
 */

describe("collectMarkOrder", () => {
  it("按章内出现顺序收集，重复不占位", () => {
    // 后端规则第 4 条：同一旧编号重复出现不占新号
    const state = collectMarkOrder(["见[2]，又见[1]，再见[2]"], 3);
    expect(state.order).toEqual([2, 1]);
    expect(state.dangling).toEqual([]);
  });

  it("跨章顺序按传入顺序（调用方负责按 order_index 排）", () => {
    const state = collectMarkOrder(["[3]", "[1]", "[2]"], 3);
    expect(state.order).toEqual([3, 1, 2]);
  });

  it("超出池大小的编号进 dangling，不进 order", () => {
    // 手打的 [99] 或删文献后的残标：不能参与重排，否则会被编进序列
    const state = collectMarkOrder(["见[1]与[99]"], 3);
    expect(state.order).toEqual([1]);
    expect(state.dangling).toEqual([99]);
  });

  it("0 与负数也算 dangling", () => {
    const state = collectMarkOrder(["[0] 和 [1]"], 2);
    expect(state.order).toEqual([1]);
    expect(state.dangling).toEqual([0]);
  });

  it("空正文不产生标记", () => {
    expect(collectMarkOrder(["", "   "], 3)).toEqual({ order: [], dangling: [] });
  });

  it("正文里的方括号数学写法不会被误判成标记", () => {
    // `[a, b]` 区间、`x[i]` 数组下标都不是引用标记（只认纯数字）
    const state = collectMarkOrder(["区间 [a, b] 与矩阵 x[i] 都算正文"], 3);
    expect(state.order).toEqual([]);
    expect(state.dangling).toEqual([]);
  });

  it("连续调用两次结果一致（正则不能记住 lastIndex）", () => {
    // `MARK_RE` 带 `g` 标志，复用实例会让第二次从上次位置开始扫 ——
    // 表现为「只统计到后半段」，而且第一次是对的，很难复现
    const contents = ["[1] 甲 [2] 乙 [3] 丙"];
    const first = collectMarkOrder(contents, 3);
    const second = collectMarkOrder(contents, 3);
    expect(second).toEqual(first);
    expect(second.order).toEqual([1, 2, 3]);
  });

  it("一段里多个标记按字符偏移升序", () => {
    const state = collectMarkOrder(["[3][1][2]"], 3);
    expect(state.order).toEqual([3, 1, 2]);
  });
});

describe("needsRenumber", () => {
  it("首现序列是 1..N 时不需要重排", () => {
    const state = collectMarkOrder(["[1] 甲 [2] 乙 [3] 丙"], 3);
    expect(needsRenumber(state)).toBe(false);
  });

  it("顺序错但集合对，仍需要重排", () => {
    // 这是本函数存在的核心理由：集合判据 {1,2,3} 会漏掉它。
    // 读者看到的第一个引用是「文献 2」，违反「按出现顺序编号」
    const state = collectMarkOrder(["[2] 甲 [1] 乙 [3] 丙"], 3);
    expect(state.order).toEqual([2, 1, 3]);
    expect(needsRenumber(state)).toBe(true);
  });

  it("删掉一段后中间空号，需要重排", () => {
    // B4-12 交付标准里「删除段落后编号重排」就是这个形状
    const state = collectMarkOrder(["[1] 甲 [2] 乙 [4] 丙"], 4);
    expect(needsRenumber(state)).toBe(true);
  });

  it("首个引用不是 1，需要重排", () => {
    expect(needsRenumber(collectMarkOrder(["[2] 只有这一条"], 3))).toBe(true);
  });

  it("有 dangling 时**不**重排", () => {
    // 编号体系已经不可信，强行重排会把残留标记也编进序列
    const state = collectMarkOrder(["[1] 甲 [99] 残标"], 3);
    expect(state.dangling).toEqual([99]);
    expect(needsRenumber(state)).toBe(false);
  });

  it("没有引用时不需要重排", () => {
    expect(needsRenumber(collectMarkOrder(["纯正文，没有标记"], 3))).toBe(false);
  });

  it("只引用了一篇且是 [1]，不需要重排", () => {
    expect(needsRenumber(collectMarkOrder(["[1] 甲 [1] 又引一次"], 3))).toBe(false);
  });

  it("池里还有未引用的文献不影响判断", () => {
    // orphans（池里有、正文没引）不是「不连续」，不该触发重排 ——
    // 用户可能先攒池再逐篇引用
    const state = collectMarkOrder(["[1] 甲 [2] 乙"], 5);
    expect(needsRenumber(state)).toBe(false);
  });
});

describe("describeRenumber", () => {
  it("只列真的会变的编号", () => {
    // order=[2,1] → 2→1、1→2
    expect(describeRenumber(collectMarkOrder(["[2] 甲 [1] 乙"], 2))).toBe("2 → 1、1 → 2");
  });

  it("不需要变时返回空串", () => {
    expect(describeRenumber(collectMarkOrder(["[1] 甲 [2] 乙"], 2))).toBe("");
  });

  it("空号会被说明", () => {
    // order=[1,2,4] → 4→3
    expect(describeRenumber(collectMarkOrder(["[1][2][4]"], 4))).toBe("4 → 3");
  });
});
