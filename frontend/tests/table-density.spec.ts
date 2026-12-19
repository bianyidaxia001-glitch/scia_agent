/**
 * 表格密度判据（2026-12-02）。
 *
 * 这一条测试守的是一个具体的线上缺陷：
 * 文献库原按 `window.innerWidth < 1360` 决定「来源 / 可见范围」是否合并成一列。
 * 加了 236px 左轴之后，1440 的窗口里表格只剩 870px，8 列合计 948px ——
 * 窗口没变、容器窄了 280px，判据看不出来，最右一列被固定的操作列压成「可见范」。
 *
 * 判据改成按容器宽度之后，阈值本身就成了契约：
 *   容器 ≥ 950 → 两列并排；< 950 → 合成一列双行
 *   容器 < 760 → 取消操作列 fixed（否则浮层盖住中间列）
 *   容器 < 760 → dense：只留 选择 / 标题 / 年份 / 操作（2026-12-19 M1-2 三栏）
 *
 * 边界值必须钉住：948 与 950 差 2px 就是「能放下」与「压掉一列」的区别。
 */
import { describe, expect, it } from "vitest";

import {
  DENSE_COLUMN_BELOW,
  DUAL_COLUMN_MIN,
  UNFIX_ACTION_BELOW,
  densityOf,
} from "@/utils/tableDensity";

describe("densityOf", () => {
  it("宽容器：两列并排、操作列固定", () => {
    expect(densityOf(1200)).toEqual({ narrow: false, compact: false, dense: false });
  });

  it("阈值本身算「放得下」", () => {
    expect(densityOf(DUAL_COLUMN_MIN).compact).toBe(false);
  });

  it("差 1px 就合并成单列", () => {
    expect(densityOf(DUAL_COLUMN_MIN - 1).compact).toBe(true);
  });

  it("1440 窗口加左轴后的实测宽度（870）应判为紧凑", () => {
    // 这是缺陷现场的数字：容器的真实宽度，而不是窗口宽度
    expect(densityOf(870)).toEqual({ narrow: false, compact: true, dense: false });
  });

  it("很窄时取消操作列固定", () => {
    expect(densityOf(UNFIX_ACTION_BELOW - 1).narrow).toBe(true);
    expect(densityOf(UNFIX_ACTION_BELOW).narrow).toBe(false);
  });

  it("★ 三栏下中栏（~538 / ~434）应判 dense：只留 4 列", () => {
    expect(densityOf(538).dense).toBe(true);
    expect(densityOf(434).dense).toBe(true);
    // 边界：760 本身不算 dense（正好放得下紧凑档）
    expect(densityOf(DENSE_COLUMN_BELOW).dense).toBe(false);
    expect(densityOf(DENSE_COLUMN_BELOW - 1).dense).toBe(true);
  });

  it("量不到宽度（0）时按最紧一档处理，避免先渲染宽版再抖动", () => {
    expect(densityOf(0)).toEqual({ narrow: true, compact: true, dense: true });
  });

  it("非有限数（NaN / Infinity）也按最紧一档", () => {
    expect(densityOf(Number.NaN).compact).toBe(true);
    expect(densityOf(Number.POSITIVE_INFINITY).compact).toBe(true);
  });
});
