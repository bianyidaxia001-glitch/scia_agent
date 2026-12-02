import * as echarts from "echarts/core";
import {
  BarChart,
  GaugeChart,
  GraphChart,
  LineChart,
  PieChart,
  RadarChart,
  ScatterChart,
} from "echarts/charts";
import {
  DatasetComponent,
  GraphicComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  RadarComponent,
  TitleComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { onBeforeUnmount, onMounted, ref, watch, type Ref } from "vue";
import type { EChartsCoreOption } from "echarts/core";

/** 按需注册：只引入项目实际用到的图表类型与组件，避免整包进入打包产物。 */
echarts.use([
  BarChart,
  GaugeChart,
  GraphChart,
  LineChart,
  PieChart,
  RadarChart,
  ScatterChart,
  DatasetComponent,
  GridComponent,
  LegendComponent,
  RadarComponent,
  TitleComponent,
  TooltipComponent,
  /* 这两个此前漏注册（包已在 dependencies 里，只是没引），
     ECharts 按需注册模式下未注册的组件不报错、只是静默画不出来。
     实测（2026-11-20，逐组件摘除 + 像素比对）：
       MarkLineComponent  → FigureView:1184 平行趋势图的「零线」：摘掉后虚线消失
       GraphicComponent   → FigureView:1431 省域分布图的右下角合规说明与
                            「样本数：最大 N」：摘掉后两处文字消失
     MarkAreaComponent 未注册：它服务的 markArea 配置（置信区间面积带）
     已于同日从 FigureView 移除 —— 演示数据缺 CI 上下界时 data 恒为空数组，
     注册与不注册渲染结果完全一致（像素 0 差异），属于无收益的包体开销。
     置信区间改由 tooltip 与数据 label 承担，不再需要这个组件。 */
  MarkLineComponent,
  GraphicComponent,
  CanvasRenderer,
]);

export type { EChartsCoreOption };

/**
 * 统一 ECharts 生命周期：初始化、数据变更重绘、容器尺寸变化自适应、卸载销毁。
 *
 * 为什么不用 echarts 的 autoResize：它依赖额外插件且对「侧栏折叠」「标签页切换」
 * 这类非窗口变化的场景不生效。这里用 ResizeObserver 监听容器本身，覆盖更全，
 * 又避免监听 window.resize 带来的额外开销。
 *
 * 为什么 watch 容器 ref：图表常放在 el-dialog / el-drawer 里，这些容器是懒渲染的，
 * 组件挂载时 ref 还是 null。因此同时监听容器与 option，谁后到都能触发首次渲染。
 *
 * ## onReady 为什么必须存在（2026-11-14 加）
 *
 * 需要绑事件（如图谱的点击下钻）的调用方，原先只能 `watch(ready, ...)` 去等实例。
 * 实测不可靠：标签页 `lazy` + 容器 `v-show` 隐藏时，`ready` 在挂载期就变了 true，
 * watch 的回调时机与实例真正可用的时机对不上，结果事件一条都没绑上，
 * 表现为「点了没反应」而控制台无报错——最难查的那类 bug。
 *
 * 现在改为在 setOption 之后**同步**回调，实例必然已就绪。
 * 用 `notified` 保证只回调一次：render 会因 option 变化反复调用，
 * 但事件只需绑一次（实例不重建）。
 */
export function useECharts(
  containerRef: Ref<HTMLElement | null>,
  optionRef: Ref<EChartsCoreOption | null>,
  onReady?: (chart: echarts.ECharts) => void,
  ariaLabel?: string | Ref<string>,
): { ready: Ref<boolean>; getChart: () => echarts.ECharts | null } {
  const ready = ref(false);
  let chart: echarts.ECharts | null = null;
  let observer: ResizeObserver | null = null;
  let notified = false;
  /** 因为容器无尺寸而跳过了渲染，等尺寸出现后要补一次。 */
  let skippedNoSize = false;

  /** 图表的文字替代（S4-3）：canvas 里画的东西读屏读不到，必须挂个名字。 */
  function describe(el: HTMLElement): void {
    const explicit = typeof ariaLabel === "string" ? ariaLabel : ariaLabel?.value;
    const option = optionRef.value as Record<string, unknown> | null;
    const title = (option?.title as { text?: unknown } | undefined)?.text;
    const series = option?.series as Array<{ name?: string }> | undefined;
    const fallback = typeof title === "string" && title.trim() ? `图表：${title.trim()}` : series?.[0]?.name ? `图表：${series[0].name}` : "图表（数据见同页文字说明）";
    el.setAttribute("role", "img");
    el.setAttribute("aria-label", explicit?.trim() ? explicit.trim() : fallback);
  }

  function bindObserver(el: HTMLElement): void {
    if (observer !== null) {
      return;
    }
    observer = new ResizeObserver(() => {
      const el = containerRef.value;
      const hasSize = el !== null && el.clientWidth > 0 && el.clientHeight > 0;

      if (chart !== null) {
        if (hasSize) {
          chart.resize();
          return;
        }
        /* 尺寸归零说明容器被隐藏了（页签切走 / v-show 关掉）。
         *
         * 这里**必须先销毁实例**再返回，不能只跳过一次 resize：
         * ECharts 自己也在监听容器尺寸，容器变 0 时它会在内部重绘，
         * 拿不到画布尺寸就会把视图矩阵算成 null，随后抛
         * `Cannot read properties of null (reading '0')`。
         * 只要实例还活着，这次异常就避不掉 —— 实测在 200 ms 内连点 5 个页签
         * 必然复现（2026-11-15）。
         *
         * 销毁后 `chart = null`，切回页签时 ResizeObserver 会再报一次非零尺寸，
         * 走下面的重建分支。代价是重画一次（几十毫秒），换来控制台干净。
         */
        chart.dispose();
        chart = null;
        ready.value = false;
        notified = false;
        skippedNoSize = true;
        return;
      }
      // 之前因为 0 尺寸没敢 init，现在有尺寸了，补上
      if (skippedNoSize && hasSize) {
        skippedNoSize = false;
        render();
      }
    });
    observer.observe(el);
  }

  function render(): void {
    const el = containerRef.value;
    if (el === null) {
      return;
    }

    /* 容器尺寸为 0 时绝不能 init / setOption。
     *
     * 实测（2026-11-14，图谱视图）：容器在隐藏的标签页里（display:none）时
     * `clientWidth/clientHeight` 都是 0，ECharts 6 建 View 坐标系时
     * `viewCoordSysSetViewRect` 拿不到画布尺寸，`overallTrans` 保持 null，
     * 紧接着 `legacyCopyOverallTrans` 去 `copy(null)` 直接抛
     * `TypeError: Cannot read properties of null (reading '0')`。
     *
     * 后果不只是画不出来：异常把 setOption 之后的 `ready = true` 与 onReady
     * 回调一起中断，于是事件一条都绑不上，表现为「图能看、点了没反应」。
     *
     * 正确做法是等有尺寸再画——隐藏标签页切回来时 ResizeObserver 会报新尺寸，
     * 那时再 init。这也顺带修好了同一页里其他藏在标签页里的图表。
     */
    if (el.clientWidth === 0 || el.clientHeight === 0) {
      skippedNoSize = true;
      bindObserver(el);
      return;
    }

    if (chart === null) {
      chart = echarts.init(el, undefined, { renderer: "canvas" });
    }
    bindObserver(el);
    describe(el);
    const option = optionRef.value;
    if (option !== null) {
      /* 先 clear 再 setOption。
       *
       * ## 为什么单纯的 notMerge 不够（2026-11-15 实测）
       *
       * 图上「切图型后仍是旧图」排查了很久：kind / series / rows 三个状态
       * 都确认变了（调试角标可见），bundle 也确认是最新的，控制台无异常，
       * 但 canvas 画的一直是切之前的柱状图。
       *
       * 原因是 `setOption(option, true)` 的 notMerge 只做「组件级替换」，
       * 对**坐标系结构剧变**（category 轴 → value 轴、bar → scatter+custom）
       * 会保留内部 grid/轴实例，新 option 被套在旧坐标系上渲染，
       * 表现为「画布完全不变」——很容易误判成没触发重绘。
       *
       * clear() 会销毁内部所有组件实例，之后 setOption 是全新构建。
       * 代价是重绘一次（几十毫秒），换来结构变动时一定正确。 */
      chart.clear();
      chart.setOption(option, true);
      ready.value = true;
      // 容器刚从 display:none 变为可见时尺寸为 0，补一次 resize。
      //
      // resize 前必须再判一次尺寸：从「有尺寸」到「display:none」是同步生效的，
      // 而 setOption 之后、resize 之前可能正好被切走（实测 200 ms 内连点 5 个
      // 页签可复现）。此时 resize 会把 ECharts 内部视图矩阵算成 null，
      // 下一次重绘抛 `Cannot read properties of null (reading '0')`。
      if (el.clientWidth > 0 && el.clientHeight > 0) {
        chart.resize();
      }
      if (!notified) {
        notified = true;
        onReady?.(chart);
      }
    }
  }

  onMounted(render);

  /* flush: "post" —— 等 DOM 更新后再重绘。
   *
   * 默认的 "pre" 在组件更新之前触发，此时若 option 依赖了刚被替换的数据，
   * ECharts 拿到的还是上一次的布局尺寸（尤其是切图型会改变坐标轴结构时）。
   * 改成 post 后 render 在 DOM 打补丁之后执行，尺寸与结构都是新的。
   *
   * 这个改动同时也是「切图型后图不重绘」的修复：原来 default flush 下，
   * 极坐标/直角坐标结构剧变时 setOption(notMerge) 会静默不更新画布。 */
  watch([containerRef, optionRef], render, { flush: "post" });

  onBeforeUnmount(() => {
    observer?.disconnect();
    observer = null;
    chart?.dispose();
    chart = null;
  });

  // getChart 供需要绑定交互事件的图表使用（如图谱点击下钻）。
  // 不直接返回实例引用，是因为实例在首次 render 前为 null，返回值必须在调用时求值。
  return { ready, getChart: () => chart };
}

/* 图表配色与文字样式已迁到 utils/chart-theme.ts（8 个图表共用的唯一来源）。
   这里保留 re-export，是为了不打断既有 `import { CHART_COLORS } from "@/composables/useECharts"`
   —— 新代码请直接从 @/utils/chart-theme 引。 */
export { CHART_COLORS, CHART_TEXT_STYLE } from "@/utils/chart-theme";

/** 图表统一 tooltip 样式：白底细边柔影，与全站弹层一致。 */
export const CHART_TOOLTIP = {
  backgroundColor: "#ffffff",
  borderColor: "#e5e6eb",
  borderWidth: 1,
  padding: [8, 12],
  textStyle: { color: "#4e5969", fontSize: 12 },
  /* v2：tooltip 是浮层，保留阴影（它真的浮在内容上），但圆角归 0。
     与 .el-popper 的 --r-0 一致 —— 全站浮层只有一种形状。 */
  extraCssText: "box-shadow: 0 8px 24px rgba(0,0,0,0.08); border-radius: 0;",
} as const;
