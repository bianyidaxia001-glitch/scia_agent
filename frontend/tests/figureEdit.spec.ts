/**
 * 元素级编辑的纯函数测试。
 *
 * ## 守什么
 *
 * 1. **历史栈的游标语义**。撤销后再做新操作必须砍掉重做链 ——
 *    这是编辑器最容易写错的地方，错了表现为「撤销后还能重做到一个不存在的状态」。
 * 2. **相同快照不入栈**。拖图例时每移动一像素都 push 的话，
 *    栈会在几十毫秒内被冲爆，撤销一次只退回去一像素。
 * 3. **吸附要吸附到「最近」的格子**。加权算错会让上/下比左/右更容易粘。
 */

import { describe, expect, it } from "vitest";

import {
  barKey,
  cloneSnapshot,
  EditHistory,
  HISTORY_LIMIT,
  LEGEND_SNAP,
  parseBarKey,
  sameSnapshot,
  snapLegend,
  type FigureSnapshot,
} from "@/utils/figureEdit";

function snap(overrides: Record<string, string> = {}, legend: { left: number; top: number } | null = null): FigureSnapshot {
  return { barOverrides: overrides, legendFree: legend };
}

describe("barKey / parseBarKey", () => {
  it("拼出的键能被反解", () => {
    expect(barKey(0, 2)).toBe("0-2");
    expect(parseBarKey("0-2")).toEqual({ series: 0, data: 2 });
  });

  it("两位数的下标也能反解（系列可能很多）", () => {
    expect(parseBarKey(barKey(12, 3))).toEqual({ series: 12, data: 3 });
  });

  it("非法键返回 null 而不是抛错", () => {
    expect(parseBarKey("abc")).toBeNull();
    expect(parseBarKey("1-")).toBeNull();
    expect(parseBarKey("")).toBeNull();
    expect(parseBarKey("-1-2")).toBeNull();
  });
});

describe("snapLegend", () => {
  it("正中吸附到正中", () => {
    expect(snapLegend(50, 50)).toEqual({ left: 50, top: 50 });
  });

  it("右上角附近吸附到右上", () => {
    expect(snapLegend(93, 5)).toEqual({ left: 96, top: 2 });
  });

  it("左上角附近吸附到左上", () => {
    expect(snapLegend(6, 4)).toEqual({ left: 4, top: 2 });
  });

  it("超出边界也能吸附（不会返回 undefined）", () => {
    const r = snapLegend(-20, 150);
    expect(LEGEND_SNAP.some((s) => s.left === r.left && s.top === r.top)).toBe(true);
  });

  it("吸附结果一定是九宫格里的一个", () => {
    for (let left = 0; left <= 100; left += 7) {
      for (let top = 0; top <= 100; top += 7) {
        const r = snapLegend(left, top);
        expect(LEGEND_SNAP.some((s) => s.left === r.left && s.top === r.top)).toBe(true);
      }
    }
  });

  it("横向加权：偏上的位置不会因为 x 差一点就被拉走", () => {
    // left=30 离「中上(50,2)」横向差 20，离「左上(4,2)」差 26 —— 都在上排
    const r = snapLegend(30, 6);
    expect(r.top).toBe(2); // 一定还在上排
  });
});

describe("EditHistory · 基本撤销重做", () => {
  it("空栈时不能撤销也不能重做", () => {
    const h = new EditHistory();
    expect(h.canUndo).toBe(false);
    expect(h.canRedo).toBe(false);
    expect(h.undo()).toBeNull();
    expect(h.redo()).toBeNull();
  });

  it("推一步后可撤销", () => {
    const h = new EditHistory();
    h.push(snap());
    h.push(snap({ "0-0": "#ff0000" }));
    expect(h.canUndo).toBe(true);
    expect(h.current?.barOverrides).toEqual({ "0-0": "#ff0000" });
  });

  it("撤销回到上一步", () => {
    const h = new EditHistory();
    h.push(snap());
    h.push(snap({ "0-0": "#ff0000" }));
    expect(h.undo()).toEqual(snap());
    expect(h.canUndo).toBe(false);
    expect(h.canRedo).toBe(true);
  });

  it("重做回到下一步", () => {
    const h = new EditHistory();
    h.push(snap());
    h.push(snap({ "0-0": "#ff0000" }));
    h.undo();
    expect(h.redo()).toEqual(snap({ "0-0": "#ff0000" }));
    expect(h.canRedo).toBe(false);
  });

  it("连续撤销三步再重做三步，回到原状态", () => {
    const h = new EditHistory();
    h.push(snap());
    h.push(snap({ "0-0": "#a" }));
    h.push(snap({ "0-0": "#b" }));
    h.push(snap({ "0-0": "#c" }));
    h.undo();
    h.undo();
    h.undo();
    expect(h.current?.barOverrides).toEqual({});
    h.redo();
    h.redo();
    h.redo();
    expect(h.current?.barOverrides).toEqual({ "0-0": "#c" });
  });
});

describe("EditHistory · 重做链的砍断（最容易写错的地方）", () => {
  it("撤销后做新操作，重做链失效", () => {
    const h = new EditHistory();
    h.push(snap());
    h.push(snap({ "0-0": "#a" }));
    h.push(snap({ "0-0": "#b" }));
    h.undo(); // 回到 {a}
    expect(h.canRedo).toBe(true);

    h.push(snap({ "0-1": "#c" })); // 新操作
    expect(h.canRedo).toBe(false); // {b} 那条被砍掉
    expect(h.current?.barOverrides).toEqual({ "0-1": "#c" });
  });

  it("砍断后撤销只能退到撤销发生的那一步", () => {
    const h = new EditHistory();
    h.push(snap());
    h.push(snap({ "0-0": "#a" }));
    h.push(snap({ "0-0": "#b" }));
    h.undo(); // 回到 {a}
    h.push(snap({ "0-1": "#c" }));
    h.undo();
    expect(h.current?.barOverrides).toEqual({ "0-0": "#a" });
    expect(h.canUndo).toBe(true); // 还能退到空
  });
});

describe("EditHistory · 相同快照不入栈", () => {
  it("重复 push 同一内容只留一条", () => {
    const h = new EditHistory();
    h.push(snap({ "0-0": "#a" }));
    h.push(snap({ "0-0": "#a" }));
    h.push(snap({ "0-0": "#a" }));
    expect(h.size).toBe(1);
    expect(h.canUndo).toBe(false);
  });

  it("图例位置相同也不入栈", () => {
    const h = new EditHistory();
    h.push(snap({}, { left: 50, top: 50 }));
    h.push(snap({}, { left: 50, top: 50 }));
    expect(h.size).toBe(1);
  });

  it("内容变了才入栈", () => {
    const h = new EditHistory();
    h.push(snap({ "0-0": "#a" }));
    h.push(snap({ "0-0": "#b" }));
    expect(h.size).toBe(2);
  });
});

describe("EditHistory · 上限与清空", () => {
  it("超过上限时丢掉最老的", () => {
    const h = new EditHistory(3);
    h.push(snap({ "0-0": "#1" }));
    h.push(snap({ "0-0": "#2" }));
    h.push(snap({ "0-0": "#3" }));
    h.push(snap({ "0-0": "#4" }));
    expect(h.size).toBe(3);
    // 最老的 #1 被丢掉，撤到底只能到 #2
    h.undo();
    h.undo();
    expect(h.current?.barOverrides).toEqual({ "0-0": "#2" });
    expect(h.canUndo).toBe(false);
  });

  it("默认上限是 50", () => {
    expect(HISTORY_LIMIT).toBe(50);
  });

  it("clear 之后两个方向都不能走", () => {
    const h = new EditHistory();
    h.push(snap());
    h.push(snap({ "0-0": "#a" }));
    h.clear();
    expect(h.canUndo).toBe(false);
    expect(h.canRedo).toBe(false);
    expect(h.size).toBe(0);
  });

  it("reset 用新起点重建，旧历史全没了", () => {
    const h = new EditHistory();
    h.push(snap());
    h.push(snap({ "0-0": "#a" }));
    h.reset(snap({ "9-9": "#z" }));
    expect(h.size).toBe(1);
    expect(h.canUndo).toBe(false);
    expect(h.current?.barOverrides).toEqual({ "9-9": "#z" });
  });
});

describe("快照不可变性", () => {
  it("push 会深拷贝，外部改动不影响栈内", () => {
    const h = new EditHistory();
    const original = snap({ "0-0": "#a" });
    h.push(original);
    original.barOverrides["0-1"] = "#hacked";
    expect(h.current?.barOverrides).toEqual({ "0-0": "#a" });
  });

  it("undo 返回的是拷贝，改了不影响栈", () => {
    const h = new EditHistory();
    h.push(snap({ "0-0": "#a" }));
    h.push(snap({ "0-0": "#b" }));
    const back = h.undo();
    back!.barOverrides["0-0"] = "#mutated";
    expect(h.current?.barOverrides).toEqual({ "0-0": "#a" });
  });

  it("图例是对象，也要深拷贝", () => {
    const h = new EditHistory();
    const s = snap({}, { left: 4, top: 2 });
    h.push(s);
    s.legendFree!.left = 99;
    expect(h.current?.legendFree).toEqual({ left: 4, top: 2 });
  });

  it("cloneSnapshot 对 null 图例不动", () => {
    expect(cloneSnapshot(snap()).legendFree).toBeNull();
  });
});

describe("sameSnapshot", () => {
  it("内容相同为 true", () => {
    expect(sameSnapshot(snap({ "0-0": "#a" }), snap({ "0-0": "#a" }))).toBe(true);
  });

  it("键顺序不同但内容相同也算 true", () => {
    const a = snap({ "0-0": "#a", "0-1": "#b" });
    const b = snap({ "0-1": "#b", "0-0": "#a" });
    expect(sameSnapshot(a, b)).toBe(true);
  });

  it("图例不同为 false", () => {
    expect(
      sameSnapshot(snap({}, { left: 4, top: 2 }), snap({}, { left: 96, top: 2 })),
    ).toBe(false);
  });
});
