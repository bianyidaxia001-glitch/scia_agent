import * as echarts from "echarts/core";
import {
  BarChart,
  GaugeChart,
  GraphChart,
  LineChart,
  PieChart,
  RadarChart,
} from "echarts/charts";
import {
  DatasetComponent,
  GridComponent,
  LegendComponent,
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
  DatasetComponent,
  GridComponent,
  LegendComponent,
  RadarComponent,
  TitleComponent,
  TooltipComponent,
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
 */
export function useECharts(
  containerRef: Ref<HTMLElement | null>,
  optionRef: Ref<EChartsCoreOption | null>,
): { ready: Ref<boolean>; getChart: () => echarts.ECharts | null } {
  const ready = ref(false);
  let chart: echarts.ECharts | null = null;
  let observer: ResizeObserver | null = null;

  function bindObserver(el: HTMLElement): void {
    if (observer !== null) {
      return;
    }
    observer = new ResizeObserver(() => {
      chart?.resize();
    });
    observer.observe(el);
  }

  function render(): void {
    const el = containerRef.value;
    if (el === null) {
      return;
    }
    if (chart === null) {
      chart = echarts.init(el, undefined, { renderer: "canvas" });
    }
    bindObserver(el);
    const option = optionRef.value;
    if (option !== null) {
      // notMerge：切换数据时彻底替换，避免旧系列残留
      chart.setOption(option, true);
      ready.value = true;
      // 容器刚从 display:none 变为可见时尺寸为 0，补一次 resize
      chart.resize();
    }
  }

  onMounted(render);

  watch([containerRef, optionRef], render);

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

/** 项目统一图表配色：主色为主，辅以绿 / 琥珀 / 中性灰，背景透明。 */
export const CHART_COLORS = ["#2563eb", "#16a34a", "#d97706", "#86909c", "#7c3aed"];

/** 图表内统一字体与文字色，保证与全站设计系统一致。 */
export const CHART_TEXT_STYLE = {
  fontFamily:
    '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
  color: "#86909c",
} as const;

/** 图表统一 tooltip 样式：白底细边柔影，与全站弹层一致。 */
export const CHART_TOOLTIP = {
  backgroundColor: "#ffffff",
  borderColor: "#e5e6eb",
  borderWidth: 1,
  padding: [8, 12],
  textStyle: { color: "#4e5969", fontSize: 12 },
  extraCssText: "box-shadow: 0 8px 24px rgba(0,0,0,0.08); border-radius: 8px;",
} as const;
