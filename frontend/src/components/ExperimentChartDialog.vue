<script setup lang="ts">
/**
 * 实验出图（D1）。
 *
 * ## 三个必须说清的设计选择
 *
 * ### 1. 为什么 X 轴来自「多条记录」而不是「这一条」
 *
 * 一条实验只有一组参数，单条出图只能画出一个点 —— 那不是图。
 * 所以面板打开时取的是**同一课题下该用户的全部实验**，
 * X 轴 = 各条记录的某个条件值（激光功率 200/250/300）。
 *
 * ### 2. 为什么预览与「存到图库」都走真实 ECharts 实例
 *
 * 存进图库的必须是 PNG（图库只收 PNG，SVG 有脚本执行面）。
 * 而 PNG 只能从**真实渲染过的 canvas** 导出 —— 所以不能「在后端按配置画」。
 * 好处是用户看到的预览与他存下来的那张**逐像素相同**，不存在
 * 「预览好看、导出走样」这类问题。
 *
 * ### 3. 为什么默认散点而不是柱状
 *
 * 条件是**连续量**（功率、速度、层厚），散点能看出趋势；
 * 柱状图在 X 有 10 个取值时会变成一堆细条，什么也读不出来。
 * 柱状仍然是可选的（适合「不同扫描策略」这类离散条件）。
 */
import { computed, nextTick, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type { EChartsCoreOption } from "echarts";

import { apiCreateFigure } from "@/api/figures";
import { apiGetExperimentChartData, type ExperimentChartData } from "@/api/experiments";
import { useECharts } from "@/composables/useECharts";
import { CHART_COLORS, CHART_TEXT_STYLE } from "@/utils/chart-theme";
import { messageOf } from "@/utils/paperError";

interface Props {
  modelValue: boolean;
  /** 锚点记录：用来确定看哪批数据（同课题的全部实验） */
  recordId: string | null;
  /** 预填的配置（从图库「重算」进来时用） */
  preset?: { xKey: string; yKey: string; kind: string } | null;
}

const props = withDefaults(defineProps<Props>(), { preset: null });
const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  (e: "saved", figureId: string): void;
}>();

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit("update:modelValue", value),
});

type ChartKind = "scatter" | "bar" | "line";

const KIND_LABELS: Record<ChartKind, string> = {
  scatter: "散点图",
  bar: "柱状图",
  line: "折线图",
};

const xKey = ref<string>("");
const yKey = ref<string>("");
const kind = ref<ChartKind>("scatter");

/* ---------------- 误差线（D3） ----------------
 *
 * ## 三种口径的换算放在前端，但不重复后端那套公式
 *
 * 后端 `error_bar()` 已经把 `sd`/`n` 算好放进 series（实际是给原值，
 * 由前端按口径切）。口径切换是纯展示行为，不该再发一次请求 ——
 * 用户点一下 SD→SEM 就要看到线立刻变短。
 *
 * 但公式必须与后端一致，否则「同一个实验在实验页和导出图里误差线不一样」。
 * 所以这里照抄同一组公式，并在单测里对着同一批数字核对（见
 * `tests/error-bars.spec.ts`）。
 */
/**
 * `custom` 系列 `renderItem` 拿到的 api 只需要 `coord`。
 *
 * 不引 echarts 的 `CustomSeriesRenderItemAPI`：它在不同小版本间搬过位置，
 * 而这里只用到一个方法 —— 自己声明更稳，且 `coord` 的签名是稳定的。
 */
interface CustomRenderApi {
  coord(point: [number, number]): [number, number];
  value(index: number): number;
}

const loading = ref(false);
const saving = ref(false);
const loadError = ref<string>("");
const data = ref<ExperimentChartData | null>(null);
const canvasRef = ref<HTMLElement | null>(null);

const series = computed(() => data.value?.series ?? []);
const canPlot = computed(
  () => xKey.value !== "" && yKey.value !== "" && series.value.length > 0,
);

/**
 * X 轴是否适合散点/折线。
 *
 * 判据：X 值互不相同。有重复值时散点会叠在一起（同一功率测了三次），
 * 那时柱状（按记录分组）更易读。**只作为提示，不阻止用户选** ——
 * 重复值叠点在有抖动设置时也是合理的表达，我们没有资格替他决定。
 */
const hasDuplicateX = computed(() => {
  const seen = new Set<number>();
  for (const point of series.value) {
    if (seen.has(point.x)) return true;
    seen.add(point.x);
  }
  return false;
});

const yUnit = computed(() => {
  const first = series.value[0];
  if (first === undefined) return "";
  /* `y_raw` 形如 `"99.2"` 或 `"99.2 %"`。只有在原值里能看出单位时才提示，
     不猜 —— 猜出来的单位写进图注比不写更误导。 */
  const raw = first.y_raw;
  const numeric = /^-?\d+(?:\.\d+)?/;
  const rest = raw.replace(numeric, "").trim();
  return rest;
});

type ErrorMode = "none" | "sd" | "sem" | "ci95";

const ERROR_LABELS: Record<ErrorMode, string> = {
  none: "不画",
  sd: "SD（标准差）",
  sem: "SEM（标准误）",
  ci95: "95% CI",
};

const errorMode = ref<ErrorMode>("none");

/** 95% 双侧正态分位数。与后端 `_Z95` 同一个值。 */
const Z95 = 1.96;

/**
 * 按口径算误差线**半宽**。
 *
 * 返回 `null` 表示这个点没有误差线 —— 与「误差为 0」是两件事：
 * 后者画一条隐形的线，前者根本不画。用 0 兜底等于宣称
 * 「测了很多次且完全一致」，那是编造数据。
 */
function errorHalf(point: { sd: number | null; n: number | null }): number | null {
  if (errorMode.value === "none") return null;
  if (point.sd === null) return null;
  if (errorMode.value === "sd") return point.sd;
  if (point.n === null || point.n < 1) return null;
  const sem = point.sd / Math.sqrt(point.n);
  return errorMode.value === "sem" ? sem : Z95 * sem;
}

/** 当前口径能不能算。不能算时把选项禁用掉，而不是让用户选完看不到线。 */
const canUseSem = computed(() => (data.value?.with_n ?? 0) > 0);
const canUseErrorBar = computed(() => (data.value?.with_sd ?? 0) > 0);

/** 切完轴之后如果当前口径已不可用，自动退回「不画」*/
watch([canUseErrorBar, canUseSem], ([hasSd, hasN]) => {
  if (!hasSd && errorMode.value !== "none") {
    errorMode.value = "none";
  } else if (!hasN && (errorMode.value === "sem" || errorMode.value === "ci95")) {
    errorMode.value = "sd";
  }
});
const option = computed<EChartsCoreOption | null>(() => {
  if (!canPlot.value) return null;
  const points = series.value;
  const label = `${yKey.value}${yUnit.value ? ` / ${yUnit.value}` : ""}`;

  if (kind.value === "scatter") {
    return {
      textStyle: CHART_TEXT_STYLE,
      grid: { left: 56, right: 24, top: 28, bottom: 48 },
      tooltip: {
        trigger: "item",
        formatter: (params: { data: { value: [number, number]; record: string } }) => {
          const [x, y] = params.data.value;
          return `${xKey.value}：${x}<br/>${label}：${y}<br/><span style="opacity:.65">${params.data.record}</span>`;
        },
      },
      xAxis: {
        type: "value",
        name: xKey.value,
        nameLocation: "middle",
        nameGap: 28,
        nameTextStyle: { ...CHART_TEXT_STYLE },
        splitLine: { lineStyle: { color: "var(--rule)" } },
      },
      yAxis: {
        type: "value",
        name: label,
        nameLocation: "middle",
        nameGap: 44,
        nameTextStyle: { ...CHART_TEXT_STYLE },
        scale: true,
        splitLine: { lineStyle: { color: "var(--rule)" } },
      },
      series: [
        {
          type: "scatter",
          symbolSize: 11,
          itemStyle: { color: CHART_COLORS[0] },
          data: points.map((point) => ({
            value: [point.x, point.y],
            record: point.title,
          })),
        },
        /* 误差线用**自定义 series** 画，不用 markLine。
           ## 为什么不用 markLine（项目里踩过两次）
           `markLine` 在「value 轴 + 散点」下有三种写法都画不出来：
           - `coord: [[x, y1], [x, y2]]` 需要 xAxisIndex / yAxisIndex 同时正确
           - 每个点一条 markLine 要 `data` 里嵌数组，类型与位置都易错
           - 它属于「标注」层，在某些 renderer 下被散点盖住
           `custom` 系列直接给 `renderItem` 画两条线段 + 两个横帽，
           位置用 `api.coord()` 换算，与数据点共用同一套坐标系 —— 它不会歪。

           ## 为什么横帽宽度按像素给
           误差线的横帽是**图形记号**而不是数据，宽度不该随缩放变化。
           用固定 4px 是学术图的通行做法（SigmaPlot / Prism 都是这样）。 */
        {
          type: "custom",
          silent: true,
          z: 3,
          /* ## data 必须是**数值数组**，不能是对象
             custom series 的 `api.value(i)` 读的是数据项的**第 i 维**。
             传 `[{point, index}]` 这种对象数组时 `api.value(0)` 永远拿不到数，
             `renderItem` 静默返回 null —— 图上什么都不画，且**不报错**。
             （这次就是这样：像素数一个都没变，但控制台干净。）

             三维分别是：x、下界、上界。上下界在渲染时算好，
             `renderItem` 里只做坐标换算，不再碰业务数据。 */
          dimensions: ["x", "low", "high"],
          data: points
            .map((point) => {
              const half = errorHalf(point);
              return half === null ? null : [point.x, point.y - half, point.y + half];
            })
            .filter((row): row is [number, number, number] => row !== null),
          renderItem: (_params: unknown, api: CustomRenderApi) => {
            const x = Number(api.value(0));
            const low = Number(api.value(1));
            const high = Number(api.value(2));
            if (!Number.isFinite(x) || !Number.isFinite(low) || !Number.isFinite(high)) {
              return null;
            }
            const [cx, cyTop] = api.coord([x, high]);
            const [, cyBottom] = api.coord([x, low]);
            const cap = 4;
            return {
              type: "group",
              children: [
                {
                  type: "line",
                  shape: { x1: cx, y1: cyTop, x2: cx, y2: cyBottom },
                  style: { stroke: CHART_COLORS[0], lineWidth: 1 },
                },
                {
                  type: "line",
                  shape: { x1: cx - cap, y1: cyTop, x2: cx + cap, y2: cyTop },
                  style: { stroke: CHART_COLORS[0], lineWidth: 1 },
                },
                {
                  type: "line",
                  shape: { x1: cx - cap, y1: cyBottom, x2: cx + cap, y2: cyBottom },
                  style: { stroke: CHART_COLORS[0], lineWidth: 1 },
                },
              ],
            };
          },
        },
      ],
    };
  }

  const categories = points.map((point) => `${point.x}`);
  return {
    textStyle: CHART_TEXT_STYLE,
    grid: { left: 56, right: 24, top: 28, bottom: 48 },
    tooltip: { trigger: "axis" },
    xAxis: {
      type: "category",
      name: xKey.value,
      nameLocation: "middle",
      nameGap: 28,
      nameTextStyle: { ...CHART_TEXT_STYLE },
      data: categories,
    },
    yAxis: {
      type: "value",
      name: label,
      nameLocation: "middle",
      nameGap: 44,
      nameTextStyle: { ...CHART_TEXT_STYLE },
      scale: true,
      splitLine: { lineStyle: { color: "var(--rule)" } },
    },
    series: [
      {
        type: kind.value,
        itemStyle: { color: CHART_COLORS[0] },
        data: points.map((point) => point.y),
      },
      /* 柱状/折线的误差线：x 是**类别下标**（0..n-1），不是原始值。
         因为这两类图的 xAxis 是 category 轴，`api.coord` 要的是下标。 */
      {
        type: "custom",
        silent: true,
        z: 3,
        /* 与散点同理：data 必须是数值数组。
           这里 x 是**类别下标**（category 轴上 `api.coord` 认下标）。 */
        dimensions: ["index", "low", "high"],
        data: points
          .map((point, index) => {
            const half = errorHalf(point);
            return half === null ? null : [index, point.y - half, point.y + half];
          })
          .filter((row): row is [number, number, number] => row !== null),
        renderItem: (_params: unknown, api: CustomRenderApi) => {
          const index = Number(api.value(0));
          const low = Number(api.value(1));
          const high = Number(api.value(2));
          if (!Number.isFinite(index) || !Number.isFinite(low) || !Number.isFinite(high)) {
            return null;
          }
          const [cx, cyTop] = api.coord([index, high]);
          const [, cyBottom] = api.coord([index, low]);
          const cap = 4;
          return {
            type: "group",
            children: [
              {
                type: "line",
                shape: { x1: cx, y1: cyTop, x2: cx, y2: cyBottom },
                style: { stroke: CHART_COLORS[0], lineWidth: 1 },
              },
              {
                type: "line",
                shape: { x1: cx - cap, y1: cyTop, x2: cx + cap, y2: cyTop },
                style: { stroke: CHART_COLORS[0], lineWidth: 1 },
              },
              {
                type: "line",
                shape: { x1: cx - cap, y1: cyBottom, x2: cx + cap, y2: cyBottom },
                style: { stroke: CHART_COLORS[0], lineWidth: 1 },
              },
            ],
          };
        },
      },
    ],
  };
});

const { getChart } = useECharts(
  canvasRef,
  option,
  undefined,
  computed(() => `实验出图：${xKey.value} × ${yKey.value}`),
);

/**
 * 拉数据。
 *
 * `preset` 只在**首次打开**时用一次：之后用户在面板里改了选择，
 * 再关再开应该是他上次的选择（面板自己记住），不该被 preset 抢回去。
 */
let presetApplied = false;

async function load(): Promise<void> {
  if (props.recordId === null) return;
  loading.value = true;
  loadError.value = "";
  try {
    /* 第一次请求**不带 x/y**：目的是拿可选轴（下拉框的内容）。
       带了键也只是多算一遍点，而下拉框还得靠 `x_keys` / `y_keys`。 */
    const result = await apiGetExperimentChartData(props.recordId);
    if (!presetApplied && props.preset !== null) {
      presetApplied = true;
      xKey.value = result.x_keys.includes(props.preset.xKey) ? props.preset.xKey : "";
      yKey.value = result.y_keys.includes(props.preset.yKey) ? props.preset.yKey : "";
      const presetKind = props.preset.kind;
      if (presetKind === "scatter" || presetKind === "bar" || presetKind === "line") {
        kind.value = presetKind;
      }
      /* preset 指向的键可能已经在可选列表里消失（记录被删/改名）——
         那时给它一个明确的提示，而不是留两个空下拉让人以为面板坏了。 */
      if (xKey.value === "" || yKey.value === "") {
        ElMessage.warning("这张图的原始参数已不存在，请重新选择 X / Y 轴");
      }
    } else {
      if (xKey.value === "" && result.x_keys.length > 0) {
        xKey.value = result.x_keys[0];
      }
      if (yKey.value === "" && result.y_keys.length > 0) {
        yKey.value = result.y_keys[0];
      }
    }
    /* 只保留轴清单，点由 `loadSeries` 去取 —— 上面那次请求没带键，
       所以它的 `series` 一定是空的（后端约定：不传键只回轴）。 */
    data.value = { ...result, series: [], skipped: 0 };
    await loadSeries();
  } catch (error) {
    loadError.value = messageOf(error, "取实验数据失败");
    data.value = null;
  } finally {
    loading.value = false;
  }
}

/**
 * 按当前 X/Y 取点。
 *
 * ## 为什么单独一次请求，而不是第一次就带上键
 *
 * 第一次请求时还不知道该选哪组键（要靠回来的 `x_keys` 才决定默认值）。
 * 硬把「拿轴」和「拿点」压成一次请求，就得在前端猜一组键 ——
 * 猜错的表现是「面板一打开就有图，但换了 X 轴图不变」，
 * 那种错比多一次请求严重得多。
 *
 * ## 为什么请求回来要检查键还是不是当前值
 *
 * 用户连点两个不同的 X 轴时，两个请求都在飞。先发的可能后到 ——
 * 那块旧数据会把新选择覆盖掉，表现为「选了 A 却显示 B 的图」。
 * 用「回来时对一下序号」挡住它。也可以用 AbortController 取消旧请求，
 * 但那要管理它的生命周期（组件卸载、重复创建），而这里一个自增序号就够。
 */
let seriesSeq = 0;
const seriesLoading = ref(false);

async function loadSeries(): Promise<void> {
  if (props.recordId === null || xKey.value === "" || yKey.value === "") {
    if (data.value !== null) {
      data.value = { ...data.value, series: [], skipped: 0, with_sd: 0, with_n: 0 };
    }
    return;
  }
  const seq = ++seriesSeq;
  const wantX = xKey.value;
  const wantY = yKey.value;
  seriesLoading.value = true;
  try {
    const result = await apiGetExperimentChartData(props.recordId, wantX, wantY);
    if (seq !== seriesSeq) return; // 有更新的请求在飞，丢弃这次
    if (xKey.value !== wantX || yKey.value !== wantY) return;
    /* 保留第一次拿到的轴清单（这次请求也会带回来，但用它覆盖没必要） */
    data.value = {
      x_keys: result.x_keys,
      y_keys: result.y_keys,
      series: result.series,
      skipped: result.skipped,
      total_records: result.total_records,
      with_sd: result.with_sd,
      with_n: result.with_n,
    };
  } catch (error) {
    if (seq !== seriesSeq) return;
    loadError.value = messageOf(error, "取实验数据失败");
  } finally {
    if (seq === seriesSeq) seriesLoading.value = false;
  }
}

watch([xKey, yKey], () => {
  /* 首次载入时 `load` 自己会调一次，这里跳过避免重复请求 */
  if (loading.value) return;
  void loadSeries();
});

watch(
  () => [props.modelValue, props.recordId] as const,
  ([open]) => {
    if (!open) {
      presetApplied = false;
      return;
    }
    void nextTick(() => {
      void load();
    });
  },
  { immediate: true },
);

/**
 * `data:image/png;base64,…` → Blob。
 *
 * ## 为什么不用 `fetch(dataUrl).then(r => r.blob())`
 *
 * 这是最常见的写法，但它在**本项目的 CSP 下必然失败**：
 * `connect-src 'self'` 覆盖 `fetch` 的目标协议，`data:` 不在白名单里，
 * 浏览器直接抛 `TypeError: Failed to fetch`。而那个错误信息
 * 完全看不出是 CSP 的问题（控制台那条 CSP 违规提示要往上翻很多行）。
 *
 * `atob` 是纯字符串解码，不发起任何请求，所以与 CSP 无关。
 */
function dataUrlToBlob(dataUrl: string): Blob {
  const comma = dataUrl.indexOf(",");
  const meta = dataUrl.slice(0, comma);
  const payload = dataUrl.slice(comma + 1);
  const binary = atob(payload);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  const mime = /data:([^;]+)/.exec(meta)?.[1] ?? "image/png";
  return new Blob([bytes], { type: mime });
}

/**
 * 存进图库。
 *
 * ## 为什么 `pixelRatio: 2`
 *
 * 1 倍在 300dpi 下锯齿明显（散点符号的圆边尤其），2 倍是「肉眼分辨不出」
 * 与「文件不至于太大」的平衡点。实验图通常 800×500，2 倍约 200KB。
 *
 * ## 为什么尺寸也一起报
 *
 * 图库用 `width/height/dpi` 算「单栏还是双栏」，但它**不解码 PNG**
 * （解一张 1.5MB 的图要几百毫秒）。canvas 本来就知道自己多少像素，
 * 顺手带上是零成本的。
 */
async function saveToLibrary(): Promise<void> {
  if (!canPlot.value || props.recordId === null) return;
  const chart = getChart();
  if (chart === null) {
    ElMessage.error("图还没画出来，稍等一下再试");
    return;
  }
  saving.value = true;
  try {
    const dataUrl = chart.getDataURL({
      type: "png",
      pixelRatio: 2,
      backgroundColor: "#ffffff",
    });
    /* **不要用 `fetch(dataUrl)` 转 Blob**。
       后端的 CSP 是 `connect-src 'self'`，而 `fetch("data:…")` 属于
       connect-src 管辖 —— 会被浏览器拦掉，报一个看不出原因的
       `TypeError: Failed to fetch`。手工解 base64 完全不过网络层，
       也不受任何 CSP 限制。 */
    const blob = dataUrlToBlob(dataUrl);
    const created = await apiCreateFigure(blob, {
      title: `${yKey.value} × ${xKey.value}`,
      source: "experiment",
      chartKind: kind.value,
      width: chart.getWidth() * 2,
      height: chart.getHeight() * 2,
      dpi: 300,
      sourceId: props.recordId,
      /* 快照与配置一起存：数据变了靠它比对。
         存的是**当前面板里的实际点**，不是重新请求一遍 ——
         用户看到的就是存下来的，两边不会差一次请求的时间。 */
      chartSpec: {
        x_key: xKey.value,
        y_key: yKey.value,
        kind: kind.value,
        series: series.value.map((point) => ({
          record_id: point.record_id,
          title: point.title,
          x: point.x,
          y: point.y,
        })),
      },
    });
    ElMessage.success("已存进图库");
    emit("saved", created.id);
    visible.value = false;
  } catch (error) {
    ElMessage.error(messageOf(error, "存图失败"));
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-dialog
    v-model="visible"
    title="实验出图"
    width="min(880px, 96vw)"
    append-to-body
    destroy-on-close
  >
    <div v-loading="loading" class="exp-chart">
      <p v-if="loadError !== ''" class="exp-chart__error">{{ loadError }}</p>

      <div class="exp-chart__bar">
        <label class="exp-chart__field">
          <span class="exp-chart__label">X 轴（实验条件）</span>
          <el-select v-model="xKey" size="small" :disabled="loading" placeholder="选条件">
            <el-option
              v-for="key in data?.x_keys ?? []"
              :key="key"
              :label="key"
              :value="key"
            />
          </el-select>
        </label>
        <label class="exp-chart__field">
          <span class="exp-chart__label">Y 轴（测量指标）</span>
          <el-select v-model="yKey" size="small" :disabled="loading" placeholder="选指标">
            <el-option
              v-for="key in data?.y_keys ?? []"
              :key="key"
              :label="key"
              :value="key"
            />
          </el-select>
        </label>
        <label class="exp-chart__field exp-chart__field--kind">
          <span class="exp-chart__label">图型</span>
          <el-select v-model="kind" size="small">
            <el-option
              v-for="(label, key) in KIND_LABELS"
              :key="key"
              :label="label"
              :value="key"
            />
          </el-select>
        </label>
        <!-- 误差线口径（D3）。
             三档里 SEM / 95%CI 需要样本量 n，缺 n 时把它们禁用并说明原因 ——
             让用户选一个算不出来的口径、再在图上什么都不画，是最差的反馈。 -->
        <label class="exp-chart__field exp-chart__field--kind">
          <span class="exp-chart__label">误差线</span>
          <el-select
            v-model="errorMode"
            size="small"
            :disabled="!canUseErrorBar"
            :title="
              canUseErrorBar
                ? ''
                : '这批数据没有标准差（sd），画不了误差线。在实验记录的指标里补上 sd'
            "
          >
            <el-option
              v-for="(label, key) in ERROR_LABELS"
              :key="key"
              :label="label"
              :value="key"
              :disabled="
                !canUseErrorBar ||
                ((key === 'sem' || key === 'ci95') && !canUseSem)
              "
            />
          </el-select>
        </label>
      </div>

      <p v-if="data !== null" class="exp-chart__hint">
        <template v-if="series.length > 0">
          共 {{ series.length }} 个点，来自 {{ data.total_records }} 条实验
        </template>
        <template v-else>
          这几条实验里没有同时带「{{ xKey || "?" }}」和「{{ yKey || "?" }}」的记录
        </template>
        <template v-if="data.skipped > 0">
          ；另有 {{ data.skipped }} 条缺少其中一项，未计入
        </template>
        <template v-if="hasDuplicateX && kind === 'scatter'">
          。X 轴有重复值，散点会叠在一起 —— 可换柱状图
        </template>
        <template v-if="(data.with_sd ?? 0) > 0 && (data.with_n ?? 0) === 0">
          。有 {{ data.with_sd }} 个点带标准差但没有样本量 n，只能画 SD；
          SEM 与 95%CI 需要 n
        </template>
      </p>

      <div v-show="canPlot" v-loading="seriesLoading" ref="canvasRef" class="exp-chart__canvas" />

      <el-empty
        v-if="!loading && loadError === '' && !canPlot"
        description="选好 X 与 Y 轴就能出图"
        :image-size="72"
      />
    </div>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button
        type="primary"
        :loading="saving"
        :disabled="!canPlot"
        @click="saveToLibrary"
      >
        存进我的图库
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.exp-chart {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 320px;
}

.exp-chart__bar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.exp-chart__field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  flex: 1 1 200px;
}

.exp-chart__field--kind {
  flex: 0 0 140px;
}

.exp-chart__label {
  color: var(--ink-400);
  font-size: 11.5px;
}

.exp-chart__hint {
  margin: 0;
  color: var(--ink-600);
  font-size: 11.5px;
  line-height: 1.7;
}

.exp-chart__error {
  margin: 0;
  padding: 8px 10px;
  border-left: 2px solid var(--seal);
  background: var(--paper-2);
  color: var(--ink-900);
  font-size: 13.5px;
}

/* 容器必须有确定高度：ECharts 在 0 尺寸下 init 会抛 null 矩阵，
   而那个异常会中断后续的事件绑定 —— 表现为「图能看，但点不动」。 */
.exp-chart__canvas {
  width: 100%;
  height: 360px;
}
</style>
