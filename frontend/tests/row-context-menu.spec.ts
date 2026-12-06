/**
 * 右键菜单的纯逻辑（B3-3）。
 *
 * ## 为什么「摆位」要单测
 *
 * 菜单是 `position: fixed`，坐标直接用 `clientX/clientY`。往右边一右键，
 * 菜单就有一半在窗口外 —— 而 `overflow` 不会自动补，用户看到的是半个菜单
 * 或干脆什么都没有（贴边时最右那列「删除」直接看不见）。
 *
 * 翻转的算术有三个边界，都在这里钉住：
 * 1. 右边放不下 → 翻到光标左侧，且不能翻出左边界；
 * 2. 下边放不下 → 翻到光标上方；
 * 3. 窗口比菜单还小时 → 钳到 8px，至少能看到左上角。
 */
import { describe, expect, it } from "vitest";

import { placeMenu } from "@/utils/contextMenu";

const VIEWPORT = { width: 1440, height: 900 };
const SIZE = { width: 180, height: 210 };
const MARGIN = 8;

describe("placeMenu", () => {
  it("正常位置：菜单左上角落在光标处", () => {
    expect(placeMenu({ x: 300, y: 200 }, SIZE, VIEWPORT, MARGIN)).toEqual({ left: 300, top: 200 });
  });

  it("贴右边缘：翻到光标左侧（而不是被裁掉）", () => {
    const result = placeMenu({ x: 1400, y: 200 }, SIZE, VIEWPORT, MARGIN);
    // 1400 + 180 + 8 > 1440 → 翻成 1400 - 180 = 1220
    expect(result.left).toBe(1220);
    expect(result.left + SIZE.width).toBeLessThanOrEqual(VIEWPORT.width);
  });

  it("贴下边缘：翻到光标上方", () => {
    const result = placeMenu({ x: 300, y: 880 }, SIZE, VIEWPORT, MARGIN);
    expect(result.top).toBe(880 - 210);
    expect(result.top + SIZE.height).toBeLessThanOrEqual(VIEWPORT.height);
  });

  it("右下角同时翻转", () => {
    const result = placeMenu({ x: 1430, y: 895 }, SIZE, VIEWPORT, MARGIN);
    expect(result.left).toBe(1430 - 180);
    // 上方翻完之后还要留出底部 margin：895 - 210 = 685，而 900 - 210 - 8 = 682。
    // 差这 3px 是为了不让菜单边框与窗口边缘重合（贴边看起来像被切掉一条）
    expect(result.top).toBe(VIEWPORT.height - SIZE.height - MARGIN);
  });

  it("翻转会翻出左边界时钳到 margin", () => {
    // x = 50 时左侧只有 50px，放不下 180 的菜单
    const result = placeMenu({ x: 50, y: 100 }, SIZE, { width: 200, height: 400 }, MARGIN);
    expect(result.left).toBe(MARGIN);
  });

  it("窗口比菜单还小：仍钳到 margin，不返回负数", () => {
    const result = placeMenu({ x: 10, y: 10 }, SIZE, { width: 100, height: 100 }, MARGIN);
    expect(result.left).toBe(MARGIN);
    expect(result.top).toBe(MARGIN);
  });

  it("贴左上角时让出 margin（不贴着窗口边缘）", () => {
    // 坐标 (0,0) 时菜单会与窗口边框重合，看起来像被切掉一条，
    // 所以最小 margin 优先于「精确落在光标处」
    expect(placeMenu({ x: 0, y: 0 }, SIZE, VIEWPORT, MARGIN)).toEqual({
      left: MARGIN,
      top: MARGIN,
    });
  });
});
