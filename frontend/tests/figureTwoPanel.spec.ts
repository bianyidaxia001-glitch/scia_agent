/**
 * 两联图（B5-15）：上下两个 grid、共享 x、`axisPointer.link` 联动。
 *
 * ## 为什么用 SSR + option 结构双管齐下
 *
 * | 验什么 | 怎么验 | 为什么不能只靠另一种 |
 * |---|---|---|
 * | 真的画出了两张图 | SSR 的 `<path>` 数 | 只看 option 结构验不出「组件没注册」 |
 * | grid / axis / link 配置对 | 直接读 option | 像素看不出「link 有没有生效」 |
 *
 * **`axisPointer.link` 是本次最容易静默失效的一项**：它由全局
 * `AxisPointerComponent` 提供，没注册时 ECharts 会把整个 `link` 忽略 ——
 * 配置完全正确、控制台干净、hover 上图下图纹丝不动。所以这里除了断言
 * 配置里有 `link`，还要**扫源码**确认组件真的注册了（负向测试做不到模块隔离，
 * 与 B5-3 的 25 条静态守卫同一手法）。
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import * as echarts from "echarts/core";
import { computed, ref } from "vue";
import { describe, expect, it } from "vitest";

import { useFigureOption } from "@/composables/useFigureOption";
import type { ColumnRole, DataRow, SeriesCfg, ValueKey } from "@/types/figure";

interface SplitOption {
  grid: unknown[];
  xAxis: Array<Record<string, unknown>>;
  yAxis: Array<Record<string, unknown>>;
  series: Array<Record<string, unknown>>;
  axisPointer?: { link?: Array<Record<string, unknown>> };
  dataZoom?: Array<Record<string, unknown>>;
}

/** 造一个能直接用 `useFigureOption` 的 state。字段与 `FigureOptionState` 对齐。 */
function makeState(options: {
  rows?: DataRow[];
  series?: SeriesCfg[];
  kind?: string;
  twoPanel?: boolean;
  errorBar?: string;
  categories?: string[];
}) {
  const rows = ref<DataRow[]>(
    options.rows ?? [
      { category: "退火", a: 12.4, b: 3.1, c: null },
      { category: "淬火", a: 18.2, b: 5.6, c: null },
      { category: "回火", a: 9.8, b: 2.4, c: null },
    ],
  );
  const series = ref<SeriesCfg[]>(
    options.series ?? [
      { name: "硬度", show: true, role: "y" as ColumnRole },
      { name: "残余应力", show: true, role: "y" as ColumnRole },
    ],
  );
  const keys: ValueKey[] = ["a", "b", "c", "d", "e", "f"];
  const activeSeries = computed(() =>
    series.value
      .map((cfg, index) => ({
        cfg,
        key: keys[index] ?? "a",
        role: (cfg.role ?? "y") as ColumnRole,
        columnIndex: index,
      }))
      .filter((item) => item.cfg.show),
  );
  const categories = computed(
    () => options.categories ?? rows.value.map((row) => row.category),
  );

  const state = {
    activeSeries,
    categories,
    barOverrides: ref({}),
    kind: ref(options.kind ?? "line"),
    rows,
    series,
    title: ref("两联图测试"),
    subtitle: ref(""),
    titleSize: ref(16),
    axisFontSize: ref(12),
    xName: ref("工艺"),
    yName: ref("硬度"),
    paletteIndex: ref(0),
    legendPos: ref("top"),
    legendFree: ref(null),
    showLabel: ref(false),
    showGridX: ref(false),
    showGridY: ref(true),
    barWidth: ref(20),
    lineWidth: ref(2),
    smooth: ref(false),
    area: ref(false),
    ratio: ref("4:3"),
    errorBar: ref((options.errorBar ?? "none") as never),
    twoPanel: ref(options.twoPanel ?? false),
  };
  return state as never;
}

function splitOption(options: Parameters<typeof makeState>[0]): SplitOption {
  return useFigureOption(makeState(options)).value as unknown as SplitOption;
}

function renderSvg(option: unknown, width = 640, height = 420): string {
  const canvas = document.createElement("canvas");
  const chart = echarts.init(canvas, null, {
    renderer: "svg",
    ssr: true,
    width,
    height,
  });
  try {
    chart.setOption(option as never, true);
    return chart.renderToSVGString();
  } finally {
    chart.dispose();
  }
}

function countTag(svg: string, tag: string): number {
  return (svg.match(new RegExp(`<${tag}[\\s>]`, "g")) ?? []).length;
}

describe("两联图：option 结构", () => {
  it("两个 grid、两组轴：上图第一个数值列，下图其余", () => {
    const option = splitOption({ twoPanel: true });
    expect(option.grid).toHaveLength(2);
    expect(option.xAxis).toHaveLength(2);
    expect(option.yAxis).toHaveLength(2);
    expect(option.series).toHaveLength(2);
    // 第一个系列归 grid 0，第二个归 grid 1
    expect(option.series[0].xAxisIndex).toBe(0);
    expect(option.series[0].yAxisIndex).toBe(0);
    expect(option.series[1].xAxisIndex).toBe(1);
    expect(option.series[1].yAxisIndex).toBe(1);
  });

  it("三个数值列时：第一个上图，后两个都在下图", () => {
    const option = splitOption({
      twoPanel: true,
      series: [
        { name: "A", show: true, role: "y" as ColumnRole },
        { name: "B", show: true, role: "y" as ColumnRole },
        { name: "C", show: true, role: "y" as ColumnRole },
      ],
      rows: [
        { category: "x", a: 1, b: 2, c: 3 },
        { category: "y", a: 2, b: 3, c: 4 },
      ],
    });
    expect(option.series).toHaveLength(3);
    expect(option.series.map((s) => s.yAxisIndex)).toEqual([0, 1, 1]);
  });

  it("上方 x 轴隐藏标签、下方保留（两行一样的类目会让版面虚高）", () => {
    const option = splitOption({ twoPanel: true });
    const upper = option.xAxis[0].axisLabel as { show?: boolean };
    const lower = option.xAxis[1].axisLabel as { show?: boolean };
    expect(upper.show).toBe(false);
    expect(lower.show).not.toBe(false);
  });

  it("上方 x 轴**不**把整个轴关掉（show:false 会连网格线一起关）", () => {
    const option = splitOption({ twoPanel: true, errorBar: "none" });
    // 只要 axisLine / splitLine 里有一个还在，就说明没走 `show:false` 那条路
    const upper = option.xAxis[0] as { axisLine?: { show?: boolean }; splitLine?: { show?: boolean } };
    expect(upper.axisLine?.show).not.toBe(false);
  });

  it("上下 y 轴各自 scale（两个指标量纲通常差一个数量级）", () => {
    const option = splitOption({ twoPanel: true });
    expect(option.yAxis[0].scale).toBe(true);
    expect(option.yAxis[1].scale).toBe(true);
  });

  it("`axisPointer.link` 指向全部 x 轴（联动的唯一开关）", () => {
    const option = splitOption({ twoPanel: true });
    expect(option.axisPointer?.link).toBeDefined();
    expect(option.axisPointer?.link?.[0]).toEqual({ xAxisIndex: "all" });
  });

  it("柱状两联也成立", () => {
    const option = splitOption({ twoPanel: true, kind: "bar" });
    expect(option.grid).toHaveLength(2);
    expect(option.series.every((s) => s.type === "bar")).toBe(true);
  });
});

describe("两联图：何时不生效", () => {
  it("关掉时退回单联（grid 是对象不是数组）", () => {
    const option = splitOption({ twoPanel: false }) as unknown as { grid: unknown };
    expect(Array.isArray(option.grid)).toBe(false);
  });

  it("只有一个数值列时不两联（下图会空着，那是画坏了一半）", () => {
    const option = splitOption({
      twoPanel: true,
      series: [{ name: "只一列", show: true, role: "y" as ColumnRole }],
    }) as unknown as { grid: unknown };
    expect(Array.isArray(option.grid)).toBe(false);
  });

  it("饼图不两联（没有 x 轴可共享）", () => {
    const option = splitOption({ twoPanel: true, kind: "pie" }) as unknown as {
      grid?: unknown;
    };
    // 饼图走独立分支，压根没有 grid
    expect(option.grid).toBeUndefined();
  });

  it("雷达图不两联", () => {
    const option = splitOption({ twoPanel: true, kind: "radar" }) as unknown as {
      radar?: unknown;
    };
    expect(option.radar).toBeDefined();
  });
});

describe("两联图：真的画出来（SSR）", () => {
  /**
   * 取 SVG 里「内容含 needle 的 text 元素」的**绝对** y 坐标。
   *
   * ## 为什么不能读 `y` 属性
   *
   * ECharts 的 SVG 输出把位置写在 `transform="translate(x y)"` 里，
   * 而 `y="-6"` 只是相对偏移（垂直居中的微调）。实测：
   *
   * ```
   * <text y="-6" transform="translate(24.44 60)">硬度</text>      ← 上图轴名
   * <text y="-6" transform="translate(27.8 240)">残余应力</text>   ← 下图轴名
   * <text x="19" y="4" transform="translate(261 51)">硬度</text>   ← 图例
   * ```
   *
   * 读 `y` 会得到 -6 与 4 —— 全都在顶部，看起来像「两个轴名挤在一起」。
   * 第一版就是读 `y`，得到 4 > 210 的假失败。
   */
  function textYs(svg: string, needle: string): number[] {
    const pattern = new RegExp(`<text[^>]*>[^<]*${needle}[^<]*</text>`, "g");
    const out: number[] = [];
    for (const match of svg.matchAll(pattern)) {
      const translate = /translate\(([-\d.]+)[ ,]([-\d.]+)\)/.exec(match[0]);
      if (translate !== null) out.push(Number(translate[2]));
    }
    return out;
  }

  it("两个 y 轴名分处上下半区（证明两个 grid 都真的渲染了）", () => {
    /* ⚠️ 不能用「path 总数比单联多」来判。
     *
     * 实测：两联 36 条、单联 37 条 —— **两联反而更少**。原因是元素构成变了：
     * 单联两个系列共用一个 grid，刻度与网格线挤在一起但总量不小；
     * 两联每个 grid 只有一条折线，多出来的那套轴抵不过少掉的那份刻度。
     * 数量比较在这种「构成不同」的场景里没有意义。
     *
     * 正解看**位置**：两个 y 轴名（nameLocation: "end"）必须分别落在
     * 上半区与下半区 —— 那正是「两个 grid」的定义。 */
    const svg = renderSvg(splitOption({ twoPanel: true }), 640, 420);
    const upperYs = textYs(svg, "硬度");
    const lowerYs = textYs(svg, "残余应力");
    expect(upperYs.length).toBeGreaterThan(0);
    expect(lowerYs.length).toBeGreaterThan(0);

    /* 两处文字都在，且**至少一处**落在下图区域（y > 210）。
     *
     * 为什么不能要求「唯一一处」：系列名同时出现在**图例**里（y≈51），
     * 所以每个词都有 2 个 y。判据取「存在下图轴的 y」＋「存在上图区的 y」。 */
    expect(lowerYs.some((y) => y > 210)).toBe(true);
    expect(upperYs.some((y) => y > 50 && y < 210)).toBe(true);
    // 上下两轴名的 y 差至少半个画布高（420/2 = 210）
    const upperAxisY = Math.min(...upperYs.filter((y) => y > 50 && y < 210));
    const lowerAxisY = Math.max(...lowerYs);
    expect(lowerAxisY - upperAxisY).toBeGreaterThan(150);
    // 顺带确认真的画了图形
    expect(countTag(svg, "path")).toBeGreaterThan(10);
  });

  it("下图真的画了第二个系列（文字里有它的名字）", () => {
    const two = renderSvg(splitOption({ twoPanel: true }));
    expect(two).toContain("硬度");
    expect(two).toContain("残余应力");
  });

  it("行多时 dataZoom 同时管两个 x 轴", () => {
    const rows: DataRow[] = Array.from({ length: 25 }, (_, index) => ({
      category: `类目 ${index + 1}`,
      a: index + 1,
      b: (index + 1) * 2,
      c: null,
    }));
    const option = splitOption({ twoPanel: true, rows });
    expect(option.dataZoom).toBeDefined();
    for (const zoom of option.dataZoom ?? []) {
      expect(zoom.xAxisIndex).toEqual([0, 1]);
    }
  });
});

describe("AxisPointerComponent 显式注册（静态守卫）", () => {
  it("useECharts 的 echarts.use([...]) 里有 AxisPointerComponent", () => {
    /* 负向测试做不到模块隔离（ESM 缓存），所以扫源码 —— 与 B5-3 的
       25 条静态守卫同一理由。
     *
     * ## 这条守的是「显式声明」，不是「没它就不工作」
     *
     * 实测（B5-15）：把它从注册列表删掉后，浏览器里 `axisPointer.link`
     * **仍然生效** —— `TooltipComponent` 把它当依赖一起装了。
     * 显式注册的价值是「这条依赖有名字、能被 grep 到」：将来若有人去掉
     * tooltip（做纯静态图），`link` 会在无提示的情况下失效，
     * 而没人会想到去查「tooltip 顺带带了 axisPointer」。
     *
     * 所以这条测试挡的是「有人觉得多余就顺手删了」。 */
    const path = resolve(__dirname, "../src/composables/useECharts.ts");
    const source = readFileSync(path, "utf8");
    const useBlock = source.slice(source.indexOf("echarts.use(["));
    const listEnd = useBlock.indexOf("]);");
    const list = useBlock.slice(0, listEnd);
    expect(list).toContain("AxisPointerComponent");
    // 也必须真的 import 了（只写进 use 列表会得到一个 undefined 且不报错）
    expect(source).toContain('from "echarts/components"');
    expect(source.match(/^\s*AxisPointerComponent,$/gm)?.length ?? 0).toBeGreaterThanOrEqual(2);
  });
});
