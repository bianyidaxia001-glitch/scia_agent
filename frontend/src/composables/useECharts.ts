import * as echarts from "echarts/core";
import {
  BarChart,
  BoxplotChart,
  CustomChart,
  GaugeChart,
  GraphChart,
  HeatmapChart,
  LineChart,
  PieChart,
  RadarChart,
  ScatterChart,
} from "echarts/charts";
import {
  /* 全局 AxisPointer（B5-15）。两联图的 `axisPointer.link` 靠它。
   *
   * ⚠️ **实测结论（与最初判断相反）**：把它从注册列表里删掉，
   * `axisPointer.link` **仍然生效** —— 因为 `TooltipComponent` 把
   * AxisPointer 当依赖一起装进来了。所以「不注册就静默失效」是错的。
   *
   * 那为什么还显式注册？它的作用从「让它工作」变成「**不依赖传递依赖**」：
   * 将来若有人去掉 tooltip（比如做纯静态图），`link` 会在没有任何提示的情况下
   * 失效，而那时没人会想到去查「tooltip 顺带带了 axisPointer」这件事。
   * 显式列出来，这条依赖就有名字、能被 grep 到。 */
  AxisPointerComponent,
  DataZoomComponent,
  DatasetComponent,
  GraphicComponent,
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  RadarComponent,
  TitleComponent,
  ToolboxComponent,
  TooltipComponent,
  TransformComponent,
  VisualMapComponent,
} from "echarts/components";
import { CanvasRenderer, SVGRenderer } from "echarts/renderers";
import { onBeforeUnmount, onMounted, ref, watch, type Ref } from "vue";
import type { EChartsCoreOption } from "echarts/core";

/**
 * 按需注册：只引入项目实际用到的图表类型与组件，避免整包进入打包产物。
 *
 * ## ⚠️ 漏注册 = **静默画不出来**，不报错、不警告
 *
 * 这是本项目最难查的一类 bug。实测过三次，每次都是「配置完全正确、控制台干净、
 * 画布一片空白」：
 *
 * | 漏注册的组件 | 症状 |
 * |---|---|
 * | `MarkLineComponent` | 平行趋势图的零线虚线**消失**（其余元素正常） |
 * | `GraphicComponent` | 省域图的合规说明与「样本数」文字**消失** |
 * | `CustomChart` | 系数图的误差线 series 连点一起**不画**，控制台无报错 |
 *
 * 所以 B5-3 加了一组 SSR 回归测试（`tests/chart-ssr.spec.ts`）：每个组件注册后
 * 用 `renderToSVGString()` 断言产出里含 `<path>` / `<text>`。**未注册时是空 series，
 * 输出只有空 `<svg>`** —— 那条测试比任何单个功能都值。
 *
 * ## 为什么 2026-12-06 一次补齐 9 个
 *
 * B5-1 之前只注册了 7 个图表 + 10 个组件，够画现有 10 种图型，但把「能画的图」
 * 锁死在当前这批上。B5-2 要真森林图（`custom`）、B5-4 要 50 行（`dataZoom`）、
 * B5-13 要色盲安全模板（`visualMap`）、B5-14 拼图要矢量导出（`SVGRenderer`）——
 * 每一个都要求先有对应组件，否则写完整套配置也画不出来。
 *
 * `BoxplotChart` / `HeatmapChart` / `TransformComponent` 现在还没有调用方，
 * 先注册的理由是**体积可忽略**（各几百字节，gzip 后更小），而「以后加图型时
 * 忘了注册」的代价是一整轮排查。一次性把这条路上可能踩的坑填掉。
 */
echarts.use([
  BarChart,
  BoxplotChart,
  CustomChart,
  GaugeChart,
  GraphChart,
  HeatmapChart,
  LineChart,
  PieChart,
  RadarChart,
  ScatterChart,
  /* 多 grid 联动（B5-15）。显式声明见上方注释：不写它也能工作
     （tooltip 会顺带装），写它是为了「依赖有名字」。 */
  AxisPointerComponent,
  DataZoomComponent,
  DatasetComponent,
  GraphicComponent,
  GridComponent,
  LegendComponent,
  /* MarkAreaComponent 曾经从注册里移除过（2026-11-20）：当时它服务的 markArea
     配置已从 FigureView 删掉，注册与不注册渲染结果像素级一致，属无收益开销。
     现在回来了 —— B5-9 的误差棒要画置信区间带，那是 markArea 的典型用法，
     而「带宽」比「两根线」更符合统计图的读法。 */
  MarkAreaComponent,
  MarkLineComponent,
  RadarComponent,
  TitleComponent,
  ToolboxComponent,
  TooltipComponent,
  TransformComponent,
  VisualMapComponent,
  CanvasRenderer,
  /* SVGRenderer 服务矢量导出（B5-10）。
   *
   * **不能用 canvas 实例的 getDataURL('svg')**：那个方法在 canvas 渲染器下
   * 会**静默返回 PNG**（`data:image/png;base64,...`），后缀写 .svg 也能保存，
   * 但 Illustrator 打开是位图 —— 用户要到投稿被退才知道。
   * 正解是另建一个 `renderer: "svg"` 的隐藏实例。 */
  SVGRenderer,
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
export interface UseEChartsOptions {
  /**
   * 重新 setOption 时**不清空既有状态**（N1-4，2026-12-16）。
   *
   * 默认 false = 现在的 `chart.clear()` + `setOption(option, true)`（图型切换必须如此，
   * 见 render 里那段注释）。设 true 则改走 `setOption(option)` 合并：
   * **保留缩放/平移与已算好的节点坐标** —— 知识图谱的搜索/类型开关只改样式与
   * 节点集合，不该把整张图重排（实测：改前放大 3 格后输入 1 个字符，内容
   * bbox 从 216,352→244,382 变成 234,36→714,486，缩放回到 1）。
   *
   * 只给「同一个坐标系、不换图型」的图用（当前只有 GraphPanel）。
   */
  merge?: boolean;
}

export function useECharts(
  containerRef: Ref<HTMLElement | null>,
  optionRef: Ref<EChartsCoreOption | null>,
  onReady?: (chart: echarts.ECharts) => void,
  ariaLabel?: string | Ref<string>,
  opts?: UseEChartsOptions,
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
       * 代价是重绘一次（几十毫秒），换来结构变动时一定正确。
       *
       * ## opts.merge（N1-4，2026-12-16）
       *
       * 合并模式**不 clear、不带 notMerge**：让 ECharts 把新 option 并进旧模型。
       * 这样做保留两样 clear 会抹掉的东西：
       * ① 缩放/平移（graph 的 zoom/center 记在 series model 上）；
       * ② 力导向已算好的节点坐标（`graphSeries.preservedPoints` 按节点 id 存）。
       * 只有「同一坐标系、不换图型」的图（知识图谱）能用；别的图型仍走默认分支。 */
      if (opts?.merge === true) {
        chart.setOption(option);
      } else {
        chart.clear();
        chart.setOption(option, true);
      }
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
