<script setup lang="ts">
/**
 * 引用网络图（B3-23）：以一篇文献为中心，画它引用了谁 / 谁引用了它。
 *
 * ## 为什么用对话框而不是跳到 /graph
 *
 * 用户的动作是「这篇不错，看看它引了谁」——一个**就地**的追问。跳页会丢掉
 * 检索上下文（当前批次、勾选状态、滚动位置），回来还得重新找那一条。
 * 对话框关掉就还在原地。
 *
 * ## 为什么种子节点单独画，不混在 series.data 里
 *
 * 种子要「大一圈 + 实心 + 固定在中心」，邻居是散开的。混在一起只能靠
 * `symbolSize` 的数值差去区分，而力导向布局会让它跑到边上 ——
 * 那张图就变成「一堆点里有一个稍大的」，读不出「谁是中心」。
 * 这里把种子固定在画布中心（`fixed: true` + `x/y`），邻居围绕它排布。
 *
 * ## 为什么节点数有上限且要说明截断
 *
 * 一篇综述有 200 条参考文献，全画出来是一团线。默认 20 个，
 * 截断时**必须写出来**：不写用户会以为「这篇只引了 20 篇」。
 *
 * ## 可拖拽缩放（B3-24），但要给「重置布局」
 *
 * `roam: true` 让用户能拖动、滚轮缩放 —— 邻居多的时候需要铺开看。
 * 代价是位置会被拖乱，而**位置本身是信息**（同一篇文献每次打开都在同一方位）。
 * 所以工具栏放一个「重置布局」：它按当前的种子与邻居重新算圆周排布，
 * 不需要重新请求接口。
 *
 * ## 点节点跳详情（B3-24）
 *
 * - **已在库** → `view-document` 事件，父组件跳阅读器（那里能读原文）；
 * - **未入库** → 不当成错误：提示「未入库」，并说明下一步（用「引文扩展」导入）。
 *   静默无反应会让人以为图坏了。
 *
 * 点击用 ECharts 的 `click` 事件而不是 DOM —— canvas 上没有节点元素。
 *
 * ## 空图与失败要分开呈现
 *
 * - 没有 DOI → 说「补 DOI 后再试」（后端已顶到 failed 第一条）；
 * - 源不支持这个方向 → 说清是哪个源；
 * - 真的没有引用关系 → 说「这个方向没有可扩展的引文」。
 * 三种都显示成「暂无数据」的话，用户不知道下一步该做什么。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";

import { apiDocumentCitationGraph } from "@/api/library";
import { ApiRequestError } from "@/api/http";
import { useECharts } from "@/composables/useECharts";
import { CHART_FONT } from "@/utils/chart-theme";
import type { CitationGraph } from "@/types/api";
import type { EChartsCoreOption } from "echarts/core";

const props = defineProps<{
  modelValue: boolean;
  /** 种子文献 id */
  documentId: string;
  /** 种子标题（图还没加载出来时先显示，避免一片空白） */
  documentTitle?: string;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  /** 点了「已在库」的节点：父组件负责跳过去（B3-24） */
  (e: "view-document", documentId: string): void;
  /**
   * 「查这批文献」（B3-25）：带上**种子 + 该节点**里已在库的那些 id。
   *
   * 父组件负责跳文献库（`/library?ids=...`）。为什么由父组件跳：
   * 对话框不知道自己是「从文献库打开」还是「从检索页打开」，
   * 跳转后的返回路径不一样，放在父组件更清楚。
   */
  (e: "query-batch", documentIds: string[]): void;
  /** 「以此为主题生成综述」（B3-25）：带节点标题，父组件跳综述页并预填。 */
  (e: "review-topic", topic: string): void;
}>();

const direction = ref<"references" | "citations">("references");
const loading = ref(false);
const graph = ref<CitationGraph | null>(null);
const errorText = ref("");

const chartEl = ref<HTMLElement | null>(null);
const option = ref<EChartsCoreOption | null>(null);

/**
 * 绑定节点点击（B3-24）。
 *
 * `rebuilt` 用来防重复绑定：`useECharts` 的 onReady 在容器尺寸从 0 变正时
 * 会再调一次（页签切回、对话框重开），同一次实例会被绑两三遍 ——
 * 表现是点一下节点跳两次（第二次带着已经不存在的路由状态）。
 */
let boundChart: unknown = null;
useECharts(
  chartEl,
  option,
  (chart) => {
    if (boundChart === chart) return;
    boundChart = chart;
    chart.on("click", (params: unknown) => {
      const event = params as { dataType?: string; data?: { id?: unknown } } | null;
      if (event?.dataType !== "node") return;
      const id = event.data?.id;
      if (typeof id !== "string") return;
      onNodeClick(id);
    });
  },
  "引用网络图：中心是当前文献，周围是它的引用关系",
);

/**
 * 点了一个节点。
 *
 * 种子节点不做事（已经在看它了）。邻居分两种情况，都要有回应 ——
 * 未入库的**不能静默无反应**，那会让人以为图坏了。
 */
function onNodeClick(id: string): void {
  const data = graph.value;
  if (data === null || id === data.seed.id) return;
  const node = data.nodes.find((item) => item.id === id);
  if (node === undefined) return;
  if (node.in_library && node.document_id !== null) {
    emit("view-document", node.document_id);
    return;
  }
  ElMessage.info(`《${truncate(node.label, 20)}》还没入库，可在文献库用「引文扩展」导入`);
}

/* ---------------- 节点动作（B3-25） ---------------- */

const nodeMenu = ref<{ id: string; x: number; y: number }>({ id: "", x: 0, y: 0 });

/**
 * 打开某个节点的右键菜单。
 *
 * 贴边翻转：菜单宽约 148px、高约 56px，光标在视口右/下边缘时不翻会被裁掉
 * （对话框本身是 fixed 居中，视口坐标与它一致）。算术与 `utils/contextMenu.ts`
 * 同口径，但只有两个固定宽度的项，不值得引那一整套。
 */
function openNodeMenu(node: { id: string }, event: MouseEvent): void {
  const MENU_W = 152;
  const MENU_H = 60;
  const x = Math.min(event.clientX, window.innerWidth - MENU_W - 8);
  const y = Math.min(event.clientY, window.innerHeight - MENU_H - 8);
  nodeMenu.value = { id: node.id, x: Math.max(8, x), y: Math.max(8, y) };
}

function closeNodeMenu(): void {
  nodeMenu.value = { id: "", x: 0, y: 0 };
}

/**
 * 「查这批文献」：把**种子 + 这一篇**里已在库的 id 交给父组件。
 *
 * ## 为什么只带已在库的
 *
 * 「查这批」是去文献库看这批的落地情况（题录、原文、附件）。未入库的在库里
 * 没有对应物 —— 带上它们的 key 只会得到「库里没有这篇」，那不是查询的意义。
 * 一篇都没有时**不跳**：跳过去只会是一张空表，用户会以为库空了。
 */
function emitQueryBatch(node: { id: string; label: string; in_library: boolean; document_id: string | null }): void {
  const ids: string[] = [];
  const seed = graph.value?.seed;
  if (seed?.document_id) ids.push(seed.document_id);
  if (node.document_id) ids.push(node.document_id);
  if (ids.length === 0) {
    ElMessage.info("这批文献都还没入库。先在文献库用「引文扩展」把它们导入，再来查");
    closeNodeMenu();
    return;
  }
  closeNodeMenu();
  emit("query-batch", ids);
}

/**
 * 重置布局（B3-24 的配套）。
 *
 * 拖动缩放会把圆周排布拖乱，而位置本身是信息（同一篇文献每次都在同一方位）。
 * 重置**不重新请求**：种子与邻居都没变，重算一遍坐标即可 —— 重请求要等 2–5 秒，
 * 只为把点摆回去不值得。
 */
function resetLayout(): void {
  if (graph.value === null) return;
  option.value = buildOption(graph.value);
}

/** 邻居节点在画布上的半径（相对画布短边）。种子固定居中。 */
const NEIGHBOR_RADIUS = 0.34;

async function loadGraph(): Promise<void> {
  if (props.documentId === "") {
    return;
  }
  loading.value = true;
  errorText.value = "";
  try {
    graph.value = await apiDocumentCitationGraph(props.documentId, {
      direction: direction.value,
      limit: 20,
    });
    option.value = buildOption(graph.value);
  } catch (error) {
    graph.value = null;
    option.value = null;
    errorText.value = error instanceof ApiRequestError ? error.message : "引用网络加载失败";
    ElMessage.error(errorText.value);
  } finally {
    loading.value = false;
  }
}

/**
 * 构造 ECharts option。
 *
 * 邻居位置**预先算好**（圆周均分）而不是交给力导向：力导向每次打开位置都不同，
 * 「上次在右上的那篇」这次跑到左下，人会以为换了一批文献。
 * 固定的圆周排布让同一篇文献的图每次都长一样，便于对照。
 */
function buildOption(data: CitationGraph): EChartsCoreOption {
  const neighbors = data.nodes;
  const total = Math.max(neighbors.length, 1);

  const nodes = [
    {
      id: data.seed.id,
      name: data.seed.label,
      x: 0,
      y: 0,
      fixed: true,
      symbolSize: 46,
      itemStyle: { color: "#16181d", borderWidth: 0 },
      label: { show: true, position: "bottom", distance: 8, fontSize: 11.5, fontWeight: 600 },
      category: "seed",
    },
    ...neighbors.map((node, index) => {
      const angle = (Math.PI * 2 * index) / total - Math.PI / 2;
      return {
        id: node.id,
        name: node.label,
        // 布局用极坐标算，单位不重要（ECharts 会按数值范围自适应），
        // 但保持与 symbolSize 同量级更稳定
        x: Math.cos(angle) * NEIGHBOR_RADIUS * 1000,
        y: Math.sin(angle) * NEIGHBOR_RADIUS * 1000,
        // 已在库里的实心、未入库的空心：一眼看出「哪些是我已经有了的」
        symbolSize: node.in_library ? 22 : 16,
        itemStyle: {
          color: node.in_library ? "#3d434b" : "#fff",
          borderColor: "#3d434b",
          borderWidth: node.in_library ? 0 : 1.5,
        },
        label: {
          show: true,
          position: "right",
          distance: 4,
          // 标签截到 18 字：整句标题会把邻居的标签叠成一片
          formatter: (): string => truncate(node.label, 18),
          fontSize: 11,
        },
        category: "candidate",
      };
    }),
  ];

  const links = data.links.map((link) => ({
    source: link.source,
    target: link.target,
    value: link.label,
  }));

  return {
    backgroundColor: "transparent",
    tooltip: {
      trigger: "item",
      confine: true,
      formatter: (params: { dataType?: string; data?: Record<string, unknown> }) => {
        if (params.dataType === "edge") {
          const relation = String((params.data as { value?: string }).value ?? "");
          return `${data.seed.label} ${relation} 这篇`;
        }
        const node = params.data as {
          id?: string;
          name?: string;
          category?: string;
        };
        if (node.id === data.seed.id) {
          return `<b>${node.name ?? ""}</b><br/>（当前文献，居中）`;
        }
        const hit = neighbors.find((item) => item.id === node.id);
        return [
          `<b>${node.name ?? ""}</b>`,
          [hit?.year ?? "", hit?.venue ?? ""].filter(Boolean).join(" · ") || "题录不全",
          hit?.in_library ? "已在文献库" : "未入库",
        ].join("<br/>");
      },
    },
    series: [
      {
        type: "graph",
        // 可拖拽缩放（B3-24）：邻居多时需要铺开看。
        // 代价是位置会被拖乱，而位置本身是信息（同一篇每次都在同一方位），
        // 所以工具栏给了「重置布局」—— 重算坐标、不重新请求。
        roam: true,
        layout: "none",
        coordinateSystem: undefined,
        symbol: "circle",
        edgeSymbol: ["none", "arrow"],
        edgeSymbolSize: [0, 6],
        lineStyle: { color: "#c9cdd4", width: 1, curveness: 0, opacity: 0.9 },
        emphasis: {
          focus: "adjacency",
          // 必须是 "series"（graph 没有 cartesian 矩阵，设 coordinateSystem 会抛空矩阵）
          blurScope: "series",
          label: { show: true, fontSize: 12, fontWeight: 600 },
        },
        label: {
          show: true,
          // 颜色与字体由各节点自己的 label 覆盖（种子更重、邻居更轻），
          // 这里只兜底字体族，避免两处写死不一致
          fontFamily: CHART_FONT,
        },
        data: nodes,
        links,
      },
    ],
  } as EChartsCoreOption;
}

function truncate(text: string, max: number): string {
  const clean = text.replace(/\s+/g, " ").trim();
  return clean.length > max ? `${clean.slice(0, max)}…` : clean;
}

/** 没 DOI 的种子：后端把提示顶到 failed 第一条，这里直接取它。 */
const seedWithoutDoi = computed(() =>
  (graph.value?.failed ?? []).find((item) => item.kind === "seed_without_doi"),
);

/** 其它失败（源不支持 / 限流）：去掉「补 DOI」那条后剩下的。 */
const otherFailures = computed(() =>
  (graph.value?.failed ?? []).filter((item) => item.kind !== "seed_without_doi"),
);

function close(): void {
  emit("update:modelValue", false);
}

/* 点别处或按 Esc 关掉节点右键菜单。
   监听挂在 document 上（capture 阶段）：菜单在 dialog 内部，点菜单项时
   先执行菜单动作、再冒泡到这里关菜单；点外面任意位置就关。 */
function onGlobalPointerDown(event: Event): void {
  if (nodeMenu.value.id === "") return;
  const target = event.target;
  if (target instanceof Element && target.closest(".cite-graph__menu") !== null) return;
  closeNodeMenu();
}

function onGlobalKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && nodeMenu.value.id !== "") {
    event.stopPropagation();
    closeNodeMenu();
  }
}

onMounted(() => {
  document.addEventListener("pointerdown", onGlobalPointerDown, true);
  document.addEventListener("keydown", onGlobalKeydown, true);
});

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onGlobalPointerDown, true);
  document.removeEventListener("keydown", onGlobalKeydown, true);
});

// 每次打开（或换文献）重新拉：引文网络是外部实时数据，缓存一天就会过期
watch(
  () => [props.modelValue, props.documentId] as const,
  ([open]) => {
    if (open) {
      graph.value = null;
      option.value = null;
      void loadGraph();
    }
  },
  { immediate: true },
);
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="引用网络"
    width="min(94%, 860px)"
    :close-on-click-modal="false"
    @update:model-value="(v: boolean) => emit('update:modelValue', v)"
  >
    <div class="cite-graph">
      <header class="cite-graph__head">
        <div class="cite-graph__seed">
          <span class="cite-graph__seed-label">当前文献</span>
          <span class="cite-graph__seed-title">{{ graph?.seed.label ?? documentTitle ?? "" }}</span>
        </div>
        <el-radio-group v-model="direction" size="small" @change="loadGraph">
          <el-radio-button value="references">它引用了</el-radio-button>
          <el-radio-button value="citations">引用它的</el-radio-button>
        </el-radio-group>
      </header>

      <div v-if="loading" class="cite-graph__state">
        <el-skeleton :rows="6" animated />
        <p class="cite-graph__loading-hint">正在从 Crossref / Semantic Scholar 取引文关系，通常 2–5 秒</p>
      </div>

      <div v-else-if="errorText !== ''" class="cite-graph__state">
        <p class="cite-graph__error">{{ errorText }}</p>
      </div>

      <!-- 没有 DOI：这是唯一一类「用户自己能修」的失败，单独说清 -->
      <div v-else-if="seedWithoutDoi" class="cite-graph__state">
        <p class="cite-graph__empty-title">无法扩展到引文网络</p>
        <p class="cite-graph__empty-hint">{{ seedWithoutDoi.reason }}</p>
      </div>

      <div v-else-if="graph && graph.nodes.length === 0" class="cite-graph__state">
        <p class="cite-graph__empty-title">
          {{ direction === "references" ? "没有取到它引用的文献" : "没有取到引用它的文献" }}
        </p>
        <p class="cite-graph__empty-hint">
          可能这篇文献的出版方没有向 Crossref 回传参考文献，或者它还没有被引用。
          换个方向看看，或到文献库用「引文扩展」手动补充。
        </p>
        <ul v-if="otherFailures.length > 0" class="cite-graph__failures">
          <li v-for="(item, index) in otherFailures" :key="index">
            {{ item.source }}：{{ item.reason }}
          </li>
        </ul>
      </div>

      <template v-else-if="graph">
        <div ref="chartEl" class="cite-graph__canvas" />

        <!-- 邻居列表：图和列表是**同一批数据的两个入口**。
             为什么必须有列表（不只是「方便验收」）：
             canvas 里的节点对键盘与读屏用户完全不可达 —— 他们没法 Tab 到一个像素点，
             也不知道图上有哪些邻居。这是无障碍的硬缺口，不是锦上添花。
             列表同时解决「节点在图外/被拖走」时点不到的问题。 -->
        <ul class="cite-graph__list">
          <li
            v-for="node in graph.nodes"
            :key="node.id"
            class="cite-graph__item"
            :class="{ 'is-menu-open': nodeMenu.id === node.id }"
            @contextmenu.prevent="openNodeMenu(node, $event)"
          >
            <button
              type="button"
              class="cite-graph__item-main"
              :disabled="!node.in_library"
              :title="node.in_library ? '打开原文' : '未入库，可在文献库用「引文扩展」导入'"
              @click="onNodeClick(node.id)"
            >
              <span class="cite-graph__item-title">{{ node.label }}</span>
              <span class="cite-graph__item-meta">
                {{ [node.year, node.venue].filter(Boolean).join(" · ") || "题录不全" }}
                <span :class="node.in_library ? 'cite-graph__item-in' : 'cite-graph__item-out'">
                  {{ node.in_library ? "已在库" : "未入库" }}
                </span>
              </span>
            </button>
            <!-- 两个动作在行内也放一份（B3-25）：
                 右键不是唯一入口 —— 触屏、键盘、不知道能右键的人都拿不到。
                 这与 B3-3「行内『⋯』必须与右键动作对齐」是同一条原则。
                 不用下拉菜单：只有两个动作，摊开的成本比多一次点击低。 -->
            <span class="cite-graph__item-acts">
              <button
                type="button"
                class="cite-graph__item-act"
                title="在文献库里只看这批（种子 + 这一篇）"
                @click="emitQueryBatch(node)"
              >
                查这批
              </button>
              <button
                type="button"
                class="cite-graph__item-act"
                title="以这篇的主题去生成综述"
                @click="emit('review-topic', node.label)"
              >
                生成综述
              </button>
            </span>

            <!-- 右键菜单（B3-25）：与行内两个按钮同一批动作。
                 定位用 fixed + 视口坐标（与 RowContextMenu 同口径），
                 贴右/贴下时翻转，避免被裁。 -->
            <div
              v-if="nodeMenu.id === node.id"
              class="cite-graph__menu"
              :style="{ left: `${nodeMenu.x}px`, top: `${nodeMenu.y}px` }"
              role="menu"
            >
              <button type="button" role="menuitem" class="cite-graph__menu-item" @click="emitQueryBatch(node)">
                查这批文献
              </button>
              <button
                type="button"
                role="menuitem"
                class="cite-graph__menu-item"
                @click="emit('review-topic', node.label)"
              >
                以此为主题生成综述
              </button>
            </div>
          </li>
        </ul>

        <footer class="cite-graph__foot">
          <span class="cite-graph__stat">
            {{ graph.nodes.length }} 篇{{ direction === "references" ? "被引用" : "引用它的" }}
            <template v-if="graph.truncated">（已达上限，只画前 {{ graph.nodes.length }} 篇）</template>
          </span>
          <span class="cite-graph__legend">
            <span class="cite-graph__dot cite-graph__dot--in" /> 已在库
            <span class="cite-graph__dot cite-graph__dot--out" /> 未入库
          </span>
          <ul v-if="otherFailures.length > 0" class="cite-graph__failures cite-graph__failures--inline">
            <li v-for="(item, index) in otherFailures.slice(0, 2)" :key="index">
              {{ item.source }} {{ item.reason }}
            </li>
          </ul>
        </footer>
      </template>
    </div>

    <template #footer>
      <span class="cite-graph__tip">可拖动、滚轮缩放；点已在库的节点打开原文</span>
      <el-button v-if="graph && graph.nodes.length > 0" size="small" @click="resetLayout">
        重置布局
      </el-button>
      <el-button size="small" @click="close">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.cite-graph {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cite-graph__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.cite-graph__seed {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.cite-graph__seed-label {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.cite-graph__seed-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13.5px;
  color: var(--ink-900, #16181d);
}

/* 画布高度固定：力导向/固定布局都需要确定尺寸，靠内容撑会把图压成一条线 */
.cite-graph__canvas {
  height: 420px;
  min-height: 320px;
  border: 1px solid var(--rule);
}

.cite-graph__state {
  padding: 28px 12px;
  text-align: center;
}

.cite-graph__loading-hint {
  margin: 12px 0 0;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.cite-graph__empty-title {
  margin: 0 0 6px;
  font-size: 13.5px;
  color: var(--ink-900, #16181d);
}

.cite-graph__empty-hint {
  max-width: 460px;
  margin: 0 auto;
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--ink-400, #6b7178);
}

.cite-graph__error {
  margin: 0;
  font-size: 11.5px;
  color: var(--mark-red-ink, #a3382c);
}

.cite-graph__failures {
  margin: 10px 0 0;
  padding: 0;
  list-style: none;
  font-size: 11px;
  line-height: 1.8;
  color: var(--ink-400, #6b7178);
}

.cite-graph__failures--inline {
  display: flex;
  gap: 10px;
  margin: 0;
}

.cite-graph__failures li::before {
  content: "· ";
}

.cite-graph__foot {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.cite-graph__legend {
  display: flex;
  align-items: center;
  gap: 4px;
}

/* 图例的两个点是「图形的说明」，不是可交互元素 */
.cite-graph__dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border: 1px solid var(--ink-600, #3d434b);
}

.cite-graph__dot--in {
  background: var(--ink-600, #3d434b);
}

.cite-graph__dot--out {
  background: transparent;
}

/* 邻居列表：固定高度内部滚动，不把对话框撑出视口。
   20 条邻居逐个摊开会有 700px 高，加上图就是 1100px —— 必然溢出。 */
.cite-graph__list {
  max-height: 148px;
  margin: 0;
  padding: 0;
  overflow: auto;
  border-top: 1px solid var(--rule);
  list-style: none;
}

.cite-graph__item + .cite-graph__item {
  border-top: 1px solid var(--rule);
}

.cite-graph__item-main {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  padding: 5px 2px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.cite-graph__item-main:disabled {
  cursor: default;
}

.cite-graph__item-main:not(:disabled):hover .cite-graph__item-title {
  text-decoration: underline;
}

.cite-graph__item-title {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--ink-900, #16181d);
}

.cite-graph__item-main:disabled .cite-graph__item-title {
  color: var(--ink-400, #6b7178);
}

.cite-graph__item-meta {
  flex: 0 0 auto;
  display: flex;
  gap: 6px;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.cite-graph__item-in {
  color: var(--ink-900, #16181d);
}

.cite-graph__item-out {
  color: var(--ink-400, #6b7178);
}

/* 邻居列表：固定高度内部滚动，不把对话框撑出视口。
   20 条邻居逐个摊开会有 700px 高，加上图就是 1100px —— 必然溢出。 */
.cite-graph__list {
  max-height: 148px;
  margin: 0;
  padding: 0;
  overflow: auto;
  border-top: 1px solid var(--rule);
  list-style: none;
}

.cite-graph__item + .cite-graph__item {
  border-top: 1px solid var(--rule);
}

.cite-graph__item-main {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  padding: 5px 2px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.cite-graph__item-main:disabled {
  cursor: default;
}

.cite-graph__item-main:not(:disabled):hover .cite-graph__item-title {
  text-decoration: underline;
}

.cite-graph__item-title {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--ink-900, #16181d);
}

.cite-graph__item-main:disabled .cite-graph__item-title {
  color: var(--ink-400, #6b7178);
}

.cite-graph__item-meta {
  flex: 0 0 auto;
  display: flex;
  gap: 6px;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.cite-graph__item-in {
  color: var(--ink-900, #16181d);
}

.cite-graph__item-out {
  color: var(--ink-400, #6b7178);
}

/* 行内两个动作：hover / 聚焦时才显形，常驻会让 20 行的列表变成 40 个按钮。
   触屏没有 hover —— 但列表项本身可点（进原文），两个动作也有右键菜单，
   所以「hover 才显示」只影响鼠标用户的视觉噪音，不影响可达性。 */
.cite-graph__item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 6px;
}

.cite-graph__item-acts {
  flex: 0 0 auto;
  display: flex;
  gap: 8px;
  padding-right: 2px;
  opacity: 0;
  transition: opacity 0.12s;
}

.cite-graph__item:hover .cite-graph__item-acts,
.cite-graph__item:focus-within .cite-graph__item-acts,
.cite-graph__item.is-menu-open .cite-graph__item-acts {
  opacity: 1;
}

.cite-graph__item-act {
  padding: 0;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-600, #3d434b);
  cursor: pointer;
}

.cite-graph__item-act:hover {
  color: var(--ink-900, #16181d);
}

/* 节点右键菜单：fixed + 视口坐标，与 RowContextMenu 同口径 */
.cite-graph__menu {
  position: fixed;
  z-index: var(--z-command);
  min-width: 140px;
  padding: 3px 0;
  border: 1px solid var(--rule-strong);
  background: var(--paper-0, #fff);
  box-shadow: var(--shadow-pop);
}

.cite-graph__menu-item {
  display: block;
  width: 100%;
  padding: 5px 10px;
  border: 0;
  background: transparent;
  text-align: left;
  font-size: 11.5px;
  color: var(--ink-900, #16181d);
  cursor: pointer;
}

.cite-graph__menu-item:hover {
  background: var(--hover-wash);
}

/* footer 的操作提示：右对齐到按钮前面，字更淡 —— 它是说明不是动作 */
.cite-graph__tip {
  margin-right: auto;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}
</style>
