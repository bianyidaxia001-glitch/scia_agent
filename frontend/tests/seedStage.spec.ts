/**
 * 起步线判定（P2-1 新账号空态串成一条线）。
 *
 * 这四个用例覆盖的是「什么情况下不该提示」——比「该提示」更容易写错：
 * 计数没到、已经起步完成，任何一种判断错，用户看到的就是一句错话。
 */
import { describe, expect, it } from "vitest";

import { resolveSeedStage } from "@/utils/seedStage";

describe("resolveSeedStage", () => {
  it("计数未到时返回 null：不拿未知当零", () => {
    // 两个计数任一为 null 都不判 —— 否则新账号会先闪「先导入」再跳「去读」
    expect(resolveSeedStage({ mineDocs: null, mineIdeas: null })).toBeNull();
    expect(resolveSeedStage({ mineDocs: 0, mineIdeas: null })).toBeNull();
    expect(resolveSeedStage({ mineDocs: null, mineIdeas: 0 })).toBeNull();
  });

  it("一篇都没有时指向文献库导入", () => {
    const stage = resolveSeedStage({ mineDocs: 0, mineIdeas: 0 });

    expect(stage).not.toBeNull();
    expect(stage?.key).toBe("import");
    expect(stage?.step).toBe(1);
    // 目的地必须是文献库：提示说「导入」而点进去是别的页，比不提示更糟
    expect(stage?.to).toBe("/library");
  });

  it("已有文献但没有 IDR 时把真实篇数说出来", () => {
    const one = resolveSeedStage({ mineDocs: 1, mineIdeas: 0 });

    expect(one?.key).toBe("read");
    expect(one?.step).toBe(2);
    // 演示账号 member-b 就是 1 篇 —— 文案必须是「已导入 1 篇文献」，
    // 不能写成「已有文献」（用户无法确认系统到底看没看见），
    // 也不能写成「已有 1 篇」（文献库列表按可见范围显示 85 条，同屏自相矛盾）
    expect(one?.text).toContain("已导入 1 篇文献");
    expect(one?.to).toBe("/reader");

    const three = resolveSeedStage({ mineDocs: 3, mineIdeas: 0 });
    expect(three?.text).toContain("已导入 3 篇文献");
  });

  it("产出过 IDR 就不再提示：起步已经完成", () => {
    // 演示账号 member-a：197 篇 + 7 条 IDR
    expect(resolveSeedStage({ mineDocs: 197, mineIdeas: 7 })).toBeNull();
    // 一条也算完成 —— 这里判的是「开始过没有」，不是「够不够多」
    expect(resolveSeedStage({ mineDocs: 1, mineIdeas: 1 })).toBeNull();
  });

  it("每个阶段的提示都带理由，且落点是站内绝对路径", () => {
    const stages = [
      resolveSeedStage({ mineDocs: 0, mineIdeas: 0 }),
      resolveSeedStage({ mineDocs: 2, mineIdeas: 0 }),
    ];

    for (const stage of stages) {
      expect(stage).not.toBeNull();
      expect(stage?.why.length).toBeGreaterThan(6);
      expect(stage?.text.length).toBeGreaterThan(4);
      expect(stage?.to.startsWith("/")).toBe(true);
    }
  });
});
