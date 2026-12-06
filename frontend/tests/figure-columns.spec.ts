/**
 * 6 列数据模型（B5-5）与列角色（B5-6）。
 *
 * ## 4 列以上最容易错的两处
 *
 * 1. **旧数据缺 `d/e/f`**：`row[key]` 是 `number | null | undefined`，
 *    `undefined` 混进计算就是 `NaN`，而 **ECharts 遇到 NaN 静默跳过那个点** ——
 *    图上少一根柱子，不报错。
 * 2. **表头与数据列错位**：表头跟 series、数据列跟写死的 6 个槽位，
 *    3 个系列时就是「3 个表头对着 6 列输入框」，用户不知道后三列填什么。
 */

import { describe, expect, it } from "vitest";

import { KINDS, isCiKind } from "@/constants/figure";
import { ROW_KEYS, cellValue, normalizeRow, type RowLike } from "@/utils/figureEdit";
import { resolveRoles, roleOf } from "@/types/figure";

describe("槽位（B5-5）", () => {
  it("6 个槽位且顺序固定（合并只允许相邻列，顺序变了旧快照会拆错）", () => {
    expect(ROW_KEYS).toEqual(["a", "b", "c", "d", "e", "f"]);
  });

  it("旧数据只有 a/b/c 时，d/e/f 读成 null 而不是 undefined", () => {
    const legacy: RowLike = { category: "甲", a: 1, b: 2, c: 3 };
    expect(cellValue(legacy, "d")).toBeNull();
    expect(cellValue(legacy, "e")).toBeNull();
    expect(cellValue(legacy, "f")).toBeNull();
  });

  it("normalizeRow 把旧行补齐到 6 列", () => {
    const row = normalizeRow({ category: "甲", a: 1, b: null, c: 3 });
    expect(row).toEqual({ category: "甲", a: 1, b: null, c: 3, d: null, e: null, f: null });
  });

  it("已经是 6 列的行 normalize 后不变", () => {
    const row: RowLike = { category: "甲", a: 1, b: 2, c: 3, d: 4, e: 5, f: 6 };
    expect(normalizeRow(row)).toEqual(row);
  });

  it("6 列都能读出来", () => {
    const row: RowLike = { category: "甲", a: 1, b: 2, c: 3, d: 4, e: 5, f: 6 };
    expect(ROW_KEYS.map((key) => cellValue(row, key))).toEqual([1, 2, 3, 4, 5, 6]);
  });
});

describe("列角色（B5-6）", () => {
  it("没写 role 就是 y（旧数据全走这条路）", () => {
    expect(roleOf({ name: "甲", show: true })).toBe("y");
    expect(roleOf({ name: "甲", show: true, role: undefined })).toBe("y");
  });

  it("写了就用写的那个", () => {
    expect(roleOf({ name: "误差", show: true, role: "yerr" })).toBe("yerr");
    expect(roleOf({ name: "样本量", show: true, role: "size" })).toBe("size");
  });

  it("**旧 3 列在系数图上自动映射成 y / yerr / yerr**", () => {
    // 旧数据没有 role，但 coef / event 图一直把第 2、3 列当上下界用（CI_KINDS）。
    // 迁移必须保留这个行为，否则老用户的图会一夜之间变成三条独立折线。
    const legacy = [
      { name: "估计值", show: true },
      { name: "95% 置信下界", show: true },
      { name: "95% 置信上界", show: true },
    ];
    expect(resolveRoles("coef", legacy)).toEqual(["y", "yerr", "yerr"]);
    expect(resolveRoles("event", legacy)).toEqual(["y", "yerr", "yerr"]);
  });

  it("旧 3 列在柱状图上仍是三条 y", () => {
    const legacy = [
      { name: "本实验", show: true },
      { name: "文献最高", show: true },
      { name: "系列 3", show: false },
    ];
    expect(resolveRoles("bar", legacy)).toEqual(["y", "y", "y"]);
  });

  it("显式写了 role 时优先于自动映射", () => {
    const explicit = [
      { name: "均值", show: true, role: "y" as const },
      { name: "标准差", show: true, role: "yerr" as const },
      { name: "样本量", show: true, role: "size" as const },
    ];
    expect(resolveRoles("coef", explicit)).toEqual(["y", "yerr", "size"]);
  });

  it("系数图的第 4 列不会被自动当成 yerr（旧约定只管前 3 列）", () => {
    const rows = [
      { name: "估计值", show: true },
      { name: "下界", show: true },
      { name: "上界", show: true },
      { name: "系列 4", show: true },
    ];
    expect(resolveRoles("coef", rows)).toEqual(["y", "yerr", "yerr", "y"]);
  });

  it("10 种图型都能给出与长度一致的角色数组", () => {
    for (const kind of KINDS.map((item) => item.key)) {
      const roles = resolveRoles(kind, [
        { name: "甲", show: true },
        { name: "乙", show: true },
        { name: "丙", show: true },
      ]);
      expect(roles, `${kind} 的角色数不对`).toHaveLength(3);
      if (isCiKind(kind)) {
        expect(roles, `${kind} 应对应 CI 图`).toEqual(["y", "yerr", "yerr"]);
      }
    }
  });
});
