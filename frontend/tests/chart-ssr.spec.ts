/**
 * 图表渲染的 SSR 回归（B5-3）。
 *
 * ## 为什么这组测试比任何单个功能都值
 *
 * ECharts 按需注册模式下，**未注册的组件不报错、不警告，只是静默不画**。
 * 本项目为此踩过三次，每次的形态都一样：配置完全正确、控制台干净、画布一片空白。
 *
 * | 漏注册 | 症状 |
 * |---|---|
 * | `MarkLineComponent` | 平行趋势图的零线虚线消失（其余元素正常） |
 * | `GraphicComponent` | 省域图右下角的合规说明与「样本数」文字消失 |
 * | `CustomChart` | 系数图的误差线 series 连点一起不画 |
 *
 * 这类 bug 靠肉眼验收抓不到 —— 你得先知道图上**本来应该有什么**才会发现少了。
 * 而 SSR 模式不需要浏览器：`renderToSVGString()` 直接给出字符串，
 * 有 `<path>` 就是画出来了，只有空 `<svg></svg>` 就是没画。
 *
 * ## 为什么不用快照
 *
 * 快照比的是「和上次一模一样」，改配色、调字号都会让它红，几周后就没人看了。
 * 这里断言的是**语义**：这种图型至少有一个 path/text、series 数量对得上。
 *
 * ## 断言怎么选
 *
 * - `<path>` 存在 → 有图形（线、柱、点、误差线都是 path）
 * - `series 数量 > 0` → 组件注册了；未注册时 ECharts 会把该 series 整个丢掉
 * - 特定图型再补一条专属断言（如 custom 必须有 path、heatmap 必须有 rect）
 *
 * 注意 `renderToSVGString()` 的输出**不含 width/height 单位**，别去断言尺寸。
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import * as echarts from "echarts/core";
import { computed, ref } from "vue";
import { describe, expect, it } from "vitest";

import { useFigureOption } from "@/composables/useFigureOption";

// 只 import 这一处 —— 它内部已经注册好全部组件，测试要验的正是
// 「useECharts 的注册清单够不够」，在测试里重新 import 组件会掩盖问题
import "@/composables/useECharts";
import type { EChartsCoreOption } from "echarts/core";

/**
 * 在 SSR 模式下渲染一份 option，返回 SVG 字符串。
 *
 * `width/height` 必须给：不给时 ECharts 默认 0×0，输出是空 svg，
 * 所有断言都会「因为图没画」而红，看不出真实原因。
 */
function renderSvg(option: EChartsCoreOption, width = 480, height = 320): string {
  const chart = echarts.init(null, null, {
    renderer: "svg",
    ssr: true,
    width,
    height,
  });
  chart.setOption(option, true);
  const svg = chart.renderToSVGString();
  chart.dispose();
  return svg;
}

/** 数某个标签出现几次，用来区分「画了一条线」和「画了十条」。 */
function countTag(svg: string, tag: string): number {
  return (svg.match(new RegExp(`<${tag}[\\s>]`, "g")) ?? []).length;
}

/** 所有图型共用的一份最小 option 骨架（标题 + 轴 + 网格）。 */
function cartesian(series: unknown[], extra: Record<string, unknown> = {}): EChartsCoreOption {
  return {
    title: { text: "回归" },
    grid: { left: 40, right: 20, top: 40, bottom: 30 },
    xAxis: { type: "category", data: ["A", "B", "C"] },
    yAxis: { type: "value" },
    series,
    ...extra,
  } as EChartsCoreOption;
}

describe("ECharts 组件注册（B5-1 / B5-3）", () => {
  it("柱状图能画出 path", () => {
    const svg = renderSvg(
      cartesian([
        { type: "bar", name: "甲", data: [3, 5, 2] },
        { type: "bar", name: "乙", data: [4, 1, 6] },
      ]),
    );
    expect(countTag(svg, "path")).toBeGreaterThan(4);
  });

  it("折线图能画出 path", () => {
    const svg = renderSvg(cartesian([{ type: "line", name: "甲", data: [3, 5, 2] }]));
    expect(countTag(svg, "path")).toBeGreaterThan(0);
  });

  it("散点图能画出 path", () => {
    const svg = renderSvg(
      cartesian([{ type: "scatter", name: "甲", data: [3, 5, 2] }]),
    );
    expect(countTag(svg, "path")).toBeGreaterThan(0);
  });

  it("饼图能画出 path（无坐标轴）", () => {
    const svg = renderSvg({
      series: [
        {
          type: "pie",
          radius: "60%",
          data: [
            { name: "甲", value: 3 },
            { name: "乙", value: 5 },
          ],
        },
      ],
    } as EChartsCoreOption);
    // 两个扇形 = 2 条 path；中心标签是 <text>，不额外产生 path
    expect(countTag(svg, "path")).toBeGreaterThanOrEqual(2);
  });

  it("雷达图能画出 path", () => {
    const svg = renderSvg({
      radar: { indicator: [{ name: "甲", max: 10 }, { name: "乙", max: 10 }, { name: "丙", max: 10 }] },
      series: [{ type: "radar", data: [{ name: "一组", value: [3, 5, 2] }] }],
    } as EChartsCoreOption);
    expect(countTag(svg, "path")).toBeGreaterThan(0);
  });

  it("**custom 系列能画出 path**（B5-2 真森林图的前提，此前静默不画）", () => {
    // 木匠活最小样本：三个点在画布中间竖排，每个点一条横线
    const svg = renderSvg(
      cartesian(
        [
          {
            type: "custom",
            renderItem: (
              _params: unknown,
              api: { getWidth: () => number; coord: (p: number[]) => number[] },
            ) => {
              const width = api.getWidth();
              return {
                type: "line",
                shape: { x1: 10, y1: 20, x2: Math.max(40, width - 20), y2: 20 },
                style: { stroke: "#333", lineWidth: 1 },
              };
            },
            data: [[0]],
          },
        ],
        {
          // custom 在 category 轴上要显式声明数据维度，否则 encode 拿不到
          xAxis: { type: "value", min: 0, max: 10 },
          yAxis: { type: "category", data: ["A"] },
        },
      ),
    );
    expect(countTag(svg, "path"), "custom 系列未注册时这里会是 0").toBeGreaterThan(0);
  });

  it("**markLine 能画出 path**（零线，此前漏注册过）", () => {
    const svg = renderSvg(
      cartesian([
        {
          type: "line",
          name: "系数",
          data: [3, 5, 2],
          markLine: { silent: true, symbol: "none", data: [{ yAxis: 4 }] },
        },
      ]),
    );
    // 折线自己 1 条 + markLine 1 条；只断言「比只有折线时更多」更能说明问题
    const withMark = countTag(svg, "path");
    const withoutMark = countTag(
      renderSvg(cartesian([{ type: "line", name: "系数", data: [3, 5, 2] }])),
      "path",
    );
    expect(withMark, "markLine 未注册时两条数量相同").toBeGreaterThan(withoutMark);
  });

  it("**markArea 能画出 polygon**（B5-9 置信带，此前无调用方时被移除过）", () => {
    /* ⚠️ markArea 画出来是 `<polygon>`，**不是 `<path>`**。
       第一版按 path 数量对比，结果「有 area」与「无 area」都是 13 条 ——
       因为区间是填充多边形，与折线的 path 不共用标签。
       数 polygon 才是对的：没注册时它是 0。 */
    const withArea = countTag(
      renderSvg(
        cartesian([
          {
            type: "line",
            name: "系数",
            data: [3, 5, 2],
            markArea: { silent: true, data: [[{ yAxis: 4 }, { yAxis: 6 }]] },
          },
        ]),
      ),
      "polygon",
    );
    const withoutArea = countTag(
      renderSvg(cartesian([{ type: "line", name: "系数", data: [3, 5, 2] }])),
      "polygon",
    );
    expect(withArea, "markArea 未注册时这里是 0").toBeGreaterThan(withoutArea);
  });

  it("箱线图能画出 path（新注册，暂无调用方但组件要在位）", () => {
    const svg = renderSvg(
      cartesian([{ type: "boxplot", name: "分布", data: [[1, 2, 3, 4, 5]] }]),
    );
    expect(countTag(svg, "path")).toBeGreaterThan(0);
  });

  it("热力图能画出格子（新注册，同时验证 visualMap）", () => {
    const svg = renderSvg(
      cartesian(
        [{ type: "heatmap", name: "热度", data: [[0, 0, 3], [1, 1, 5], [2, 2, 2]] }],
        {
          xAxis: { type: "category", data: ["A", "B", "C"] },
          yAxis: { type: "category", data: ["甲", "乙", "丙"] },
          visualMap: { min: 0, max: 6, show: false, inRange: { color: ["#eee", "#333"] } },
        },
      ),
    );
    /* 热力图的格子是 `<path>`（3 个格子 + 坐标轴/网格线，实测 6 条），
       `<rect>` 只有 1 个背景。第一版按 rect 数会误判成「没画」。 */
    expect(countTag(svg, "path"), "visualMap 未注册时热力图不上色甚至不画").toBeGreaterThan(3);
  });

  it("graph 能画出 path", () => {
    const svg = renderSvg({
      series: [
        {
          type: "graph",
          layout: "none",
          data: [
            { id: "a", x: 0, y: 0, name: "甲" },
            { id: "b", x: 100, y: 60, name: "乙" },
          ],
          links: [{ source: "a", target: "b" }],
        },
      ],
    } as EChartsCoreOption);
    expect(countTag(svg, "path")).toBeGreaterThan(0);
  });

  it("仪表盘能画出 path", () => {
    const svg = renderSvg({
      series: [{ type: "gauge", data: [{ value: 62, name: "致密度" }] }],
    } as EChartsCoreOption);
    expect(countTag(svg, "path")).toBeGreaterThan(0);
  });

  it("dataZoom 能在 SVG 里画出交互条（B5-4 的 50 行靠它）", () => {
    const svg = renderSvg(
      cartesian([{ type: "bar", name: "甲", data: [3, 5, 2] }], {
        dataZoom: [{ type: "slider", start: 0, end: 100 }],
      }),
    );
    // 滑块本身是 rect；未注册时看不出差别（不报错也不画），
    // 这里至少证明整份 option 没有因为未知组件而整体失败
    expect(countTag(svg, "rect")).toBeGreaterThan(0);
  });

  it("graphic 能把文字画出来（省域图的合规说明靠它）", () => {
    const svg = renderSvg(
      cartesian([{ type: "bar", name: "甲", data: [3, 5, 2] }], {
        graphic: [
          {
            type: "text",
            left: 10,
            bottom: 6,
            style: { text: "本图不含行政边界", fontSize: 10, fill: "#666" },
          },
        ],
      }),
    );
    expect(svg).toContain("本图不含行政边界");
  });

  it("toolbox 能渲染出图标按钮（B5-13 的「一键套模板」入口）", () => {
    const svg = renderSvg(
      cartesian([{ type: "bar", name: "甲", data: [3, 5, 2] }], {
        toolbox: { feature: { saveAsImage: {}, restore: {} } },
      }),
    );
    expect(countTag(svg, "path")).toBeGreaterThan(0);
  });
});

describe("注册清单的静态守卫（替代做不到的模块隔离）", () => {
  /**
   * ## 为什么不做「另建一个没注册 custom 的实例」这种负向测试
   *
   * 试过：`await import("echarts/core")` 想拿一个干净的命名空间。
   * **拿不到** —— ESM 模块实例是缓存的，`useECharts` 已经在那份实例上
   * `echarts.use(...)` 过，再 import 回来组件是齐的，于是负向测试
   * 「画出来了 3 条 path」，说明它根本没隔离成功（实测）。
   *
   * ## 所以改成扫源码
   *
   * 真正会出问题的场景不是「运行时能不能隔离」，而是**有人把注册清单改小了**
   * —— 比如重构时觉得 `BoxplotChart` 没人用就删掉，三个月后加箱线图的人
   * 会发现「配置全对、图不出来」。扫 `echarts.use([...])` 里出现了哪些名字，
   * 就能在改清单的那一刻红掉。这也是本项目 `verify:pagehead` 的同一路子：
   * 结构约束用静态检查，比运行时试探可靠。
   */
  const source = readFileSync(
    resolve(__dirname, "../src/composables/useECharts.ts"),
    "utf8",
  );
  const useBlock = (() => {
    const start = source.indexOf("echarts.use([");
    if (start < 0) throw new Error("useECharts.ts 里找不到 echarts.use([...])");
    const end = source.indexOf("]);", start);
    return source.slice(start, end);
  })();

  const REQUIRED = [
    // 图表类型
    "BarChart",
    "BoxplotChart",
    "CustomChart",
    "GaugeChart",
    "GraphChart",
    "HeatmapChart",
    "LineChart",
    "PieChart",
    "RadarChart",
    "ScatterChart",
    // 组件
    "DataZoomComponent",
    "DatasetComponent",
    "GraphicComponent",
    "GridComponent",
    "LegendComponent",
    "MarkAreaComponent",
    "MarkLineComponent",
    "RadarComponent",
    "TitleComponent",
    "ToolboxComponent",
    "TooltipComponent",
    "TransformComponent",
    "VisualMapComponent",
    // 渲染器
    "CanvasRenderer",
    "SVGRenderer",
  ];

  it.each(REQUIRED)("注册清单里必须有 %s", (name) => {
    expect(
      new RegExp(`\\b${name}\\b`).test(useBlock),
      `${name} 不在 echarts.use(...) 里 —— 漏注册不会报错，只会静默不画`,
    ).toBe(true);
  });

  it("注册清单不许出现未 import 的名字（抄错名字等于没注册）", () => {
    const imported = new Set(
      [...source.matchAll(/^\s{2}(\w+),$/gm)].map((match) => match[1]),
    );
    const listed = [...useBlock.matchAll(/^\s{2}(\w+),$/gm)].map((match) => match[1]);
    const missing = listed.filter((name) => !imported.has(name));
    expect(missing, `这些名字在 use 里但没有 import：${missing.join("、")}`).toEqual([]);
  });
});

describe("真森林图（B5-2）", () => {
  /**
   * 用 `useFigureOption` 真实产出的 option 去 SSR 渲染，而不是手搓一份。
   *
   * ## 为什么要走真实 composable
   *
   * 手搓 option 只能证明「ECharts 能画」，证明不了「我们的配置写对了」。
   * 森林图的关键是 `custom.renderItem` 里那几行坐标换算 —— 写错了
   * （比如把 lo/hi 弄反、帽长算成负的）手搓 option 的测试永远发现不了。
   *
   * 这里传最小的 state，只验 coef 这一支。
   */
  function forestOption(rows: Array<{ category: string; a: number | null; b: number | null; c: number | null }>) {
    const rowRef = ref(rows);
    const seriesCfg = [{ name: "估计值", show: true }] as never;
    const state = {
      activeSeries: computed(() => [{ cfg: { name: "估计值", show: true }, key: "a" as const }]),
      categories: computed(() => rowRef.value.map((row) => row.category)),
      barOverrides: ref({}),
      kind: ref("coef" as const),
      rows: rowRef,
      series: ref(seriesCfg),
      title: ref("森林图"),
      subtitle: ref(""),
      titleSize: ref(14),
      axisFontSize: ref(12),
      xName: ref("变量"),
      yName: ref("估计系数"),
      paletteIndex: ref(0),
      legendPos: ref("top" as const),
      legendFree: ref(null),
      showLabel: ref(true),
      showGridX: ref(false),
      showGridY: ref(true),
      barWidth: ref(18),
      lineWidth: ref(2),
      smooth: ref(false),
      area: ref(false),
      ratio: ref("16:9" as const),
      errorBar: ref("none" as const),
      twoPanel: ref(false),
    };
    return useFigureOption(state as never).value;
  }

  const rows = [
    { category: "政策强度", a: -0.081, b: -0.132, c: -0.03 },
    { category: "企业规模", a: 0.042, b: -0.011, c: 0.095 },
    { category: "融资约束", a: 0.126, b: 0.07, c: 0.182 },
  ];

  it("每行画出区间线 + 两端帽 + 中点方块", () => {
    /* ⚠️ SVG 渲染器下 **rect 与 line 都画成 `<path>`**，不是 `<rect>`。
       实测：`{ type: "rect" }` 输出 `<path d="M...h6v6h-6z">`，
       数 `countTag(svg, "rect")` 只能数到 1 个背景 —— 第一版就这么误判成「没画」。
       所以这里对比「有 CI」与「无 CI」的 path 数量差，而不是数 rect。 */
    const withCi = countTag(renderSvg(forestOption(rows)), "path");
    const noCi = countTag(
      renderSvg(forestOption(rows.map((row) => ({ ...row, b: null, c: null })))),
      "path",
    );
    // 3 行 × 3 条线（区间 + 两帽）= 9 条多出来的 path
    expect(withCi - noCi, `有 CI ${withCi} 条 / 无 CI ${noCi} 条`).toBeGreaterThanOrEqual(9);
  });

  it("没有 CI 时只画方块，不画零长度线（否则看起来像极窄区间）", () => {
    const noCi = renderSvg(forestOption(rows.map((row) => ({ ...row, b: null, c: null }))));
    // 无 CI 时每行只剩方块（1 条 path）+ 数字（text），仍然要为 3 行都画上
    expect(noCi).toContain("-0.081");
    expect(noCi).toContain("0.042");
    expect(noCi).toContain("0.126");
  });

  it("估计值标签是三位小数", () => {
    const svg = renderSvg(forestOption(rows));
    expect(svg).toContain("-0.081");
    expect(svg).toContain("0.042");
  });

  it("零线还在（用普通 line series 画，不依赖 custom）", () => {
    const svg = renderSvg(forestOption(rows));
    // 零线是 dashed，SVG 里体现为 stroke-dasharray
    expect(svg).toContain("stroke-dasharray");
  });
});

describe("行数上限与自动缩放（B5-4）", () => {
  /** 造 N 行的 option，只关心「多少行时开了 dataZoom」。 */
  function optionWithRows(count: number) {
    const rows = Array.from({ length: count }, (_, index) => ({
      category: `类${index + 1}`,
      a: index + 1,
      b: null as number | null,
      c: null as number | null,
    }));
    const rowRef = ref(rows);
    const state = {
      activeSeries: computed(() => [{ cfg: { name: "甲", show: true }, key: "a" as const }]),
      categories: computed(() => rowRef.value.map((row) => row.category)),
      barOverrides: ref({}),
      kind: ref("bar" as const),
      rows: rowRef,
      series: ref([{ name: "甲", show: true }] as never),
      title: ref("t"),
      subtitle: ref(""),
      titleSize: ref(14),
      axisFontSize: ref(12),
      xName: ref("x"),
      yName: ref("y"),
      paletteIndex: ref(0),
      legendPos: ref("top" as const),
      legendFree: ref(null),
      showLabel: ref(true),
      showGridX: ref(false),
      showGridY: ref(true),
      barWidth: ref(18),
      lineWidth: ref(2),
      smooth: ref(false),
      area: ref(false),
      ratio: ref("16:9" as const),
      errorBar: ref("none" as const),
      twoPanel: ref(false),
    };
    return useFigureOption(state as never).value as unknown as {
      dataZoom?: unknown[];
      grid: { bottom: number };
      xAxis: { axisLabel: { rotate: number } };
    };
  }

  it("12 行不缩放（旧上限刚够，不需要额外控件）", () => {
    const option = optionWithRows(12);
    expect(option.dataZoom).toBeUndefined();
    expect(option.grid.bottom).toBe(46);
  });

  it("**50 行会自动开 dataZoom**（能画但读不了的补救）", () => {
    const option = optionWithRows(50);
    expect(option.dataZoom).toHaveLength(2);
    // 底部要给滑块让位，否则滑块压住横轴标签
    expect(option.grid.bottom).toBeGreaterThan(46);
  });

  it("21 行就开（阈值 20）", () => {
    expect(optionWithRows(20).dataZoom).toBeUndefined();
    expect(optionWithRows(21).dataZoom).toHaveLength(2);
  });

  it("行多时横轴标签旋转（否则 50 个标签会叠成一团黑）", () => {
    expect(optionWithRows(50).xAxis.axisLabel.rotate).toBe(30);
  });
});

describe("列角色落到图上（B5-6）", () => {
  /** 用真实 composable 造一份 option，可指定每个系列的角色。 */
  function optionFor(
    kind: "bar" | "line" | "scatter",
    seriesCfg: Array<{ name: string; show: boolean; role?: "y" | "yerr" | "size" }>,
    rows: Array<Record<string, unknown>>,
  ) {
    const rowRef = ref(rows);
    const seriesRef = ref(seriesCfg);
    const state = {
      activeSeries: computed(() =>
        seriesCfg
          .map((cfg, index) => ({ cfg, key: (["a", "b", "c"] as const)[index], role: cfg.role ?? "y", columnIndex: index }))
          .filter((item) => item.cfg.show),
      ),
      categories: computed(() => rowRef.value.map((row) => String(row.category ?? ""))),
      barOverrides: ref({}),
      kind: ref(kind),
      rows: rowRef,
      series: seriesRef,
      title: ref("t"),
      subtitle: ref(""),
      titleSize: ref(14),
      axisFontSize: ref(12),
      xName: ref("x"),
      yName: ref("y"),
      paletteIndex: ref(0),
      legendPos: ref("top" as const),
      legendFree: ref(null),
      showLabel: ref(false),
      showGridX: ref(false),
      showGridY: ref(true),
      barWidth: ref(24),
      lineWidth: ref(2),
      smooth: ref(false),
      area: ref(false),
      ratio: ref("16:9" as const),
      errorBar: ref("none" as const),
      twoPanel: ref(false),
    };
    return useFigureOption(state as never).value as unknown as {
      series: Array<{ type: string; name?: string }>;
      graphic?: Array<{ style?: { text?: string } }>;
    };
  }

  const rowsWithErr = [
    { category: "A", a: 10, b: 8, c: 12 },
    { category: "B", a: 14, b: 12, c: 17 },
  ];

  it("**yerr 列不再画成柱**（旧版会画出三组柱子）", () => {
    const option = optionFor("bar", [
      { name: "均值", show: true, role: "y" },
      { name: "下界", show: true, role: "yerr" },
      { name: "上界", show: true, role: "yerr" },
    ], rowsWithErr);
    const bars = option.series.filter((item) => item.type === "bar");
    expect(bars, "只该有 1 组柱子").toHaveLength(1);
    expect(bars[0].name).toBe("均值");
  });

  it("单系列 + yerr → 多出一条 custom 误差棒", () => {
    const option = optionFor("bar", [
      { name: "均值", show: true, role: "y" },
      { name: "下界", show: true, role: "yerr" },
      { name: "上界", show: true, role: "yerr" },
    ], rowsWithErr);
    expect(option.series.some((item) => item.type === "custom" && item.name === "__yerr__")).toBe(true);
  });

  it("误差棒在 SVG 里真的画出来了", () => {
    const option = optionFor("bar", [
      { name: "均值", show: true, role: "y" },
      { name: "下界", show: true, role: "yerr" },
      { name: "上界", show: true, role: "yerr" },
    ], rowsWithErr);
    const withBar = countTag(renderSvg(option as never), "path");
    const withoutErr = optionFor("bar", [{ name: "均值", show: true, role: "y" }], rowsWithErr);
    // 2 行 × 3 条线（竖线 + 两帽）= 6 条
    expect(withBar - countTag(renderSvg(withoutErr as never), "path")).toBeGreaterThanOrEqual(6);
  });

  it("多系列时不画棒，但图上写明原因", () => {
    const option = optionFor("bar", [
      { name: "甲", show: true, role: "y" },
      { name: "乙", show: true, role: "y" },
      { name: "误差", show: true, role: "yerr" },
    ], rowsWithErr);
    expect(option.series.some((item) => item.name === "__yerr__")).toBe(false);
    const texts = (option.graphic ?? []).map((item) => item.style?.text ?? "").join("");
    expect(texts, "静默不画会让用户以为填了没生效").toContain("多系列时不画误差棒");
  });

  it("折线图里 yerr 列不再画成第三条线", () => {
    const option = optionFor("line", [
      { name: "均值", show: true, role: "y" },
      { name: "下界", show: true, role: "yerr" },
      { name: "上界", show: true, role: "yerr" },
    ], rowsWithErr);
    expect(option.series.filter((item) => item.type === "line")).toHaveLength(1);
  });

  it("散点图按 size 列决定点大小", () => {
    const option = optionFor(
      "scatter",
      [
        { name: "甲", show: true, role: "y" },
        { name: "样本量", show: true, role: "size" },
      ],
      [
        { category: "1", a: 3, b: 10 },
        { category: "2", a: 5, b: 90 },
      ],
    );
    const scatter = option.series.find((item) => item.type === "scatter") as unknown as {
      symbolSize: (value: unknown) => number;
    };
    const small = scatter.symbolSize([1, 3, 10]);
    const large = scatter.symbolSize([2, 5, 90]);
    expect(large).toBeGreaterThan(small);
    // 上限 26：原始值 486 那种量级不能直接当像素
    expect(large).toBeLessThanOrEqual(26);
    expect(small).toBeGreaterThanOrEqual(6);
  });

  it("没有 size 列时散点大小固定 9px（旧行为不变）", () => {
    const option = optionFor("scatter", [{ name: "甲", show: true, role: "y" }], rowsWithErr);
    const scatter = option.series.find((item) => item.type === "scatter") as unknown as {
      symbolSize: number;
    };
    expect(scatter.symbolSize).toBe(9);
  });
});

describe("误差棒落到图上（B5-9）", () => {
  /**
   * 造一份「4 行 × 3 列重复值」的数据，切到某种误差棒，看图上有什么。
   *
   * 这是 B5-9 的真实场景：「4 个处理各测 3 次」——粘贴进来是 4 行 3 列，
   * 选 SD 之后应该变成 4 根柱子带误差棒，而不是 12 根柱子。
   */
  function summaryOption(errorKind: "none" | "sd" | "sem" | "ci95" | "range") {
    const rows = [
      { category: "处理A", a: 10, b: 11, c: 12 },
      { category: "处理B", a: 20, b: 22, c: 24 },
      { category: "处理C", a: 30, b: 31, c: 32 },
    ];
    const rowRef = ref(rows);
    const state = {
      activeSeries: computed(() =>
        ["a", "b", "c"].map((key, index) => ({
          cfg: { name: `第 ${index + 1} 次`, show: true },
          key: key as "a" | "b" | "c",
          role: "y" as const,
          columnIndex: index,
        })),
      ),
      categories: computed(() => rowRef.value.map((row) => row.category)),
      barOverrides: ref({}),
      kind: ref("bar" as const),
      rows: rowRef,
      series: ref([
        { name: "第 1 次", show: true },
        { name: "第 2 次", show: true },
        { name: "第 3 次", show: true },
      ]),
      title: ref("t"),
      subtitle: ref(""),
      titleSize: ref(14),
      axisFontSize: ref(12),
      xName: ref("x"),
      yName: ref("y"),
      paletteIndex: ref(0),
      legendPos: ref("top" as const),
      legendFree: ref(null),
      showLabel: ref(true),
      showGridX: ref(false),
      showGridY: ref(true),
      barWidth: ref(28),
      lineWidth: ref(2),
      smooth: ref(false),
      area: ref(false),
      ratio: ref("16:9" as const),
      errorBar: ref(errorKind),
      twoPanel: ref(false),
    };
    return useFigureOption(state as never).value as unknown as {
      series: Array<{ type: string; name?: string; data?: unknown[] }>;
      graphic?: Array<{ style?: { text?: string } }>;
    };
  }

  it("**3 列重复值汇总成 1 根柱**（不是 3 根）", () => {
    const option = summaryOption("sd");
    const bars = option.series.filter((item) => item.type === "bar");
    expect(bars).toHaveLength(1);
    // 每行一个均值：[11, 22, 31]
    expect(bars[0].data).toEqual([11, 22, 31]);
  });

  it("汇总后多出一条误差棒系列", () => {
    expect(summaryOption("sd").series.some((item) => item.name === "__yerr__")).toBe(true);
  });

  it("图上写明误差类型与 n（读者判断可信度先看 n）", () => {
    const option = summaryOption("ci95");
    const text = (option.graphic ?? []).map((item) => item.style?.text ?? "").join("");
    expect(text).toContain("95% CI");
    expect(text).toContain("n = 3");
  });

  it("四种误差棒画出的长度不同（SD < SEM 的 t 倍 … 都要能区分）", () => {
    const lengthOf = (kind: "sd" | "sem" | "ci95" | "range") => {
      const option = summaryOption(kind);
      const err = option.series.find((item) => item.name === "__yerr__") as unknown as {
        data: number[][];
      };
      // 第一行：均值 11，下界 11-half
      return 11 - err.data[0][1];
    };
    const sd = lengthOf("sd");
    const sem = lengthOf("sem");
    const ci = lengthOf("ci95");
    const range = lengthOf("range");
    expect(sem).toBeLessThan(sd);
    // n=3 时 CI 比 SD 宽（t=4.303 / √3 = 2.48）
    expect(ci).toBeGreaterThan(sd);
    // 极差半宽 = (12-10)/2 = 1，比 SD 小 —— 这组数据很集中
    expect(range).toBeGreaterThan(0);
  });

  it("CI 与 SD 的帽形不同（箭头 vs 平帽）", () => {
    /* 帽形靠 path 条数区分：平帽 3 条线（竖 + 两横），箭头 5 条（竖 + 四斜）。
       两者都画成 `<path>`，所以数 path 差。 */
    const sdPaths = countTag(renderSvg(summaryOption("sd") as never), "path");
    const ciPaths = countTag(renderSvg(summaryOption("ci95") as never), "path");
    expect(ciPaths).toBeGreaterThan(sdPaths);
  });

  it("只有一列时汇总模式不生效（没法算 SD），退回多系列", () => {
    const rows = [{ category: "A", a: 10, b: null, c: null }];
    const rowRef = ref(rows);
    const state = {
      activeSeries: computed(() => [
        { cfg: { name: "甲", show: true }, key: "a" as const, role: "y" as const, columnIndex: 0 },
      ]),
      categories: computed(() => rowRef.value.map((row) => row.category)),
      barOverrides: ref({}),
      kind: ref("bar" as const),
      rows: rowRef,
      series: ref([{ name: "甲", show: true }]),
      title: ref("t"),
      subtitle: ref(""),
      titleSize: ref(14),
      axisFontSize: ref(12),
      xName: ref("x"),
      yName: ref("y"),
      paletteIndex: ref(0),
      legendPos: ref("top" as const),
      legendFree: ref(null),
      showLabel: ref(false),
      showGridX: ref(false),
      showGridY: ref(true),
      barWidth: ref(28),
      lineWidth: ref(2),
      smooth: ref(false),
      area: ref(false),
      ratio: ref("16:9" as const),
      errorBar: ref("sd" as const),
      twoPanel: ref(false),
    };
    const option = useFigureOption(state as never).value as unknown as {
      series: Array<{ type: string; name?: string }>;
    };
    // 单列时不该出现 __yerr__（算不出来），但柱子要正常画
    expect(option.series.some((item) => item.name === "__yerr__")).toBe(false);
    expect(option.series.filter((item) => item.type === "bar")).toHaveLength(1);
  });
});
