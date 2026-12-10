/**
 * 保存状态与脏标记判定（B1）。
 *
 * ## 为什么这两个函数值得单独测
 *
 * 它们是自动保存里**唯一会真丢数据**或**骗用户**的两处判定：
 *
 * 1. `isStillDirty`：保存往返的几百毫秒里用户还在打字。判错就是
 *    「保存中打的那几个字被标成已保存，切走后没了」—— 而且界面上
 *    一直写着「已保存」，用户永远不知道该重打。
 * 2. `saveStateText`：`idle` 与 `saved` 混淆会让用户进页面就看到
 *    「已保存 21:32」（上次会话的时间），误以为这一版是刚存的。
 *
 * 这两条都**不会报错**，只在特定时序下出错，靠肉眼点不出来。
 */

import { describe, expect, it } from "vitest";

import {
  AUTO_SAVE_DELAY_MS,
  isStillDirty,
  saveStateText,
  type SaveState,
} from "@/utils/saveState";

describe("isStillDirty", () => {
  it("内容没变 → 可以清脏标记", () => {
    expect(isStillDirty("<p>同一段</p>", "<p>同一段</p>")).toBe(false);
  });

  it("保存期间又打了字 → 必须保持脏", () => {
    /* 这是核心用例：请求发出时是「前半句」，返回时已经写成「前半句后半句」。
       若返回 false（清脏），后半句就被标成已保存而实际没落盘。 */
    expect(isStillDirty("<p>前半句后半句</p>", "<p>前半句</p>")).toBe(true);
  });

  it("保存期间删了字 → 也必须保持脏", () => {
    /* 只判「变长」是不够的：用户撤销/删除同样需要再存一次。 */
    expect(isStillDirty("<p>前半句</p>", "<p>前半句后半句</p>")).toBe(true);
  });

  it("空白差异也算变（编辑器会产出不同的换行标记）", () => {
    expect(isStillDirty("<p>a</p>", "<p>a </p>")).toBe(true);
  });

  it("两边都空 → 不算脏", () => {
    expect(isStillDirty("", "")).toBe(false);
  });
});

describe("saveStateText", () => {
  it("idle 不显示时间 —— 那是上次会话的时间，会误导", () => {
    /* 关键：即使传进来了 lastSavedAt，idle 也必须是空串。
       如果实现写成「有 lastSavedAt 就显示」，用户进页面第一眼看到
       「已保存 21:32」会以为这一版刚存过。 */
    expect(saveStateText("idle", "21:32")).toBe("");
    expect(saveStateText("idle", null)).toBe("");
  });

  it("saving 显示进行态", () => {
    expect(saveStateText("saving", "21:32")).toBe("保存中…");
  });

  it("dirty 说的是「有改动未保存」，不是「未保存」", () => {
    const text = saveStateText("dirty", "21:32");
    expect(text).toContain("改动");
    /* 「未保存」单独出现会被读成「保存失败了」，而它只是「还没到 800ms」。 */
    expect(text).not.toBe("未保存");
  });

  it("saved 带上时间", () => {
    expect(saveStateText("saved", "21:32")).toBe("已保存 21:32");
  });

  it("saved 但拿不到时间 → 退化成「已保存」，不把 null 给用户看", () => {
    expect(saveStateText("saved", null)).toBe("已保存");
  });

  it("error 要显眼且明确", () => {
    expect(saveStateText("error", "21:32")).toBe("保存失败");
  });

  it("只读章节一律不显示", () => {
    /* 参考文献章没有「保存」这个概念，显示任何状态都是噪声。 */
    const states: SaveState[] = ["idle", "dirty", "saving", "saved", "error"];
    for (const state of states) {
      expect(saveStateText(state, "21:32", true)).toBe("");
    }
  });
});

describe("AUTO_SAVE_DELAY_MS", () => {
  it("在 500–1200ms 之间", () => {
    /* 下限：太短会把每次按键都发出去，后端每存一次拍一版快照，
       `paper_section_versions` 会涨满「只差一个字」的噪声。
       上限：太长则「打字后立刻关页面」丢得太多。 */
    expect(AUTO_SAVE_DELAY_MS).toBeGreaterThanOrEqual(500);
    expect(AUTO_SAVE_DELAY_MS).toBeLessThanOrEqual(1200);
  });
});
