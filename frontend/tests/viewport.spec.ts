/**
 * 视口判定（P2-3 手机只读视图的开关）。
 *
 * 边界最容易写错的是 0：布局还没跑出来时 innerWidth 是 0，
 * 如果 0 被当成「窄屏」，首屏会先渲染手机版再跳成桌面版 —— 一次可见的闪动。
 */
import { describe, expect, it } from "vitest";

import { isNarrowWidth } from "@/utils/viewport";

describe("isNarrowWidth", () => {
  it("手机宽度算窄屏", () => {
    expect(isNarrowWidth(390)).toBe(true);
    expect(isNarrowWidth(320)).toBe(true);
  });

  it("768 是闭区间上界：与侧栏改抽屉的断点对齐", () => {
    // 断点写开闭不一致，会在正好 768 的平板竖屏上出现「侧栏收起了、内容没换」的夹缝
    expect(isNarrowWidth(768)).toBe(true);
    expect(isNarrowWidth(769)).toBe(false);
  });

  it("桌面宽度不算窄屏", () => {
    expect(isNarrowWidth(1280)).toBe(false);
    expect(isNarrowWidth(1920)).toBe(false);
  });

  it("0 与负数不算窄屏：那是「还没测量」，不是「很窄」", () => {
    expect(isNarrowWidth(0)).toBe(false);
    expect(isNarrowWidth(-1)).toBe(false);
  });

  it("断点可覆盖", () => {
    expect(isNarrowWidth(900, 1024)).toBe(true);
    expect(isNarrowWidth(900, 768)).toBe(false);
  });
});
