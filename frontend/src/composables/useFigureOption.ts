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
import type {
  ChartKind,
  ColumnRole,
  DataRow,
  LegendPos,
  Ratio,
  SeriesCfg,
  ValueKey,
} from "@/types/figure";
import {
  AXIS_LABEL,
  AXIS_TITLE_COLOR,
  CHART_BG,
  GRID_LINE_COLOR,
  TITLE_COLOR,
  TRACK_COLOR,
} from "@/utils/chart-theme";
import {
  barKey,
  cellValue,
  type BarOverrides,
  type LegendPos as LegendFreePos,
} from "@/utils/figureEdit";
import { halfWidthFor, summarize, type ErrorBarKind } from "@/utils/stats";

/** `option` 需要的全部可变状态。父组件构造一次，之后只读。 */
export interface FigureOptionState {
  /** 当前显示的系列（已过滤 show=false），带对应的数据列键与**列角色**（B5-6） */
  activeSeries: ComputedRef<
    { cfg: SeriesCfg; key: ValueKey; role: ColumnRole; columnIndex: number }[]
  >;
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
  /**
   * 误差棒类型（B5-9）。`none` = 各列各画一根柱（多系列对比）；
   * 非 `none` = 把 `y` 的多列当**重复测量**，按行汇总成 mean ± err 一根柱。
   *
   * 这两种模式互斥，用「选没选误差棒」来切换 —— 用户选 SD 的意图就是
   * 「我要均值±SD」，而均值必须从重复值算，所以不存在「多系列 + 逐列误差」
   * 这种中间态（那正是 B5-6 里多系列不画棒的原因）。
   */
  errorBar: Ref<ErrorBarKind>;
  /**
   * 两联图（B5-15）：上下两个 grid，共享 x 轴、`axisPointer.link` 联动。
   *
   * ## 为什么它不是 `ChartKind` 的一种
   *
   * 「两联」是**版式**，不是图型：柱、折线都能两联，而饼图/雷达图不能
   * （没有 x 轴可共享）。做成 kind 会让 `bar` / `line` 各分裂成两个 kind，
   * 而样式面板、导出、撤销快照里每一处判 `kind === "bar"` 的地方都要改。
   *
   * ## 为什么它也不进 `FigureStyle`
   *
   * 与 `errorBar` 同一理由：**它决定「这张图怎么读」**（上图主指标、
   * 下图副指标），不是外观。存进样式预设会让「换配色」顺手把版式也换了。
   *
   * ## 为什么叫 `twoPanel` 而不是 `split`
   *
   * `FigureView` 里已经有 `canSplit` / `doSplit`（**拆分数据列**），
   * 两者都叫 split 时读代码的人会以为「两联」和「拆列」是一件事。
   */
  twoPanel: Ref<boolean>;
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
    errorBar,
    twoPanel,
  } = state;

  /** 散点图的 X：类别能当数字就用数字，否则退回序号，至少不会所有点堆在 0。 */
  function scatterX(row: DataRow, index: number): number {
    const n = Number(row.category);
    return row.category.trim() !== "" && Number.isFinite(n) ? n : index + 1;
  }


  /**
   * 按角色拆开当前系列（B5-6）。
   *
   * ## 三种角色在画图时的分工
   *
   * | 角色 | 怎么用 |
   * |---|---|
   * | `y` | 画成柱 / 线 / 点（真正被「看」的数据） |
   * | `yerr` | 误差或置信区间半宽。柱/折线图上画成误差棒，系数图上早就这么用了 |
   * | `size` | 决定散点符号大小 |
   *
   * `weight` / `label` 目前只存不画（见 `ColumnRole` 注释），
   * 仍然从 `y` 里排除 —— 一张图不该因为某列标了「权重」就多画一根柱子。
   */
  function splitByRole() {
    const ys: { cfg: SeriesCfg; key: ValueKey; columnIndex: number }[] = [];
    const errs: { key: ValueKey; columnIndex: number }[] = [];
    let sizeKey: ValueKey | null = null;
    for (const item of activeSeries.value) {
      if (item.role === "y") {
        ys.push({ cfg: item.cfg, key: item.key, columnIndex: item.columnIndex });
      } else if (item.role === "yerr") {
        errs.push({ key: item.key, columnIndex: item.columnIndex });
      } else if (item.role === "size" && sizeKey === null) {
        sizeKey = item.key;
      }
    }
    return { ys, errs, sizeKey };
  }

  /**
   * 误差棒的另一半：`yerr` 是「半宽」还是「上下界」？
   *
   * ## 为什么需要判断
   *
   * 学术界两种填法都常见：
   * - **半宽**：`均值 12.4，误差 1.8` → 上下界是 10.6 / 14.2
   * - **上下界**：`估计值 -0.081，下界 -0.132，上界 -0.030` → 两个 yerr 列
   *
   * 判据：有**两个** `yerr` 列时按上下界解释（第 1 个是下界、第 2 个是上界），
   * 只有一个时按半宽。这与旧数据天然吻合 —— 系数图一直是三列（估计+下界+上界）。
   *
   * ## 为什么不加一个开关让用户选
   *
   * 多一个开关就多一处「设错了图就错、而且看不出来」。
   * 列数本身已经足够表达意图：想按半宽填就只填一列误差。
   */
  function errBounds(row: DataRow, errs: { key: ValueKey }[]): { lo: number; hi: number } | null {
    if (errs.length === 0) return null;
    const mid = cellValue(row, activeSeries.value.find((item) => item.role === "y")?.key ?? "a");
    if (mid === null) return null;
    if (errs.length >= 2) {
      const lo = cellValue(row, errs[0].key);
      const hi = cellValue(row, errs[1].key);
      if (lo === null || hi === null) return null;
      // 上下界弄反了也能画，但一定是填错了 —— 这里纠正而不是画一根负长的线
      return lo <= hi ? { lo, hi } : { lo: hi, hi: lo };
    }
    const half = cellValue(row, errs[0].key);
    if (half === null) return null;
    const width = Math.abs(half);
    return { lo: mid - width, hi: mid + width };
  }

  function barDataWithOverrides(seriesIndex: number, key: ValueKey): (number | null | { value: number | null; itemStyle: { color: string } })[] {
    return rows.value.map((row, dataIndex) => {
      // `cellValue` 把旧数据缺失的 `d/e/f`（undefined）收成 null，
      // 否则 ECharts 拿到 undefined 会静默跳过这个点
      const value = cellValue(row, key);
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

    /* ---------------- 两联图（B5-15） ----------------
     *
     * 上下两个 grid 共享 x 轴，`axisPointer.link` 让 hover 上图时下图同步显示
     * 指示线。学术里典型用法是「上图指标、下图残差/误差」或「上图原始、下图差分」。
     *
     * ## 为什么必须走独立分支，不能复用 `cartesian`
     *
     * `cartesian` 里 `grid` / `xAxis` / `yAxis` 都是**单数对象**。两联要的是
     * 数组（两个 grid、两组轴），而把单数改成数组会让下面 700 行里
     * 每一处 `series` 都要补 `xAxisIndex` / `yAxisIndex` —— 那是在已有
     * 8 个图型分支上各改一遍，代价与风险都远超「单独写一段」。
     *
     * 所以这里**从头构建**：base（标题/图例/配色）复用，坐标系自己搭。
     *
     * ## 为什么上方 x 轴不显示标签
     *
     * 上下共享同一份类目，两行标签一模一样 —— 重复的标签只会把版面撑高、
     * 让读者以为上下两图是不同的横轴。上面保留刻度线（不用 show:false，
     * 那个会连 splitLine 一起关，B5-15 之前踩过），只把 label 关掉。
     *
     * ## 为什么至少两个 y 系列才两联
     *
     * 只有一个指标时「两联」只能拆成「上图有数据、下图空着」，
     * 那不是两联，是画坏了一半。所以不足两个 y 系列时**退回单联**
     * 并由调用方提示（`FigureDataPanel` 的 hint 会说清要去加一列 y）。
     */
    const splitYs = splitByRole().ys;
    if (
      twoPanel.value &&
      splitYs.length >= 2 &&
      (kind.value === "line" || kind.value === "bar")
    ) {
      const upper = splitYs[0];
      const lower = splitYs.slice(1);
      // 上下高度 3:2 —— 上图是主指标，通常更值得占版面；
      // 下图（残差 / 误差 / 次要指标）读的是趋势，不需要同样高
      const gridTop = { left: 20, right: legendRight ? 96 : 28, top: 72, height: "32%" };
      const gridBottom = {
        left: 20,
        right: legendRight ? 96 : 28,
        // '56%' 起、高 28% → 到 84%，给下方轴名（约 28px）与 dataZoom 留出空间
        top: "60%",
        height: "24%",
      };

      const axisName = (text: string, align: "center" | "left") => ({
        name: text,
        nameLocation: "middle",
        nameGap: align === "center" ? 30 : 34,
        nameTextStyle: {
          fontSize: axisFontSize.value,
          color: AXIS_TITLE_COLOR,
          align,
          fontFamily,
        },
      });

      const categoryAxis = (gridIndex: number, showLabel: boolean) => ({
        type: "category" as const,
        gridIndex,
        data: cats,
        // 上方隐藏标签、保留下方 —— 两行一样的类目会让版面虚高一截
        ...(showLabel ? axisName(xName.value, "center") : {}),
        axisLabel: showLabel
          ? { ...axisLabel, interval: 0, rotate: cats.length > 6 ? 30 : 0 }
          : { show: false },
        axisLine: { lineStyle },
        axisTick: { show: false },
        splitLine: splitLineX,
      });

      const valueAxis = (gridIndex: number, name: string) => ({
        type: "value" as const,
        gridIndex,
        name,
        nameLocation: "end" as const,
        nameGap: 12,
        nameTextStyle: {
          fontSize: axisFontSize.value,
          color: AXIS_TITLE_COLOR,
          align: "left" as const,
          fontFamily,
        },
        // 上下 y 轴**各自 scale**：两个指标量纲通常差一个数量级，
        // 共享范围会让其中一条压成直线
        scale: true,
        axisLabel,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: splitLineY,
      });

      const seriesOf = (
        item: { cfg: SeriesCfg; key: ValueKey },
        gridIndex: number,
        seriesIndex: number,
      ) =>
        kind.value === "bar"
          ? {
              type: "bar" as const,
              name: item.cfg.name,
              xAxisIndex: gridIndex,
              yAxisIndex: gridIndex,
              // 复用单联那套改色逻辑：两联时点柱子改色也得有效，
              // 否则「换版式」会静默丢掉用户已经做过的单柱标色
              data: barDataWithOverrides(seriesIndex, item.key),
              barMaxWidth: barWidth.value,
              barGap: "10%",
            }
          : {
              type: "line" as const,
              name: item.cfg.name,
              xAxisIndex: gridIndex,
              yAxisIndex: gridIndex,
              data: rows.value.map((row) => cellValue(row, item.key)),
              smooth: smooth.value,
              symbol: "circle",
              symbolSize: 6,
              connectNulls: true,
              lineStyle: { width: lineWidth.value },
              areaStyle: area.value ? { opacity: 0.12 } : undefined,
              label: {
                show: showLabel.value,
                position: "top" as const,
                fontSize: axisFontSize.value,
                color: AXIS_TITLE_COLOR,
              },
            };

      return {
        ...base,
        grid: [gridTop, gridBottom],
        xAxis: [categoryAxis(0, false), categoryAxis(1, true)],
        yAxis: [valueAxis(0, yName.value), valueAxis(1, lower[0].cfg.name)],
        /* 联动：hover 任一 grid，两边的指示线一起动。
         *
         * `link` 只有配了全局 AxisPointer 组件才生效 —— 而那个组件
         * **必须显式注册**（`useECharts` 里已补）。没注册时它被静默忽略：
         * 配置看着完全正确，hover 上图、下图纹丝不动。 */
        axisPointer: {
          link: [{ xAxisIndex: "all" }],
          label: { backgroundColor: AXIS_TITLE_COLOR },
        },
        tooltip: {
          ...(base.tooltip as object),
          // 两联时 tooltip 跟着所在的 grid 走（默认会在两个 grid 都弹）
          axisPointer: { type: "line" },
        },
        series: [
          seriesOf(upper, 0, 0),
          ...lower.map((item, index) => seriesOf(item, 1, index + 1)),
        ],
        // 行多时缩放条要同时管两个 x 轴，否则只有上图能拖
        ...(cats.length > 20
          ? {
              dataZoom: [
                { type: "inside", xAxisIndex: [0, 1], start: 0, end: 60 },
                {
                  type: "slider",
                  xAxisIndex: [0, 1],
                  start: 0,
                  end: 60,
                  height: 14,
                  bottom: 6,
                  borderColor: GRID_LINE_COLOR,
                  fillerColor: "rgba(37, 99, 235, 0.08)",
                  handleSize: 10,
                  showDetail: false,
                },
              ],
            }
          : {}),
      };
    }

    const cartesian: EChartsCoreOption = {
      ...base,
      /* 行多时自动开底部缩放条（B5-4）。
       *
       * 50 行能画，但 800px 宽里每根柱子 16px、标签全挤在一起 ——
       * 「画出来了但读不了」跟画不出来对用户是一回事。开 dataZoom 之后
       * 可以拖到某一段看细节，这是长序列的标准做法。
       *
       * 阈值取 20：12 行时代码里原本的硬上限是 12，那时不需要缩放；
       * 20 行开始标签已经需要旋转 30°，再加缩放条才够用。
       * 只给柱/折线/散点这类按类目排的图加 —— 饼图、雷达图没有「横向滚动」的概念。 */
      ...(cats.length > 20
        ? {
            dataZoom: [
              { type: "inside", xAxisIndex: 0, start: 0, end: 60 },
              {
                type: "slider",
                xAxisIndex: 0,
                start: 0,
                end: 60,
                height: 14,
                bottom: 6,
                borderColor: GRID_LINE_COLOR,
                fillerColor: "rgba(37, 99, 235, 0.08)",
                handleSize: 10,
                showDetail: false,
              },
            ],
            // 给底部缩放条让出空间，否则它盖住横轴标签
            grid: {
              left: 20,
              right: legendRight ? 96 : 28,
              top: 76,
              bottom: 76,
              containLabel: true,
            },
          }
        : {
            grid: {
              left: 20,
              right: legendRight ? 96 : 28,
              top: 76,
              bottom: 46,
              containLabel: true,
            },
          }),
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
      /* B5-6：`size` 角色的列决定点的大小（气泡图）。
       *
       * ## 为什么要把大小归一化
       *
       * 原始数值可能是 12~486（省域 GDP 那种量级）。直接当 px 用，
       * 最大的点会是一块盖住整张图的色块。ECharts 的 `symbolSize` 回调拿到的是
       * **数据项**，所以这里先把 size 列线性压到 6~26 px。
       *
       * 用**线性**而不是面积正比：面积正比（`sqrt`）在感知上更「正确」，
       * 但读者量的是半径、论文里通常也是按半径画。这里跟常见做法一致即可，
       * 并把这个选择写在注释里，避免以后有人以为是 bug。 */
      const { ys, sizeKey } = splitByRole();
      const sizeValues = sizeKey
        ? rows.value.map((row) => cellValue(row, sizeKey)).filter((v): v is number => v !== null)
        : [];
      const sizeMin = sizeValues.length > 0 ? Math.min(...sizeValues) : 0;
      const sizeMax = sizeValues.length > 0 ? Math.max(...sizeValues) : 1;
      const span = sizeMax - sizeMin;
      const sizeOf = (value: number | null): number => {
        if (value === null || span === 0) return 9;
        return 6 + ((value - sizeMin) / span) * 20;
      };
      return {
        ...cartesian,
        series: ys.map((item) => ({
          type: "scatter",
          name: item.cfg.name,
          // 有 size 列时按列取值，没有就是固定 9px（原来的样子）
          symbolSize: sizeKey
            ? (value: unknown) => {
                const pair = Array.isArray(value) ? (value as unknown[]) : [];
                return sizeOf(typeof pair[2] === "number" ? pair[2] : null);
              }
            : 9,
          data: rows.value
            .map((row, index) => {
              const y = cellValue(row, item.key);
              return sizeKey ? [scatterX(row, index), y, cellValue(row, sizeKey)] : [scatterX(row, index), y];
            })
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
      /* B5-6：只画 `y` 列。旧版把 yerr 列也画成一条折线，
         读者会以为那是第三个指标 —— 而它其实是误差。 */
      const { ys } = splitByRole();
      return {
        ...cartesian,
        series: ys.map((item) => ({
          type: "line",
          name: item.cfg.name,
          data: rows.value.map((row) => cellValue(row, item.key)),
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
      /* 真森林图（B5-2）：lo–hi 横线 + 两端帽 + 中点方块。

         ## 为什么之前画不出来，现在能

         旧注释里记着「`custom` series + `encode` 画布全空白，控制台无报错」，
         并由此断定「ECharts 6 在 value x + category y 下画不了逐点线段」。
         **那个结论是错的** —— 真正的原因是 `CustomChart` 没有注册。
         按需注册模式下 ECharts 会把未注册类型的 series **整条丢掉**，
         既不报错也不警告，于是表现成「配置写了、画布空白」。

         B5-1 补上 `CustomChart` 之后同一份配置立刻正常（`tests/chart-ssr.spec.ts`
         里有一条专门守它）。这也解释了当时为什么三种 `markLine` 写法全失败、
         换 `custom` 更彻底 —— 前两种是配置问题，第三种是注册问题，混在一起
         看起来像「这条路走不通」。

         ## 图形约定（学术森林图的标准画法）

         | 元素 | 画法 | 为什么 |
         |---|---|---|
         | 区间 | 一条横线 lo→hi | 读者第一眼找的就是「线有没有跨过 0」 |
         | 两端帽 | 竖短线，长度取类目带宽的 30%（上限 8px） | 无帽的线看起来像网格线，分不清是数据还是装饰 |
         | 点估计 | 6×6 实心方块 | 学术惯例用方块/菱形，圆点在森林图里少见，且方块在小尺寸下更实 |
         | 零线 | 全 0 折线（保留旧方案） | 它是普通 line series，不依赖 custom |

         ## 为什么没有 CI 列时不画线

         `b`/`c` 是置信下界/上界。只有点估计时画一条「零长度的线」会得到一个
         视觉上的小方块，读者会以为 CI 极窄 —— 比不画更误导。所以那种情况
         只画方块（与旧版一致）。 */

      const series0 = activeSeries.value[0];
      if (!series0) return { ...base, series: [] };
      const reversed = rows.value.slice().reverse();
      /** 有 CI 的行才画误差线 */
      const hasCi = reversed.some((row) => row.b !== null && row.c !== null);

      /** 一行森林图：区间线 + 两端帽 + 中点方块。坐标全部来自 `api.coord`。 */
      const renderForestRow = (
        params: { dataIndex: number },
        api: {
          value: (index: number) => number;
          coord: (point: [number, number]) => [number, number];
          size: (span: [number, number]) => [number, number];
        },
      ) => {
        /* 单点改色沿用「点柱子」那套（`barOverrides`）：key 用**原始 rows 下标**，
           而这里拿到的是 reversed 的下标，所以反算一次。
           森林图里标红一个显著系数是常见操作，不能因为换了 custom 就丢掉。 */
        const originalIndex = rows.value.length - 1 - params.dataIndex;
        const stroke = barOverrides.value[barKey(0, originalIndex)] ?? colors[0];
        const categoryIndex = api.value(0);
        const lo = api.value(1);
        const mid = api.value(2);
        const hi = api.value(3);
        const center = api.coord([mid, categoryIndex]);
        const children: Array<Record<string, unknown>> = [];

        if (Number.isFinite(lo) && Number.isFinite(hi) && lo !== hi) {
          const left = api.coord([lo, categoryIndex]);
          const right = api.coord([hi, categoryIndex]);
          // 帽长取类目带宽的 30%，最多 8px —— 50 行时带宽只有十几像素，
          // 固定 8px 的帽会把相邻行糊在一起
          const band = api.size([0, 1])[1];
          const cap = Math.max(3, Math.min(8, band * 0.3));
          children.push(
            {
              type: "line",
              shape: { x1: left[0], y1: left[1], x2: right[0], y2: right[1] },
              style: { stroke, lineWidth: 1.2 },
            },
            // 左帽
            {
              type: "line",
              shape: { x1: left[0], y1: left[1] - cap, x2: left[0], y2: left[1] + cap },
              style: { stroke, lineWidth: 1.2 },
            },
            // 右帽
            {
              type: "line",
              shape: { x1: right[0], y1: right[1] - cap, x2: right[0], y2: right[1] + cap },
              style: { stroke, lineWidth: 1.2 },
            },
          );
        }

        // 点估计：6×6 方块。用 rect 而不是 symbol，尺寸可控且不受 symbolSize 影响
        children.push({
          type: "rect",
          shape: { x: center[0] - 3, y: center[1] - 3, width: 6, height: 6 },
          style: { fill: stroke },
        });

        /* 数值标签必须在 renderItem 里画 —— **custom series 的 `series.label`
           不生效**（实测：给了 formatter 也不出现任何文字）。
           这与「写不写都对」的普通 series 不同，是很容易踩空的一处：
           配置里明明写着一大段 label，图上什么都没有、控制台也不报错。
           位置放在区间右端点外侧（有 CI 时）或方块右侧（无 CI 时）。 */
        const labelX = Number.isFinite(hi) && hi !== mid ? api.coord([hi, categoryIndex])[0] + 8 : center[0] + 8;
        children.push({
          type: "text",
          style: {
            text: Number.isFinite(mid) ? mid.toFixed(3) : "—",
            x: labelX,
            y: center[1],
            fill: AXIS_TITLE_COLOR,
            fontSize: Math.max(10, axisFontSize.value - 1),
            fontFamily,
            textAlign: "left",
            textVerticalAlign: "middle",
          },
        });

        return { type: "group", children };
      };

      return {
        ...base,
        legend: { show: false },
        tooltip: {
          ...(base.tooltip as object),
          trigger: "item",
          formatter: (p: { dataIndex: number }) => {
            const row = reversed[p.dataIndex];
            if (!row) return "";
            const est = cellValue(row, series0.key);
            const lo = cellValue(row, "b");
            const hi = cellValue(row, "c");
            const ci =
              lo !== null && hi !== null
                ? `<br/>95% CI: [${lo.toFixed(3)}, ${hi.toFixed(3)}]`
                : "<br/>（无置信区间）";
            return `${row.category}<br/>估计值: ${est === null ? "—" : est.toFixed(3)}${ci}`;
          },
        },
        // 右侧留 130 是为了数值标签；有 CI 线时线本身已经表达区间，
        // 标签只留点估计值就够，右边界收窄到 90
        grid: { left: 20, right: hasCi ? 90 : 130, top: 76, bottom: 30, containLabel: true },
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
            /* 零线：所有类目 x 都是 0，连线即 x=0 的竖线。
               用普通 line series 而不是 markLine —— 后者要挂在有数据的 series 上，
               而这里 custom series 的 data 是坐标元组，挂 markLine 语义不通。 */
            type: "line",
            name: "__zero__",
            silent: true,
            symbol: "none",
            data: reversed.map(() => 0),
            lineStyle: { color: AXIS_LABEL.color, type: "dashed", width: 1 },
            z: 1,
          },
          {
            type: "custom",
            name: series0.cfg.name,
            /* data 四元组：`[类目索引, 置信下界, 点估计, 置信上界]`。
               `encode` 只声明 x 用到 1..3 三列（ECharts 用它算 x 轴范围），
               y 用第 0 列（类目索引）。

               **没有 CI 时 lo/hi 填点估计本身** —— 这样 encode 的 x 范围仍然
               包含该行，轴不会被撑成 0 宽；而 renderItem 里 lo === hi 会跳过画线，
               视觉上就只有方块。 */
            encode: { x: [1, 2, 3], y: 0 },
            data: reversed.map((row) => {
              const est = row[series0.key];
              const lo = row.b !== null ? row.b : est;
              const hi = row.c !== null ? row.c : est;
              return [reversed.indexOf(row), lo, est, hi];
            }),
            renderItem: renderForestRow,
            /* 这里**不写 `label`** —— custom series 不认它（见 renderForestRow 里的注释），
               写了只会让人以为标签有配置、出问题时找不到原因。文字在 renderItem 里画。 */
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
            const est = cellValue(row, series0.key);
            const lo = cellValue(row, "b");
            const hi = cellValue(row, "c");
            const ci =
              lo !== null && hi !== null
                ? `<br/>95% CI: [${lo.toFixed(3)}, ${hi.toFixed(3)}]`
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

    /* 汇总模式（B5-9）：把 y 的多列当重复测量，每行算均值与误差。
     *
     * ## 为什么「选误差棒」等于「切到汇总模式」
     *
     * 一张图里「4 个处理各测 3 次」的原始数据是 4 行 × 3 列。
     * 要画成「4 根柱子带误差棒」，必须先把每行 3 个值汇总成一个均值。
     * 所以「要误差棒」这件事本身就意味着「这些列是重复，不是不同系列」。
     *
     * 反过来说：如果用户真的是 3 个不同系列，他选「不画」就回到多系列模式。
     * 两种意图用同一个下拉切换，不需要额外的模式开关。 */
    if (errorBar.value !== "none") {
      const ysForSummary = activeSeries.value.filter((item) => item.role === "y");
      if (ysForSummary.length > 1) {
        const summaries = rows.value.map((row) => {
          const values = ysForSummary
            .map((item) => cellValue(row, item.key))
            .filter((value): value is number => value !== null);
          return { row, values, summary: summarize(values) };
        });

        const errSeries = {
          type: "custom",
          name: "__yerr__",
          silent: true,
          z: 3,
          encode: { x: 0, y: [1, 2] },
          data: summaries.map((item, index) => {
            const mid = item.summary.mean ?? 0;
            const half = halfWidthFor(errorBar.value, item.values);
            return half === null ? [index, mid, mid] : [index, mid - half, mid + half];
          }),
          renderItem: (
            params: { dataIndex: number },
            api: {
              value: (index: number) => number;
              coord: (point: [number, number]) => [number, number];
              size: (span: [number, number]) => [number, number];
            },
          ) => {
            const lo = api.value(1);
            const hi = api.value(2);
            if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo === hi) return null;
            const bottom = api.coord([params.dataIndex, lo]);
            const top = api.coord([params.dataIndex, hi]);
            const band = api.size([1, 0])[0];
            const cap = Math.max(4, Math.min(10, band * 0.25));
            const stroke = colors[0];
            /* 帽形区分（B5-9）：SD / SEM 用平帽，95%CI 用箭头帽。
             *
             * 为什么值得区分：一张图里同时画两种误差时（少见但存在），
             * 光看长度分不清哪个是 SD 哪个是 CI。帽形是学术图的既有约定
             * （Prism 默认就这么画），读者一眼能认。
             * 极差用「平帽 + 更长」，因为它本来就是个粗略区间。 */
            const isCi = errorBar.value === "ci95";
            const children: Array<Record<string, unknown>> = [
              {
                type: "line",
                shape: { x1: top[0], y1: bottom[1], x2: top[0], y2: top[1] },
                style: { stroke, lineWidth: 1.2 },
              },
            ];
            if (isCi) {
              // 箭头帽：两条斜线，像 ↑↓
              const arrow = Math.min(6, band * 0.2);
              children.push(
                {
                  type: "line",
                  shape: { x1: top[0] - arrow, y1: top[1] + arrow, x2: top[0], y2: top[1] },
                  style: { stroke, lineWidth: 1.2 },
                },
                {
                  type: "line",
                  shape: { x1: top[0] + arrow, y1: top[1] + arrow, x2: top[0], y2: top[1] },
                  style: { stroke, lineWidth: 1.2 },
                },
                {
                  type: "line",
                  shape: { x1: bottom[0] - arrow, y1: bottom[1] - arrow, x2: bottom[0], y2: bottom[1] },
                  style: { stroke, lineWidth: 1.2 },
                },
                {
                  type: "line",
                  shape: { x1: bottom[0] + arrow, y1: bottom[1] - arrow, x2: bottom[0], y2: bottom[1] },
                  style: { stroke, lineWidth: 1.2 },
                },
              );
            } else {
              children.push(
                {
                  type: "line",
                  shape: { x1: top[0] - cap, y1: top[1], x2: top[0] + cap, y2: top[1] },
                  style: { stroke, lineWidth: 1.2 },
                },
                {
                  type: "line",
                  shape: { x1: bottom[0] - cap, y1: bottom[1], x2: bottom[0] + cap, y2: bottom[1] },
                  style: { stroke, lineWidth: 1.2 },
                },
              );
            }
            return { type: "group", children };
          },
        };

        return {
          ...cartesian,
          series: [
            {
              type: "bar",
              name: `均值 ± ${errorBar.value === "sd" ? "SD" : errorBar.value === "sem" ? "SEM" : errorBar.value === "ci95" ? "95%CI" : "极差"}`,
              data: summaries.map((item, index) =>
                barDataWithOverrides(0, "a")[index] === undefined
                  ? null
                  : item.summary.mean,
              ),
              barWidth: barWidth.value,
              itemStyle: { borderRadius: [3, 3, 0, 0] },
              label: {
                show: showLabel.value,
                position: "top",
                fontSize: axisFontSize.value,
                color: AXIS_TITLE_COLOR,
                formatter: (p: { value: number }) =>
                  typeof p.value === "number" ? p.value.toFixed(2) : "",
              },
            },
            errSeries,
          ] as EChartsCoreOption["series"],
          graphic: [
            {
              type: "text",
              right: 16,
              bottom: 8,
              style: {
                // 样本量必须写在图上：读者要判断误差棒可不可信，先看 n
                text: `误差棒：${errorBar.value === "sd" ? "SD" : errorBar.value === "sem" ? "SEM" : errorBar.value === "ci95" ? "95% CI（t 分位）" : "极差"} · n = ${ysForSummary.length}（按行汇总 ${ysForSummary.length} 列重复值）`,
                fontSize: 11,
                fill: AXIS_LABEL.color,
                fontFamily,
              },
            },
          ],
        };
      }
    }

    /* 默认分支 = 柱状图。
     *
     * ## B5-6：只画 `y` 列，`yerr` 列变成误差棒
     *
     * 旧版把 `activeSeries` 里每一列都当柱子画 —— 包括那两列本意是置信区间的。
     * 于是「估计值 + 下界 + 上界」会画出三组柱子，读者完全读不出哪根是误差。
     * 现在按角色分开：y 画柱、yerr 画棒。
     *
     * ## 为什么误差棒只在**单系列**时画
     *
     * 多系列时每根柱子按 `barGap` 左右错开，误差棒要对准自己那根就必须复现
     * ECharts 内部的排布算法（柱宽还会随空间自动缩窄）。算错的表现是
     * **误差棒落在两根柱子中间**——比不画更糟，会被当成真实数据。
     *
     * 所以多系列 + 有误差列时**不画棒**，改为在图上给一句说明。
     * 学术图里多组误差棒通常也是分面或分组单独出图，这个限制不算苛刻。 */
    const { ys, errs } = splitByRole();
    const bars = ys.map((item, seriesIndex) => ({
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
    }));

    if (errs.length === 0) {
      return { ...cartesian, series: bars as EChartsCoreOption["series"] };
    }

    if (ys.length > 1) {
      /* 多系列不画棒，但**要说出来**。静默不画的话用户会以为「填了没生效」，
         反复改数据 —— 而问题根本不在数据。 */
      return {
        ...cartesian,
        graphic: [
          {
            type: "text",
            right: 16,
            bottom: 8,
            style: {
              text: "误差列已填，但多系列时不画误差棒（柱位会错开）；改成单系列即显示",
              fontSize: 11,
              fill: AXIS_LABEL.color,
              fontFamily,
            },
          },
        ],
        series: bars as EChartsCoreOption["series"],
      };
    }

    /* 单系列：柱子居中，误差棒画在类目中心 —— 与柱子严丝合缝。
     *
     * ## 用 custom 而不是 markLine
     *
     * `markLine` 的成对 `coord` 在「category y + value x」下不画（B5-2 已记录），
     * 这里虽然是「category x + value y」，但同样的坑踩第二次不值得。
     * custom 已验证可用（森林图、测试都在跑）。 */
    const yKey = ys[0].key;
    const errSeries = {
      type: "custom",
      name: "__yerr__",
      silent: true,
      z: 3,
      encode: { x: 0, y: [1, 2] },
      data: rows.value.map((row, index) => {
        const bounds = errBounds(row, errs);
        const mid = cellValue(row, yKey);
        return bounds && mid !== null ? [index, bounds.lo, bounds.hi] : [index, mid, mid];
      }),
      renderItem: (
        params: { dataIndex: number },
        api: {
          value: (index: number) => number;
          coord: (point: [number, number]) => [number, number];
          size: (span: [number, number]) => [number, number];
        },
      ) => {
        const lo = api.value(1);
        const hi = api.value(2);
        if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo === hi) return null;
        const bottom = api.coord([params.dataIndex, lo]);
        const top = api.coord([params.dataIndex, hi]);
        const band = api.size([1, 0])[0];
        // 帽宽取类目带宽的 25%，最多 10px —— 帽比柱子还宽时视觉上会盖住邻居
        const cap = Math.max(4, Math.min(10, band * 0.25));
        const stroke = colors[0];
        return {
          type: "group",
          children: [
            {
              type: "line",
              shape: { x1: top[0], y1: bottom[1], x2: top[0], y2: top[1] },
              style: { stroke, lineWidth: 1.2 },
            },
            {
              type: "line",
              shape: { x1: top[0] - cap, y1: top[1], x2: top[0] + cap, y2: top[1] },
              style: { stroke, lineWidth: 1.2 },
            },
            {
              type: "line",
              shape: { x1: bottom[0] - cap, y1: bottom[1], x2: bottom[0] + cap, y2: bottom[1] },
              style: { stroke, lineWidth: 1.2 },
            },
          ],
        };
      },
    };

    return {
      ...cartesian,
      series: [...bars, errSeries] as EChartsCoreOption["series"],
    };
  });
  return option;
}
