import { describe, expect, it } from "vitest";

import { normalizeTopics } from "@/utils/topics";

/**
 * 多方向生成的输入清洗（C10）。
 *
 * 为什么这几条值得单独测：`el-select` 的 `allow-create` 允许用户连按回车
 * 造出空项与重复项，而每个方向背后都是一次「检索 + 大模型」的真实开销。
 * 清洗漏掉，就是白烧 token；清洗把合法的短方向误杀，用户会以为按钮坏了。
 */

describe("normalizeTopics", () => {
  it("去掉空项与过短项", () => {
    expect(normalizeTopics(["  ", "a", "增材制造"])).toEqual(["增材制造"]);
  });

  it("去重保序", () => {
    expect(normalizeTopics(["A方向", "B方向", "A方向"])).toEqual(["A方向", "B方向"]);
  });

  it("全部非法时返回空数组", () => {
    expect(normalizeTopics([" ", "x"])).toEqual([]);
  });

  it("去掉首尾空白后比较，同一方向的带空格变体被合并", () => {
    expect(normalizeTopics(["  增材制造  ", "增材制造"])).toEqual(["增材制造"]);
  });

  it("两个字的边界值保留", () => {
    expect(normalizeTopics(["制造", "机器人"])).toEqual(["制造", "机器人"]);
  });

  it("原地不动地保留顺序，不排序", () => {
    // 用户先输入的方向应当第一个生成、第一个被打开，排序会打乱这个预期
    expect(normalizeTopics(["Z方向", "A方向", "M方向"])).toEqual(["Z方向", "A方向", "M方向"]);
  });

  it("空输入不抛错", () => {
    expect(normalizeTopics([])).toEqual([]);
  });
});
