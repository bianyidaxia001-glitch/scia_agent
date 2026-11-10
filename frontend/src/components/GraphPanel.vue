<script setup lang="ts">
/**
 * 图谱关系图面板（D-1）。
 *
 * 三个设计决定：
 * 1. 只渲染后端返回的子图，**不在前端聚合**——规模由服务端封顶，前端不做二次裁剪，
 *    否则"看到的"和"接口给的"会不一致，排查时对不上。
 * 2. 点击节点以它为中心重载（一跳邻域），而不是在本地做展开动画：真实库关系稠密，
 *    本地展开会把节点数越滚越大。
 * 3. 空图谱不是错误：演示库可能还没建图，这时给"下一步该做什么"而不是空白画布。
 */
import { computed, onMounted, ref, watch } from "vue";

import { ApiRequestError } from "@/api/http";
import { apiGraphSubgraph } from "@/api/domain";
import { CHART_TEXT_STYLE, useECharts, type EChartsCoreOption } from "@/composables/useECharts";
import type { GraphSubgraph } from "@/types/api";

import EmptyState from "@/components/EmptyState.vue";

const loading = ref(false);
const errorText = ref("");
const data = ref<GraphSubgraph | null>(null);
/** 浏览历史：点节点下钻后可以逐级返回 */
const history = ref<string[]>([]);
/** 不在历史里、单纯想看全貌时用这个开关 */
const centerId = ref<string | null>(null);

const chartRef = ref<HTMLElement | null>(null);
const maxNodes = ref(80);

const TYPE_COLORS: Record<string, string> = {
  material: "#2563eb",
  process: "#16a34a",
  parameter: "#d97706",
  defect: "#dc2626",
  property: "#7c3aed",
  equipment: "#0891b2",
};
const FALLBACK_COLOR = "#86909c";

const typeLabels = computed<Record<string, string>>(() => {
  const labels: Record<string, string> = {};
  for (const node of data.value?.nodes ?? []) {
    labels[node.type] = node.type;
  }
  return labels;
});

const hasData = computed<boolean>(() => (data.value?.nodes.length ?? 0) > 0);

/** 给读屏用的文字摘要：canvas 本身对辅助技术是不可见的。 */
const chartSummary = computed<string>(() => {
  const payload = data.value;
  if (payload === null) {
    return "图谱加载中";
  }
  return `知识图谱关系图：${payload.total_nodes} 个节点、${payload.total_edges} 条关系`;
});

const option = computed<EChartsCoreOption>(() => {
  const nodes = data.value?.nodes ?? [];
  const edges = data.value?.edges ?? [];
  const types = Array.from(new Set(nodes.map((node) => node.type)));
  const maxDegree = Math.max(1, ...nodes.map((node) => node.degree));

  return {
    tooltip: {
      backgroundColor: "#ffffff",
      borderColor: "#e5e6eb",
      textStyle: { color: "#1d2129", fontSize: 12 },
      formatter: (params: { dataType?: string; data?: Record<string, unknown> }) => {
        if (params.dataType === "edge") {
          const edge = params.data as { predicate?: string; support_count?: number };
          return `${edge.predicate ?? ""}<br/>支持文献 ${edge.support_count ?? 0} 篇`;
        }
        const node = params.data as { name?: string; type?: string; degree?: number };
        return `${node.name ?? ""}<br/>类型 ${node.type ?? ""}<br/>相连 ${node.degree ?? 0} 条`;
      },
    },
    legend: types.length > 1
      ? [{ data: types.map((t) => typeLabels.value[t] ?? t), bottom: 0, textStyle: CHART_TEXT_STYLE }]
      : undefined,
    series: [
      {
        type: "graph",
        layout: "force",
        roam: true,
        draggable: true,
        // 力导向参数偏保守：节点多时斥力过大会抖动，收敛慢
        force: { repulsion: 220, edgeLength: [60, 140], gravity: 0.08 },
        label: { show: true, position: "right", fontSize: 11, color: "#4e5969" },
        lineStyle: { color: "#d9dce1", width: 1, curveness: 0.08 },
        emphasis: { focus: "adjacency", lineStyle: { width: 2 } },
        categories: types.map((type) => ({
          name: typeLabels.value[type] ?? type,
          itemStyle: { color: TYPE_COLORS[type] ?? FALLBACK_COLOR },
        })),
        data: nodes.map((node) => ({
          id: node.id,
          name: node.name,
          category: types.indexOf(node.type),
          // 用度数映射点大小，但压在一个可控区间内，避免巨头把其他点盖住
          symbolSize: 10 + Math.round((node.degree / maxDegree) * 22),
          degree: node.degree,
          type: node.type,
        })),
        links: edges.map((edge) => ({
          source: edge.source,
          target: edge.target,
          predicate: edge.predicate,
          support_count: edge.support_count,
        })),
      },
    ],
  };
});

const { ready, getChart } = useECharts(chartRef, option);

/** 点击节点下钻：ECharts 的 graph 点击不是 DOM 事件，必须在实例上绑。 */
function bindClick(): void {
  const chart = getChart();
  if (chart === null) {
    return;
  }
  chart.on("click", (params) => {
    // ECharts 的事件参数联合类型很宽（节点/边/空白区都能进这里），
    // 因此先窄化再判空，避免把 undefined 当成节点 id 传下去。
    const event = params as unknown as {
      dataType?: string;
      data?: { id?: unknown } | null;
    };
    if (event.dataType !== "node") {
      return;
    }
    const id = event.data?.id;
    if (typeof id === "string" && id !== "") {
      drillDown(id);
    }
  });
}

// ready 只会在首次渲染后由 false 变 true，因此不会重复绑定
watch(ready, (value) => {
  if (value) {
    bindClick();
  }
});

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  try {
    data.value = await apiGraphSubgraph({
      centerId: centerId.value ?? undefined,
      maxNodes: maxNodes.value,
    });
  } catch (error) {
    errorText.value = error instanceof ApiRequestError ? error.message : "加载图谱失败";
    data.value = null;
  } finally {
    loading.value = false;
  }
}

/** 点节点下钻：把当前中心压栈，便于逐级返回。 */
function drillDown(nodeId: string): void {
  if (centerId.value !== null) {
    history.value.push(centerId.value);
  }
  centerId.value = nodeId;
  void load();
}

function back(): void {
  const previous = history.value.pop();
  centerId.value = previous ?? null;
  void load();
}

function resetToHub(): void {
  history.value = [];
  centerId.value = null;
  void load();
}

onMounted(() => {
  void load();
});
</script>

<template>
  <div class="graph-panel">
    <div class="graph-panel__bar">
      <span class="graph-panel__title">关系图</span>
      <span class="graph-panel__hint">
        {{ data ? `${data.total_nodes} 个节点 / ${data.total_edges} 条关系` : "加载中…" }}
      </span>
      <span class="graph-panel__spacer" />
      <el-button size="small" :disabled="history.length === 0" @click="back">返回上一级</el-button>
      <el-button size="small" :disabled="centerId === null" @click="resetToHub">看主干</el-button>
      <el-button size="small" :loading="loading" @click="load">刷新</el-button>
      <span class="graph-panel__hint">点节点可下钻</span>
    </div>

    <el-alert
      v-if="errorText"
      type="error"
      :closable="false"
      show-icon
      :title="errorText"
      class="graph-panel__alert"
    />

    <el-alert
      v-else-if="data?.truncated"
      type="warning"
      :closable="false"
      show-icon
      title="仅展示图谱主干"
      :description="`节点数已达上限 ${data.limit}，点击任意节点可下钻查看它的邻域。`"
      class="graph-panel__alert"
    />

    <EmptyState
      v-if="!loading && !hasData && !errorText"
      tone="chart"
      description="图谱里还没有实体"
      hint="请先在「工艺参数与缺陷」中执行一次分析建图，或让管理员执行「分析全部文献」。"
    />

    <div
      v-show="hasData"
      ref="chartRef"
      class="graph-panel__chart"
      role="img"
      :aria-label="chartSummary"
    />
  </div>
</template>

<style scoped>
.graph-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.graph-panel__bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.graph-panel__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.graph-panel__hint {
  font-size: 12px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

.graph-panel__spacer {
  flex: 1 1 auto;
}

.graph-panel__alert {
  margin-bottom: 0;
}

.graph-panel__chart {
  width: 100%;
  height: 460px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 10px;
  background: #fbfcfd;
}

@media (max-width: 768px) {
  .graph-panel__chart {
    height: 340px;
  }
}
</style>
