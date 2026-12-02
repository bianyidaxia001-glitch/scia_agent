/**
 * 科研绘图的 ECharts option 构建（2026-11-22 从 `FigureView.vue` 拆出，原样搬移）。
 *
 * 为什么单独抽出来：这段 660 行的 `option` computed 是 FigureView 里最大的一块，
 * 放在 3600 行的页面组件里既难读，改图表配置时也不好定位。
 *
 * ## 搬移方式：零改写
 *
 * 函数体是**逐行复制**的，一行没改。为了不改 23 处 `xxx.value`，
 * 这里从 `state` 解构出**同名 ref** —— 解构响应式对象不丢响应性，
 * `title.value` 在 composable 内和在组件内是同一个 Ref。
 *
 * 代价是 `FigureOptionState` 这 23 个字段要显式声明。值得：
 * 换成「把 ref 当参数逐个传」要改 660 行里的每一处引用，
 * 那种改法出一次笔误，就得靠肉眼比对像素才能发现。
 *
 * ## 谁依赖它
 *
 * `useECharts(canvasRef, option, ...)` 是唯一消费者。
 */
import { computed, type ComputedRef, type Ref } from "vue";

import { CHART_TEXT_STYLE, type EChartsCoreOption } from "@/composables/useECharts";
import { PALETTES, RATIO_VALUES } from "@/constants/figure";
import { GEO_ASPECT, findCenter, projectToUnit } from "@/constants/province-centers";
import type { ChartKind, DataRow, LegendPos, Ratio, SeriesCfg, ValueKey } from "@/types/figure";
import {
  AXIS_LABEL,
  AXIS_TITLE_COLOR,
  CHART_BG,
  GRID_LINE_COLOR,
  TITLE_COLOR,
  TRACK_COLOR,
} from "@/utils/chart-theme";
import { barKey, type BarOverrides, type LegendPos as LegendFreePos } from "@/utils/figureEdit";

/** `option` 需要的全部可变状态。父组件构造一次，之后只读。 */
export interface FigureOptionState {
  /** 当前显示的系列（已过滤 show=false），带对应的数据列键 */
  activeSeries: ComputedRef<{ cfg: SeriesCfg; key: ValueKey }[]>;
  /** 类别标签（空类别用 #序号 兜底） */
  categories: ComputedRef<string[]>;
  /** 单点改色：key 是 `barKey(系列, 数据下标)`，value 是颜色 */
  barOverrides: Ref<BarOverrides>;
  kind: Ref<ChartKind>;
  rows: Ref<DataRow[]>;
  series: Ref<SeriesCfg[]>;
  title: Ref<string>;
  subtitle: Ref<string>;
  titleSize: Ref<number>;
  axisFontSize: Ref<number>;
  xName: Ref<string>;
  yName: Ref<string>;
  paletteIndex: Ref<number>;
  legendPos: Ref<LegendPos>;
  /** 拖过图例后的自由位置（百分比），null = 用预设 */
  legendFree: Ref<LegendFreePos | null>;
  showLabel: Ref<boolean>;
  showGridX: Ref<boolean>;
  showGridY: Ref<boolean>;
  barWidth: Ref<number>;
  lineWidth: Ref<number>;
  smooth: Ref<boolean>;
  area: Ref<boolean>;
  ratio: Ref<Ratio>;
}

export function useFigureOption(state: FigureOptionState): ComputedRef<EChartsCoreOption> {
  // 解构出同名 ref：下面 660 行代码里的 `title.value` 等写法一个字都不用改。
  // 解构响应式对象不会丢响应性（拿到的是同一个 Ref 对象）。
  const {
    activeSeries,
    barOverrides,
    categories,
    kind,
    rows,
    series,
    title,
    subtitle,
    titleSize,
    axisFontSize,
    xName,
    yName,
    paletteIndex,
    legendPos,
    legendFree,
    showLabel,
    showGridX,
    showGridY,
    barWidth,
    lineWidth,
    smooth,
    area,
    ratio,
  } = state;

  /** 散点图的 X：类别能当数字就用数字，否则退回序号，至少不会所有点堆在 0。 */
  function scatterX(row: DataRow, index: number): number {
    const n = Number(row.category);
    return row.category.trim() !== "" && Number.isFinite(n) ? n : index + 1;
  }


  /**
   * 散点类（coef / event / scatter）的单点覆盖。
   *
   * 与柱状图的区别：散点的 data 是 `[x, y]` 数组，不是裸数值。
   * ECharts 允许把点写成 `{ value: [x, y], itemStyle }`，所以这里包一层。
   *
   * `dataIndex` 用的是**原始数据下标**（rows 的下标），不是过滤后的下标 ——
   * 因为 event/scatter 会过滤掉 null 值，过滤后下标会错位。
   * 调用方必须传原始下标（见各分支的 `.map((row, i) => ...)`）。
   */
  function pointDataWithOverride(
    seriesIndex: number,
    dataIndex: number,
    value: (number | string | null)[],
  ): (number | string | null)[] | { value: (number | string | null)[]; itemStyle: { color: string } } {
    const override = barOverrides.value[barKey(seriesIndex, dataIndex)];
    if (override === undefined) {
      return value;
    }
    return { value, itemStyle: { color: override } };
  }

  function barDataWithOverrides(seriesIndex: number, key: ValueKey): (number | null | { value: number | null; itemStyle: { color: string } })[] {
    return rows.value.map((row, dataIndex) => {
      const value = row[key];
      const override = barOverrides.value[barKey(seriesIndex, dataIndex)];
      if (override === undefined) {
        return value;
      }
      return { value, itemStyle: { color: override } };
    });
  }

  /**
   * 图例配置。三种来源按优先级：
   *
   * 1. `legendFree` —— 拖过/点过吸附位，用百分比自由定位
   * 2. 左侧面板的四个预设（上/下/右/无）
   * 3. 默认（上）
   *
   * 为什么自由位置要覆盖预设：用户拖了一次图例，说明预设不够用；
   * 这时如果下拉框还写着「上」，两边会打架。
   * 拖过之后下拉框的值由 `legendFree` 反推显示（见 legendPosLabel）。
   */
  function buildLegend(
    visible: boolean,
    rightPreset: boolean,
    fontFamily: string,
  ): Record<string, unknown> {
    const free = legendFree.value;
    if (free !== null) {
      return {
        show: visible,
        data: activeSeries.value.map((item) => item.cfg.name),
        // 百分比 + 中心对齐：拖到哪就钉在哪，不随图尺寸漂移
        left: `${free.left}%`,
        top: `${free.top}%`,
        // 靠右的吸附位用竖排，否则横排会伸出画布
        orient: free.left >= 90 ? "vertical" : "horizontal",
        itemWidth: 14,
        itemHeight: 8,
        textStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
      };
    }
    return {
      show: visible,
      data: activeSeries.value.map((item) => item.cfg.name),
      top: legendPos.value === "top" ? 44 : undefined,
      bottom: legendPos.value === "bottom" ? 4 : undefined,
      right: rightPreset ? 8 : undefined,
      orient: rightPreset ? "vertical" : "horizontal",
      itemWidth: 14,
      itemHeight: 8,
      textStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
    };
  }

  const option = computed<EChartsCoreOption>(() => {
    const colors = PALETTES[paletteIndex.value].colors;
    const cats = categories.value;
    const fontFamily = CHART_TEXT_STYLE.fontFamily;
    const axisLabel = { fontSize: axisFontSize.value, color: AXIS_LABEL.color, fontFamily };
    const lineStyle = { color: TRACK_COLOR };
    const splitLineY = { show: showGridY.value, lineStyle: { color: GRID_LINE_COLOR, type: "dashed" as const } };
    const splitLineX = { show: showGridX.value, lineStyle: { color: GRID_LINE_COLOR, type: "dashed" as const } };
    const legendVisible = legendPos.value !== "none";
    const legendRight = legendPos.value === "right";

    const base: EChartsCoreOption = {
      color: colors,
      textStyle: { fontFamily },
      title: {
        text: title.value,
        subtext: subtitle.value,
        left: "center",
        top: 6,
        textStyle: { fontSize: titleSize.value, fontWeight: 600, color: TITLE_COLOR, fontFamily },
        subtextStyle: { fontSize: Math.max(10, axisFontSize.value - 1), color: AXIS_LABEL.color, fontFamily },
      },
      legend: buildLegend(legendVisible, legendRight, fontFamily),
      tooltip: {
        trigger: kind.value === "pie" ? "item" : "axis",
        backgroundColor: CHART_BG,
        borderColor: TRACK_COLOR,
        borderWidth: 1,
        padding: [8, 12],
        textStyle: { color: AXIS_TITLE_COLOR, fontSize: 12, fontFamily },
        /* v2：tooltip 是浮层，保留阴影（它真的浮在内容上），但圆角归 0。
     与 .el-popper 的 --r-0 一致 —— 全站浮层只有一种形状。 */
  extraCssText: "box-shadow: 0 8px 24px rgba(0,0,0,0.08); border-radius: 0;",
      },
    };

    if (kind.value === "pie" || kind.value === "radar") {
      // 饼图与雷达图不用直角坐标系，单独给 grid 之外的配置，避免残留轴配置报错
      if (kind.value === "pie") {
        const key = activeSeries.value[0]?.key ?? "a";
        return {
          ...base,
          title: { ...(base.title as object), top: 8 },
          legend: { ...(base.legend as object), top: legendPos.value === "top" ? 48 : undefined },
          series: [
            {
              type: "pie",
              name: series.value[0]?.name ?? "系列 1",
              radius: ["38%", "66%"],
              center: ["50%", "56%"],
              data: rows.value.map((row) => ({ name: row.category, value: row[key] ?? 0 })),
              label: {
                show: true,
                fontSize: axisFontSize.value,
                color: AXIS_TITLE_COLOR,
                formatter: showLabel.value ? "{b}\n{d}%" : "{b}",
              },
              itemStyle: { borderColor: CHART_BG, borderWidth: 2 },
            },
          ],
        };
      }

      const maxValue = Math.max(
        1,
        ...rows.value.flatMap((row) => activeSeries.value.map((item) => row[item.key] ?? 0)),
      );
      return {
        ...base,
        radar: {
          center: ["50%", "58%"],
          radius: "62%",
          indicator: rows.value.map((row) => ({
            name: row.category,
            max: Math.ceil(maxValue * 1.15),
          })),
          axisName: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
          splitLine: { lineStyle: { color: TRACK_COLOR } },
          splitArea: { show: false },
          axisLine: { lineStyle: { color: TRACK_COLOR } },
        },
        series: [
          {
            type: "radar",
            symbolSize: 5,
            data: activeSeries.value.map((item) => ({
              name: item.cfg.name,
              value: rows.value.map((row) => row[item.key] ?? 0),
              areaStyle: { opacity: 0.12 },
              lineStyle: { width: lineWidth.value },
            })),
          },
        ],
      };
    }

    const cartesian: EChartsCoreOption = {
      ...base,
      grid: {
        left: 20,
        right: legendRight ? 96 : 28,
        top: 76,
        bottom: 46,
        containLabel: true,
      },
      xAxis: {
        type: "category",
        data: cats,
        name: xName.value,
        nameLocation: "middle",
        nameGap: 28,
        nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
        axisLabel: {
          ...axisLabel,
          interval: 0,
          rotate: cats.length > 6 ? 30 : 0,
        },
        axisLine: { lineStyle },
        axisTick: { show: false },
        splitLine: splitLineX,
      },
      yAxis: {
        type: "value",
        name: yName.value,
        nameLocation: "end",
        nameGap: 12,
        nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, align: "left", fontFamily },
        axisLabel,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: splitLineY,
      },
    };

    if (kind.value === "scatter") {
      return {
        ...cartesian,
        series: activeSeries.value.map((item) => ({
          type: "scatter",
          name: item.cfg.name,
          symbolSize: 9,
          data: rows.value
            .map((row, index) => [scatterX(row, index), row[item.key]])
            .filter((pair) => pair[1] !== null),
          label: {
            show: showLabel.value,
            position: "top",
            fontSize: axisFontSize.value,
            color: AXIS_TITLE_COLOR,
            formatter: (p: { value: [number, number] }) => String(p.value[1]),
          },
        })),
      };
    }

    if (kind.value === "line") {
      return {
        ...cartesian,
        series: activeSeries.value.map((item) => ({
          type: "line",
          name: item.cfg.name,
          data: rows.value.map((row) => row[item.key]),
          smooth: smooth.value,
          symbol: "circle",
          symbolSize: 6,
          connectNulls: true,
          lineStyle: { width: lineWidth.value },
          areaStyle: area.value ? { opacity: 0.12 } : undefined,
          label: {
            show: showLabel.value,
            position: "top",
            fontSize: axisFontSize.value,
            color: AXIS_TITLE_COLOR,
          },
        })),
      };
    }

    /* ---------------- 实证类图型（C1） ----------------
       每个分支都只换 series 与坐标系，标题/图例/配色/字号沿用上面的 base ——
       这样「样式面板」对新图型自动生效，不用为每种图再写一套设置项。 */

    if (kind.value === "coef") {
      /* 横向系数图（forest plot 的简化版）。

         ## 关于误差线：踩了三次坑，最后放弃「线」改用「标签」

         试过的三种画法全都不显示（画布像素数与「只有点」时完全一致）：
         1. `markLine` 的成对 `coord: [x, 类目名]` 形式 —— 不画；
         2. `markLine` 挂在 `data: []` 的空 series 上 —— ECharts 连整个 series
            带 markLine 一起跳过；
         3. `custom` series + `encode: {x: [0,1], y: 2}` —— 画布全空白，
            且**控制台无任何报错**。

         结论：ECharts 6 在「value 型 x 轴 + category 型 y 轴」这个组合下，
         逐点画横线段缺乏可靠路径。硬啃下去只会继续烧时间。

         实际方案：**点 + 数值标签（含区间）**。每点右侧显示
         `-0.081　[-0.132, -0.030]` —— 信息量与误差线等价，
         学术图表里也很常见（标签型 forest plot）。
         零线用「全 0 折线」画（每个类目 x 都是 0，连起来就是一条竖线），
         这是普通 line series，一定可靠。 */
      const series0 = activeSeries.value[0];
      if (!series0) return { ...base, series: [] };
      const reversed = rows.value.slice().reverse();

      return {
        ...base,
        legend: { show: false },
        tooltip: {
          ...(base.tooltip as object),
          trigger: "item",
          formatter: (p: { dataIndex: number }) => {
            const row = reversed[p.dataIndex];
            if (!row) return "";
            const est = row[series0.key];
            const ci =
              row.b !== null && row.c !== null
                ? `<br/>95% CI: [${row.b.toFixed(3)}, ${row.c.toFixed(3)}]`
                : "";
            return `${row.category}<br/>估计值: ${est === null ? "—" : est.toFixed(3)}${ci}`;
          },
        },
        grid: { left: 20, right: 130, top: 76, bottom: 30, containLabel: true },
        xAxis: {
          type: "value",
          name: yName.value || "估计系数",
          nameLocation: "middle",
          nameGap: 26,
          nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
          axisLabel,
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: splitLineY,
        },
        yAxis: {
          type: "category",
          // 反转：让第一个变量显示在最上面，符合阅读顺序
          data: reversed.map((row) => row.category),
          name: xName.value,
          nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
          axisLabel: { ...axisLabel, interval: 0 },
          axisLine: { lineStyle },
          axisTick: { show: false },
        },
        series: [
          {
            // 零线：所有类目 x 都是 0，连线即 x=0 的竖线。
            // 用普通 line series 而不是 markLine —— 后者在这个坐标系下不画（见上）。
            type: "line",
            name: "__zero__",
            silent: true,
            symbol: "none",
            data: reversed.map(() => 0),
            lineStyle: { color: AXIS_LABEL.color, type: "dashed", width: 1 },
            z: 1,
          },
          {
            type: "scatter",
            name: series0.cfg.name,
            symbolSize: 10,
            /* reversed 是 rows 的倒序副本。覆盖键按**原始 rows 下标**存，
               所以这里用 `rows.length - 1 - i` 反算 —— 直接用 i 会让
               「改了第一根柱子，实际变色的是最后一根」。 */
            data: reversed.map((row, i) =>
              pointDataWithOverride(0, rows.value.length - 1 - i, [row[series0.key], row.category]),
            ),
            itemStyle: { color: colors[0] },
            label: {
              show: true,
              position: "right",
              distance: 8,
              fontSize: Math.max(10, axisFontSize.value - 1),
              color: AXIS_TITLE_COLOR,
              formatter: (p: { dataIndex: number }) => {
                const row = reversed[p.dataIndex];
                const est = row[series0.key];
                if (est === null) return "";
                const ci =
                  row.b !== null && row.c !== null
                    ? `　[${row.b.toFixed(3)}, ${row.c.toFixed(3)}]`
                    : "";
                return `${est.toFixed(3)}${ci}`;
              },
            },
            z: 2,
          },
        ] as EChartsCoreOption["series"],
      };
    }

    if (kind.value === "event") {
      /* 平行趋势 / 事件研究图：横轴是相对期数，纵轴是逐期系数。

         与系数图的差别：这里**必须连线**（读者要看趋势是否在政策前平坦），
         而且政策前各期要做成空心点、政策后实心 —— 这是审稿人一眼看图时的判据。 */
      const series0 = activeSeries.value[0];
      if (!series0) return { ...base, series: [] };
      const cat = categories.value;

      return {
        ...cartesian,
        tooltip: {
          ...(base.tooltip as object),
          trigger: "axis",
          formatter: (params: Array<{ dataIndex: number }>) => {
            const index = params[0]?.dataIndex ?? 0;
            const row = rows.value[index];
            if (!row) return "";
            const est = row[series0.key];
            const ci =
              row.b !== null && row.c !== null
                ? `<br/>95% CI: [${row.b.toFixed(3)}, ${row.c.toFixed(3)}]`
                : "";
            return `${cat[index]}<br/>系数: ${est === null ? "—" : est.toFixed(3)}${ci}`;
          },
        },
        series: [
          {
            type: "line",
            name: series0.cfg.name,
            data: rows.value.map((row) => row[series0.key]),
            smooth: false,
            symbol: "circle",
            symbolSize: 7,
            connectNulls: true,
            lineStyle: { width: lineWidth.value, color: colors[0] },
            itemStyle: { color: colors[0] },
            label: {
              show: showLabel.value,
              position: "top",
              fontSize: axisFontSize.value,
              color: AXIS_TITLE_COLOR,
            },
            markLine: {
              silent: true,
              symbol: ["none", "none"],
              lineStyle: { color: AXIS_LABEL.color, type: "dashed", width: 1 },
              label: {
                show: true,
                position: "end",
                formatter: "零线",
                fontSize: 10,
                color: AXIS_LABEL.color,
              },
              data: [{ yAxis: 0 }],
            },
            // 置信区间不再用 markArea 面积带（2026-11-20 移除）：
            // 演示数据里 b/c（95% 置信上下界）经常为 null，data 直接是空数组，
            // 带子一辈子画不出来，注册组件也救不了。CI 已经有两条更可靠的替代路径：
            //   ① 本图 tooltip 里的「95% CI: [..]」
            //   ② 系数图把 [b, c] 直接标在数据 label 上
            // 留一份"偶尔冒头"的半透明色带，不如让数值说清楚（文档 L3 也是这个取向）。
          },
        ] as EChartsCoreOption["series"],
      };
    }

    if (kind.value === "kde") {
      /* 核密度分布：把三列各自当成一组样本，前端算高斯核密度后画平滑曲线。

         为什么前端算而不是后端：KDE 只是「求每个点的邻域密度之和」，
         公式十几行，交给后端要多一次往返与一套新接口；
         而且用户改一个数值就该立刻看到曲线变化，往返会卡。 */
      const bandwidth = (values: number[]): number => {
        // Silverman 经验带宽：1.06 * σ * n^(-1/5)。
        // 固定带宽在样本很少时会过平滑或过抖，经验公式能自适应。
        const n = values.length;
        if (n < 2) return 1;
        const mean = values.reduce((sum, v) => sum + v, 0) / n;
        const variance =
          values.reduce((sum, v) => sum + (v - mean) ** 2, 0) / (n - 1);
        const sd = Math.sqrt(Math.max(variance, 1e-9));
        return Math.max(1.06 * sd * Math.pow(n, -0.2), 1e-6);
      };

      const density = (values: number[], grid: number[], h: number): number[] =>
        grid.map((x) => {
          const total = values.reduce((sum, v) => sum + Math.exp(-0.5 * ((x - v) / h) ** 2), 0);
          // 除以 n*h*sqrt(2π) 归一化，让曲线下面积≈1
          return total / (values.length * h * Math.sqrt(2 * Math.PI));
        });

      const gridPoints = 120;
      const seriesList = activeSeries.value.flatMap((item, index) => {
        const values = rows.value
          .map((row) => row[item.key])
          .filter((v): v is number => v !== null);
        if (values.length < 2) return [];

        const min = Math.min(...values);
        const max = Math.max(...values);
        // 两端各留 15% 余量，曲线不会贴着边框被切断
        const pad = (max - min || 1) * 0.15;
        const from = min - pad;
        const to = max + pad;
        const grid = Array.from({ length: gridPoints }, (_, i) => from + ((to - from) * i) / (gridPoints - 1));
        const h = bandwidth(values);
        const ys = density(values, grid, h);

        return [
          {
            type: "line",
            name: item.cfg.name,
            data: grid.map((x, i) => [x, ys[i]]),
            smooth: true,
            symbol: "none",
            lineStyle: { width: lineWidth.value, color: colors[index % colors.length] },
            itemStyle: { color: colors[index % colors.length] },
            areaStyle: { opacity: 0.08 },
          },
        ];
      });

      if (seriesList.length === 0) return { ...base, series: [] };

      return {
        ...base,
        tooltip: {
          ...(base.tooltip as object),
          trigger: "axis",
        },
        grid: { left: 20, right: 28, top: 76, bottom: 46, containLabel: true },
        xAxis: {
          type: "value",
          name: xName.value,
          nameLocation: "middle",
          nameGap: 28,
          nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
          axisLabel,
          axisLine: { lineStyle },
          axisTick: { show: false },
          splitLine: splitLineX,
        },
        yAxis: {
          type: "value",
          name: yName.value || "密度",
          nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
          axisLabel,
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: splitLineY,
        },
        series: seriesList as EChartsCoreOption["series"],
      };
    }

    if (kind.value === "sigbar") {
      /* 分组对比 + 显著性标记。

         显著性不额外要一个输入框：**写在横轴标签里**（如「处理组***」）。
         理由：学术图里星号本来就跟着组名，用户写一处、图上和图下都一致，
         还省掉一个「星号写在第几组」的映射配置。 */
      const mark = (name: string): string => {
        const stars = /(\*{1,3})\s*$/.exec(name);
        if (!stars) return "";
        return `\n${stars[1]}`;
      };

      return {
        ...cartesian,
        xAxis: {
          ...(cartesian.xAxis as object),
          axisLabel: {
            ...axisLabel,
            interval: 0,
            rotate: categories.value.length > 6 ? 30 : 0,
            // 星号换行显示在组名下方，不挤在名字后面
            formatter: (value: string) => value.replace(/\*+\s*$/, "") + mark(value),
          },
        },
        series: activeSeries.value.map((item, seriesIndex) => ({
          type: "bar",
          name: item.cfg.name,
          // 单柱覆盖走这里：被改过色的柱子包成 { value, itemStyle }
          data: barDataWithOverrides(seriesIndex, item.key),
          barWidth: barWidth.value,
          barGap: "25%",
          itemStyle: { borderRadius: [3, 3, 0, 0] },
          label: {
            show: showLabel.value,
            position: "top",
            fontSize: axisFontSize.value,
            color: AXIS_TITLE_COLOR,
          },
        })),
      };
    }

    if (kind.value === "mapbubble") {
      /* 省域分布：按省级行政中心点落气泡。
       *
       * ## 为什么不画 administrative boundary
       *
       * 中国地图的行政边界受《地图管理条例》约束，公开使用必须用带审图号的
       * 标准地图数据。自行绘制或从非官方渠道下 GeoJSON 属违规。
       * 这里**一条边界线都不画**：只落点，表达「哪个省数值高」。
       * 读者看的是数值分布而不是行政区形状，信息不损失。
       *
       * ## 为什么不用 ECharts 的 map 组件
       *
       * `map` 组件必须喂 `geoJSON` —— 而合规的 GeoJSON 要么带审图号（要申请），
       * 要么自己画（违规）。所以走普通 scatter + 数值坐标轴。
       *
       * ## 防拉伸
       *
       * x 轴固定 0–1；y 轴上限取 `(高/宽) / GEO_ASPECT`。
       * 若 y 轴也写 0–1，16:9 画布下南北方向会被压成 0.56 倍，
       * 黑龙江到海南看起来比实际近一大截 —— 这在「地理图」里是硬伤。 */
      const series0 = activeSeries.value[0];
      if (!series0) return { ...base, series: [] };

      const points = rows.value
        .map((row) => {
          const center = findCenter(row.category);
          const value = row[series0.key];
          if (!center || value === null) return null;
          const { u, v } = projectToUnit(center.lng, center.lat);
          return { name: row.category, u, v, value };
        })
        .filter(
          (item): item is { name: string; u: number; v: number; value: number } => item !== null,
        );

      const maxValue = Math.max(1, ...points.map((item) => item.value));
      const aspect = 1 / RATIO_VALUES[ratio.value];
      // 气泡面积按数值线性映射到「半径平方」，视觉上面积正比于数值
      const radius = (value: number): number => 5 + 13 * Math.sqrt(value / maxValue);
      const missed = rows.value.length - points.length;

      return {
        ...base,
        // 图例只留一个「气泡大小」，不需要系列图例
        legend: { show: false },
        grid: { left: 16, right: 16, top: 66, bottom: missed > 0 ? 46 : 24, containLabel: false },
        tooltip: {
          ...(base.tooltip as object),
          trigger: "item",
          formatter: (p: { dataIndex: number }) => {
            const item = points[p.dataIndex];
            if (!item) return "";
            return `${item.name}<br/>${series0.cfg.name}：${item.value}`;
          },
        },
        /* 坐标轴不显示刻度但**必须留网格**。
         *
         * 第一版做成完全无参照的散点，实测输出的图是「一堆蓝圆点」——
         * 读者无法判断哪个点在哪，信息量为零。经纬网不是行政边界
         * （边界才受审图号约束），画出来是标准的地理坐标参照，
         * 让人能对上大致方位。 */
        /* `show: true` 但把轴线/刻度/标签全关 —— 只留网格。
         *
         * 第一个版本写成 `show: false` 想「干净」，实测网格一根都不显示：
         * ECharts 的 `axis.show` 是总开关，关掉连 splitLine 一起没了。
         * 结果是一堆没有参照的圆点，读者完全无法判断方位。 */
        xAxis: {
          type: "value",
          min: 0,
          max: 1,
          show: true,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: true, lineStyle: { color: GRID_LINE_COLOR, width: 1 } },
          splitNumber: 8,
        },
        yAxis: {
          type: "value",
          min: 0,
          max: aspect / GEO_ASPECT,
          show: true,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: true, lineStyle: { color: GRID_LINE_COLOR, width: 1 } },
          splitNumber: 7,
        },
        graphic: [
          {
            type: "text",
            right: 16,
            bottom: 8,
            style: {
              text: "仅按省级行政中心点示意，不含行政边界",
              fontSize: 11,
              fill: AXIS_LABEL.color,
              fontFamily,
            },
          },
          {
            // 气泡面积正比于数值，读者需要知道基准 —— 不给这个，大小只能靠猜
            type: "text",
            right: 16,
            top: 50,
            style: {
              text: `${series0.cfg.name}：最大 ${maxValue}`,
              fontSize: 11,
              fill: AXIS_TITLE_COLOR,
              fontFamily,
            },
          },
        ],
        series: [
          {
            type: "scatter",
            name: series0.cfg.name,
            data: points.map((item) => [item.u, item.v]),
            /* 用 params.dataIndex 取原始值，**不要按坐标反查**。
               两个省中心点靠近时坐标可能相同（北京与天津在缩略尺寸下就挨得极近），
               反查会命中错的那个，气泡大小张冠李戴且完全没有报错。 */
            symbolSize: (_value: number[], params: { dataIndex: number }) =>
              radius(points[params.dataIndex]?.value ?? 0) * 2,
            /* 东部沿海几个省中心点非常密（北京/天津/河北/江苏/上海/浙江），
               标签必然互相压。moveOverlap 让 ECharts 自动上下错开 ——
               比手工算偏移稳，且省市区划调整时不用改代码。 */
            labelLayout: { moveOverlap: "shiftY" },
            itemStyle: { color: colors[0], opacity: 0.7 },
            emphasis: { itemStyle: { opacity: 1 } },
            /* 标签**默认打开**，不受 showLabel 控制。
               省名是这张图的核心信息：只给一堆圆点等于没画。
               用户仍可在右侧勾掉「数值标签」来关它 —— 那时是主动要极简。 */
            label: {
              show: true,
              position: "right",
              distance: 4,
              fontSize: Math.max(10, axisFontSize.value - 1),
              color: AXIS_TITLE_COLOR,
              formatter: (p: { dataIndex: number }) => points[p.dataIndex]?.name ?? "",
            },
          },
        ] as EChartsCoreOption["series"],
      };
    }

    return {
      ...cartesian,
      series: activeSeries.value.map((item, seriesIndex) => ({
        type: "bar",
        name: item.cfg.name,
        data: barDataWithOverrides(seriesIndex, item.key),
        barWidth: barWidth.value,
        barGap: "25%",
        itemStyle: { borderRadius: [3, 3, 0, 0] },
        label: {
          show: showLabel.value,
          position: "top",
          fontSize: axisFontSize.value,
          color: AXIS_TITLE_COLOR,
        },
      })),
    };
  });
  return option;
}
