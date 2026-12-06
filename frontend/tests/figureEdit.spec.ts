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
  canMerge,
  mergeSeries,
  cloneSnapshot,
  EditHistory,
  HISTORY_LIMIT,
  LEGEND_SNAP,
  parseBarKey,
  sameSnapshot,
  snapLegend,
  splitSeries,
  type FigureSnapshot,
  type RowLike,
  type SeriesLike,
} from "@/utils/figureEdit";

/** 默认给一份空的三列数据 —— 快照现在存完整编辑态（含数据与合并栈）。 */
function snap(
  overrides: Record<string, string> = {},
  legend: { left: number; top: number } | null = null,
  rows: FigureSnapshot["rows"] = [],
): FigureSnapshot {
  return {
    barOverrides: overrides,
    legendFree: legend,
    rows,
    series: [
      { name: "系列 1", show: true },
      { name: "系列 2", show: true },
      { name: "系列 3", show: true },
    ],
    merges: [],
    kind: "bar",
    style: {
      title: "t",
      subtitle: "",
      titleSize: 16,
      axisFontSize: 12,
      xName: "x",
      yName: "y",
      paletteIndex: 0,
      legendPos: "top",
      showLabel: true,
      showGridX: false,
      showGridY: true,
      barWidth: 18,
      lineWidth: 2,
      smooth: false,
      area: false,
      ratio: "16:9",
    },
    annotations: [],
  };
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

describe("系列合并 / 拆分", () => {
  const rows: RowLike[] = [
    { category: "180", a: 96.2, b: 97.8, c: null },
    { category: "220", a: 97.5, b: 98.6, c: null },
  ];
  const series: SeriesLike[] = [
    { name: "本文实验", show: true },
    { name: "文献最优", show: true },
    { name: "备用", show: false },
  ];

  it("正常合并：逐点相加、右列清空并隐藏、名字记下来源", () => {
    const out = mergeSeries(rows, series, "a", "b");

    expect(out.ok).toBe(true);
    if (!out.ok) return;
    expect(out.rows.map((r) => r.a)).toEqual([194, 196.1]);
    expect(out.rows.every((r) => r.b === null)).toBe(true);
    expect(out.series[0].name).toBe("本文实验 + 文献最优");
    expect(out.series[1].show).toBe(false);
    // 别的系列不受影响
    expect(out.series[2].name).toBe("备用");
  });

  it("相加结果抹掉浮点尾巴", () => {
    const out = mergeSeries(
      [{ category: "1", a: -0.081, b: -0.132, c: null }],
      [
        { name: "A", show: true },
        { name: "B", show: true },
        { name: "C", show: true },
      ],
      "a",
      "b",
    );
    if (!out.ok) throw new Error("应当合并成功");

    // 不处理会得到 -0.21300000000000002，表格里直接显示出来
    expect(out.rows[0].a).toBe(-0.213);
    expect(String(out.rows[0].a)).toBe("-0.213");
  });

  it("合并前整份留底，且不与原数组共享引用", () => {
    // 用局部副本：改动共享的 rows 会污染后面几个用例（第一次写就踩了这个）
    const local: RowLike[] = [
      { category: "180", a: 96.2, b: 97.8, c: null },
      { category: "220", a: 97.5, b: 98.6, c: null },
    ];
    const out = mergeSeries(local, series, "a", "b");
    if (!out.ok) throw new Error("应当合并成功");

    // 改原数组不该影响留底（否则拆分回去是脏的）
    local[0].a = 999;
    expect(out.record.previousRows[0].a).toBe(96.2);
    // 原数组也不该被合并改掉
    expect(local[0].b).toBe(97.8);
  });

  it("拆分还原到合并前，名字与显隐都回来", () => {
    const out = mergeSeries(rows, series, "a", "b");
    if (!out.ok) throw new Error("应当合并成功");

    const restored = splitSeries(out.record);

    expect(restored.rows.map((r) => r.a)).toEqual([96.2, 97.5]);
    expect(restored.rows.map((r) => r.b)).toEqual([97.8, 98.6]);
    expect(restored.series[0].name).toBe("本文实验");
    expect(restored.series[1].show).toBe(true);
  });

  it("同一列不能和自己合并", () => {
    expect(canMerge(rows, series, "a", "a")).toEqual({ ok: false, reason: "选两个不同的系列" });
  });

  it("任一数据点非数值就拒绝，并指出是第几行", () => {
    const holed: RowLike[] = [
      { category: "1", a: 1, b: 2, c: null },
      { category: "2", a: 3, b: null, c: null },
    ];

    const check = canMerge(holed, series, "a", "b");

    expect(check.ok).toBe(false);
    // 缺一个值就相加会得到 NaN，整条线断掉且看不出哪一行 —— 必须点名
    expect(check.reason).toContain("第 2 行");
  });

  it("隐藏的系列不参与合并（否则会在背后偷偷加数据）", () => {
    const check = canMerge(rows, series, "a", "c");

    expect(check.ok).toBe(false);
    expect(check.reason).toContain("隐藏");
  });

  it("空数据表不合并", () => {
    expect(canMerge([], series, "a", "b").reason).toContain("空");
  });

  it("三个系列可以连并两层，并能逐层拆回", () => {
    const first = mergeSeries(
      [{ category: "1", a: 1, b: 2, c: 3 }],
      [
        { name: "A", show: true },
        { name: "B", show: true },
        { name: "C", show: true },
      ],
      "a",
      "b",
    );
    if (!first.ok) throw new Error("第一次应当成功");

    // 把刚合并好的 A 再和 C 合并
    const second = mergeSeries(first.rows, first.series, "a", "c");
    expect(second.ok).toBe(true);
    if (!second.ok) return;
    expect(second.rows[0].a).toBe(6);

    // 拆一层回到 3，再拆一层回到最初的 1
    const back1 = splitSeries(second.record);
    expect(back1.rows[0].a).toBe(3);
    const back2 = splitSeries(first.record);
    expect(back2.rows[0].a).toBe(1);
    expect(back2.rows[0].b).toBe(2);
  });

  it("合并进历史栈后可撤销、可重做", () => {
    const history = new EditHistory();
    history.reset(snap({}, null, rows));

    const out = mergeSeries(rows, series, "a", "b");
    if (!out.ok) throw new Error("应当合并成功");
    history.push(snap({}, null, out.rows));

    expect(history.canUndo).toBe(true);
    const undone = history.undo();
    expect(undone?.rows[0].a).toBe(96.2);

    const redone = history.redo();
    expect(redone?.rows[0].a).toBe(194);
  });

  it("内容相同的快照不会重复入栈（合并点了两次也只记一步）", () => {
    const history = new EditHistory();
    history.reset(snap({}, null, rows));
    history.push(snap({}, null, rows));

    expect(history.size).toBe(1);
  });
});

describe("快照覆盖图型、样式、标注（B5-16）", () => {
  /** 造一份带样式与标注的快照。 */
  function snapshot(overrides: Partial<FigureSnapshot> = {}): FigureSnapshot {
    return {
      barOverrides: {},
      legendFree: null,
      rows: [{ category: "A", a: 1, b: null, c: null }],
      series: [{ name: "甲", show: true }],
      merges: [],
      kind: "bar",
      style: {
        title: "原题",
        subtitle: "",
        titleSize: 16,
        axisFontSize: 12,
        xName: "x",
        yName: "y",
        paletteIndex: 0,
        legendPos: "top",
        showLabel: true,
        showGridX: false,
        showGridY: true,
        barWidth: 18,
        lineWidth: 2,
        smooth: false,
        area: false,
        ratio: "16:9",
      },
      annotations: [],
      ...overrides,
    };
  }

  it("切图型能撤销（原先撤不回来）", () => {
    const history = new EditHistory();
    history.reset(snapshot());
    history.push(snapshot({ kind: "line" }));
    const back = history.undo();
    expect(back?.kind).toBe("bar");
  });

  it("改样能撤销", () => {
    const history = new EditHistory();
    history.reset(snapshot());
    const bigger = snapshot();
    bigger.style = { ...bigger.style, titleSize: 24 };
    history.push(bigger);
    expect(history.undo()?.style.titleSize).toBe(16);
  });

  it("删标注能撤销（原先只能重画）", () => {
    const history = new EditHistory();
    const withNote = snapshot({
      annotations: [{ id: "a1", kind: "arrow", x1: 10, y1: 10, x2: 40, y2: 40 }],
    });
    history.reset(withNote);
    history.push(snapshot({ annotations: [] }));
    expect(history.undo()?.annotations).toHaveLength(1);
  });

  it("cloneSnapshot 深拷贝样式与标注（改快照不影响历史）", () => {
    const original = snapshot({
      annotations: [{ id: "a1", kind: "text", text: "原来" }],
    });
    const copy = cloneSnapshot(original);
    copy.style.titleSize = 99;
    copy.annotations[0].text = "改了";
    expect(original.style.titleSize).toBe(16);
    expect(original.annotations[0].text).toBe("原来");
  });

  it("**按「松手后提交」的用法，一次拖动只留一条历史**", () => {
    /* 界面用 `@change`（松手）而不是 `v-model` 的 input（每像素）提交，
       所以这里只 push 最终值一次 —— undo 一步就该回到拖动前。 */
    const history = new EditHistory();
    history.reset(snapshot());
    const final = snapshot();
    final.style = { ...final.style, titleSize: 20 };
    history.push(final);
    expect(history.undo()?.style.titleSize).toBe(16);
  });

  it("若误按 input 逐像素提交，历史会被中间态污染（这就是要用 @change 的原因）", () => {
    /* 反向证明：把「拖到一半」的中间值也 push 进去，undo 一次只能退回中间态。
       这条不测界面（界面行为靠 `@change` 保证），只把「为什么必须 @change」
       这个理由钉在代码里 —— 以后有人改回 `watch` + input 时能看到这段。 */
    const history = new EditHistory();
    history.reset(snapshot());
    for (const size of [17, 18, 19]) {
      const mid = snapshot();
      mid.style = { ...mid.style, titleSize: size };
      history.push(mid);
    }
    // 一次 undo 只退到 18 —— 用户想回 16 要按三次，中间还看得见闪烁
    expect(history.undo()?.style.titleSize).toBe(18);
    expect(history.size).toBe(4);
  });

  it("同值快照重复 push 不增长历史", () => {
    const history = new EditHistory();
    history.reset(snapshot());
    history.push(snapshot());
    history.push(snapshot());
    expect(history.size).toBe(1);
  });
});
