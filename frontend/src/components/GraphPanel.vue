<script setup lang="ts">
/**
 * 知识图谱关系图（KG-01，对标 Obsidian 的图谱视图）。
 *
 * ## 与旧版的差别，以及为什么
 *
 * 旧版是「一张力导向图 + 一个图例 + 下钻按钮」。能看，但看不出结构：
 * 64 个节点里 21 个是数值叶子（`property_value` / `parameter_value`），
 * 它们只挂在父节点下面、彼此不相连，会让主干被拆成一地碎点。
 *
 * 新版按 Obsidian 的三栏组织：**左过滤器 / 中画布 / 右详情**。
 * Obsidian 的辨识度其实不在配色，而在这三件事：
 * 1. **悬浮即聚焦**：鼠标停在一个点上，无关节点淡出。
 *    用 ECharts 的 `emphasis.focus = "adjacency"` + `blurScope = "coordinateSystem"` 实现，
 *    不用自己维护高亮状态。
 * 2. **按类型开关**：可以只留「材料 / 工艺 / 缺陷」看主干，也可以把数值点打开看细节。
 * 3. **点开看邻居**：右侧列出这个实体连着谁、走什么关系，而不是只给个 tooltip。
 *
 * ## 三个刻意的决定
 *
 * - **默认隐藏数值叶子**。数据没丢，开关一开就回来。默认开着的图要让需求方一眼看出
 *   「材料—工艺—性能—缺陷」这条链，而不是一团噪点。
 * - **搜索只调透明度，不删节点**。删节点会连带删边，图会整块跳变，看起来像坏了。
 *   调透明度还能让人看到「匹配项在整体里的位置」。
 * - **单击选中、双击下钻**。旧版单击就重载邻域，想看清一个点必须先离开当前视图，
 *   反复点几次就迷路了。现在单击只高亮 + 出详情，双击才换视图。
 */

import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";

import { apiDomainOntology, apiGraphStats, apiGraphSubgraph, apiGraphYears } from "@/api/domain";
import { ApiRequestError } from "@/api/http";
import { pickDefaultOntology } from "@/utils/graphOntology";
import { labelTopIds, repulsionFor } from "@/utils/graphLayout";
import { CHART_TEXT_STYLE, useECharts, type EChartsCoreOption } from "@/composables/useECharts";
import {
  AXIS_LABEL,
  AXIS_TITLE_COLOR,
  CHART_BG,
  GRAPH_EDGE_COLOR,
  GRAPH_EDGE_FOCUS,
  GRAPH_TYPE_COLORS,
  GRAPH_TYPE_EXTRA_COLORS,
  TITLE_COLOR,
  TRACK_COLOR,
} from "@/utils/chart-theme";
import type {
  GraphEdge,
  GraphNode,
  GraphSubgraph,
  GraphYears,
} from "@/types/api";

import EmptyState from "@/components/EmptyState.vue";
/* ---------------- 类型字典 ---------------- */

interface TypeMeta {
  key: string;
  label: string;
  color: string;
}

/**
 * 实体类型字典：**从 `/domain/ontology` 取，不再手抄**（C4，2026-12-09）。
 *
 * ## 改造前是什么样
 *
 * 这里是 15 条硬编码（8 材料 + 7 金融）。B9 给通用本体加了 5 个类型
 * （`research_object` / `data` / `finding` / `metric` / `factor`）之后：
 *
 * - 这 5 个**没有标签也没有配色**，走 `metaOf` 的兜底 →
 *   图例与详情里显示英文 id，看着像「没翻译」；
 * - 更严重的是本体切换只有「金融 / 材料 / 全部」三个选项，
 *   **`generic` 根本选不到** —— B9 做了 15 项，最后一步卡在这个组件里。
 *
 * ## 现在的取法
 *
 * `ontologies[]` 是后端注册表的投影（id / name / entity_types[id,label]）。
 * 选项、标签、类型清单全部由它生成，**加学科只改后端一行**。
 *
 * 配色仍然在前端：颜色是视觉资产不是语义数据。已知类型用 `GRAPH_TYPE_COLORS`
 * 里那 15 个固定色（同一张图里「材料」和「制度」撞色会看不出类型），
 * 未知类型从 `EXTRA_COLORS` 按序补 —— 补完循环，至少不会全灰。
 */
const FALLBACK: TypeMeta = { key: "other", label: "其他", color: AXIS_LABEL.color };

/** 后端注册表的投影。取不到时留空 → 退化成「全部 + 无类型标签」，页面不白屏。 */
interface OntologyOption {
  id: string;
  name: string;
  isFallback: boolean;
  types: { id: string; label: string }[];
}

const ontologyOptions = ref<OntologyOption[]>([]);

/** 当前本体（`""` = 全部）。值域由注册表决定，不是三选一。 */
const ontology = ref<string>("");

/** 当前选中本体的类型清单；「全部」时按出现顺序合并去重。 */
const typeMeta = computed<TypeMeta[]>(() => {
  const picked = ontology.value
    ? ontologyOptions.value.filter((o) => o.id === ontology.value)
    : ontologyOptions.value;
  const seen = new Set<string>();
  const out: TypeMeta[] = [];
  let extra = 0;
  for (const opt of picked) {
    for (const t of opt.types) {
      if (seen.has(t.id)) continue;
      seen.add(t.id);
      const known = (GRAPH_TYPE_COLORS as Record<string, string>)[t.id];
      const color = known ?? GRAPH_TYPE_EXTRA_COLORS[extra++ % GRAPH_TYPE_EXTRA_COLORS.length];
      out.push({ key: t.id, label: t.label || t.id, color });
    }
  }
  return out;
});

function metaOf(type: string): TypeMeta {
  return typeMeta.value.find((item) => item.key === type) ?? { ...FALLBACK, key: type, label: type };
}

/** 数值叶子：默认不显示。它们只挂在父节点下，显示出来只会让主干变糊。 */
const VALUE_TYPES = new Set(["property_value", "parameter_value"]);

/* ---------------- 状态 ---------------- */

const router = useRouter();

const loading = ref(false);
const errorText = ref("");
const raw = ref<GraphSubgraph | null>(null);

/** 搜索串：只降低不匹配节点的透明度，不删节点。 */
const keyword = ref("");
/** 每个类型是否显示。null 表示「还没初始化」，加载完成后按默认策略填。 */
const typeVisible = ref<Record<string, boolean>>({});
/** 当前选中的节点 id（右侧详情用），与「下钻中心」是两件事。 */
const selectedId = ref<string | null>(null);
/** 下钻中心：换了它才重新请求子图。 */
const centerId = ref<string | null>(null);
/* 本体筛选：材料的边数是金融的 4 倍，不筛的话前 80 个节点全是材料。
   默认值由 `pickDefaultOntology()` 在拿到注册表后决定，不再写死 "finance"。 */

/* ---------------- 时间轴（B7-5，2026-12-08） ----------------
 *
 * ## 滑块筛的是「首次出现年份」
 *
 * 一条关系的年份取它**证据文献里最早的一年**（后端 `first_year_by_relation`）。
 * 所以滑到 2004–2010 看到的是「那几年首次被提出来的关系」，不是
 * 「那几年发表的所有论文」—— 后者会让同一批边在多个年份重复出现。
 *
 * ## 为什么年份筛选走后端而不是本地筛
 *
 * 子图是按度数取 top-N 的。2004 年的关系度数天然低，进不了 top-120，
 * 本地筛的话滑到早期**一片空白**。后端先按年份筛关系、再在剩下的关系上
 * 算度数，每个区间都有自己的主干。
 *
 * 代价是拖动时要请求。用 `@change`（松手才触发）而不是 `@input`（拖动中每次
 * 都触发）—— 后者会在一秒内发几十个请求。
 */
const years = ref<GraphYears | null>(null);
/** `null` = 不限年份（与加这个功能之前的行为一致）。 */
const yearRange = ref<[number, number] | null>(null);
const history = ref<string[]>([]);

const chartRef = ref<HTMLElement | null>(null);
/** 一次最多拉多少节点。演示库只有 64 个，留够余量。 */
const maxNodes = 120;

/* ---------------- 派生数据 ---------------- */

/** 把没有数据的类型也补上，让开关列表稳定，不随数据抖动。 */
const typeCounts = computed<Record<string, number>>(() => {
  const counts: Record<string, number> = {};
  for (const meta of typeMeta.value) counts[meta.key] = 0;
  for (const node of raw.value?.nodes ?? []) {
    counts[node.type] = (counts[node.type] ?? 0) + 1;
  }
  return counts;
});

const activeTypes = computed<TypeMeta[]>(() => {
  const present = new Set((raw.value?.nodes ?? []).map((node) => node.type));
  return typeMeta.value.filter((meta) => present.has(meta.key));
});

/** 通过类型开关的节点，边也要跟着筛：只留两端都还在的边。 */
const visibleGraph = computed<{ nodes: GraphNode[]; edges: GraphEdge[] }>(() => {
  const nodes = (raw.value?.nodes ?? []).filter(
    (node) => typeVisible.value[node.type] !== false,
  );
  const ids = new Set(nodes.map((node) => node.id));
  const edges = (raw.value?.edges ?? []).filter(
    (edge) => ids.has(edge.source) && ids.has(edge.target),
  );
  return { nodes, edges };
});

const hasData = computed<boolean>(() => (raw.value?.nodes.length ?? 0) > 0);
const isEmptyAfterFilter = computed<boolean>(
  () => hasData.value && visibleGraph.value.nodes.length === 0,
);

/** 选中节点的完整信息 + 邻居清单，右侧详情用。 */
interface NeighborRow {
  node: GraphNode;
  predicate: string;
  direction: "out" | "in";
}

const selectedNode = computed<GraphNode | null>(() => {
  const id = selectedId.value;
  if (id === null) return null;
  return (raw.value?.nodes ?? []).find((node) => node.id === id) ?? null;
});

const neighbors = computed<NeighborRow[]>(() => {
  const id = selectedId.value;
  if (id === null) return [];
  const byId = new Map((raw.value?.nodes ?? []).map((node) => [node.id, node]));
  const rows: NeighborRow[] = [];
  for (const edge of raw.value?.edges ?? []) {
    if (edge.source === id) {
      const target = byId.get(edge.target);
      if (target) rows.push({ node: target, predicate: edge.predicate, direction: "out" });
    } else if (edge.target === id) {
      const source = byId.get(edge.source);
      if (source) rows.push({ node: source, predicate: edge.predicate, direction: "in" });
    }
  }
  return rows.sort((a, b) => a.predicate.localeCompare(b.predicate));
});

/** 谓词的中文说法。英文谓词直接显示会像报错信息。 */
const PREDICATE_LABELS: Record<string, string> = {
  influences: "影响",
  has_parameter: "有参数",
  has_property: "有性能",
  uses_process: "使用工艺",
  reported_value: "报道值",
  exhibits_defect: "出现缺陷",
  has_value: "取值",
  mitigates: "缓解",
  causes: "导致",
};

function predicateLabel(predicate: string): string {
  return PREDICATE_LABELS[predicate] ?? predicate;
}

/* ---------------- 图表配置 ---------------- */

const option = computed<EChartsCoreOption>(() => {
  const { nodes, edges } = visibleGraph.value;
  const kw = keyword.value.trim().toLowerCase();
  const maxDegree = Math.max(1, ...nodes.map((node) => node.degree));
  /** 节点 id → 数组下标。links 的 source/target 要用下标，不能用 id（见下方注释）。 */
  const indexById = new Map(nodes.map((node, index) => [node.id, index]));

  /* 默认出标签的节点：**度排名前 15**（N1-3，2026-12-16）。
   *
   * 原先是绝对阈值 `degree >= 10`。在 64 节点时代它只命中 14 个主干 —— 是因为
   * 那时 degree 是 42 这种大数。现在的库：120 个节点里 degree>=10 只命中 **2 个**
   * （度分布：20,14,8,6,6,5,4…1），标签只剩 2 个，等于没标签。
   * 阈值法是「让数据去撞一个固定数」，换语料就失灵；改成排名法——
   * 不管度数分布多陡，永远给最显眼的 15 个出字。规则在 `graphLayout.labelTopIds`。 */
  const labelTop = labelTopIds(nodes);

  // 有搜索词时：命中的保持原样，其余压到很淡；没搜索词不做任何压暗
  const dimByName = (name: string): number => {
    if (kw === "") return 1;
    return name.toLowerCase().includes(kw) ? 1 : 0.12;
  };

  return {
    backgroundColor: "transparent",
    tooltip: {
      trigger: "item",
      backgroundColor: CHART_BG,
      borderColor: TRACK_COLOR,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: TITLE_COLOR, fontSize: 12 },
      extraCssText: "box-shadow: 0 8px 24px rgba(0,0,0,0.08); border-radius: var(--r-0, 0);",
      formatter: (params: { dataType?: string; data?: Record<string, unknown> }) => {
        if (params.dataType === "edge") {
          const edge = params.data as { predicate?: string; support_count?: number };
          return `${predicateLabel(String(edge.predicate ?? ""))}<br/>支持文献 ${
            edge.support_count ?? 0
          } 篇`;
        }
        const node = params.data as {
          name?: string;
          type?: string;
          degree?: number;
          mentions?: number;
        };
        const meta = metaOf(String(node.type ?? ""));
        return [
          `<b>${node.name ?? ""}</b>`,
          `<span style="color:${AXIS_LABEL.color}">${meta.label}</span>`,
          `相连 ${node.degree ?? 0} 条 · 被提及 ${node.mentions ?? 0} 次`,
        ].join("<br/>");
      },
    },
    /* 刻意不用 categories / legend。
       ECharts 的 graph 一旦配了 categories，内部会按 category 索引去取
       `categories[i].itemStyle`，实测这条路径在节点数多时会抛
       `Cannot read properties of null (reading '0')`，把 setOption 打断，
       连带 ready 与事件绑定都不执行（表现就是「图能看、点了没反应」）。
       分类信息由左栏的类型开关 + 节点级 itemStyle 承担，功能不减、少一处出错点。 */
    series: [
      {
        type: "graph",
        layout: "force",
        roam: true,
        /* ---- 缩放 / 平移（2026-12-15 修「滚轮有时好使有时不好使」）----
         *
         * ## `roamTrigger: "global"` —— 不写这行，滚轮只在「内容外接矩形」里生效
         *
         * ECharts 6 的默认值是 `selfRect`：`RoamController._checkPointer` 会调
         * `seriesModel.coordinateSystem.containPoint([x, y])`（即 `View.containPoint`，
         * 判 `dataRect × mtOverall` 这块矩形），不在矩形里就直接 return ——
         * 不报错、不触发、也不改光标。而这块矩形是**跟着缩放走的**：
         * 放大几格之后内容矩形缩到画布一角，再缩一块，画布上就只剩那一角能滚；
         * 放大过头（内容全出画布）之后 **整块画布都滚不动了**。
         *
         * 实测（718×544 画布打 6×5 网格逐点发滚轮）：18 个点有效 / 12 个失效，
         * 有效区恰好是内容 bbox 那条横带（y 151–393）。所以用户体感就是
         * 「有时好使有时不好使」，而且**不知道是位置的问题**（光标也没提示）。
         *
         * 写成 `global` 后生效区 = 整个 canvas（`isInClip` 为 null，没有裁切矩形）。
         * 平移同理：原来从空白处拖不动（`_mousedownHandler` 走同一个 `_checkPointer`）。
         *
         * ## `scaleLimit` —— 原来没有上下限，可以缩到看不见、放到全丢
         *
         * 默认 `zoomMin = 0` / `zoomMax = Infinity`（`View.js` 的 `clampByZoomLimit`）。
         * 0.3–3 的依据：3 倍足够看清最小号的 10.5px 标签；
         * 0.3 时 120 个节点的图缩到约 1/3 屏，能一眼看全貌，再小就没意义了
         * （节点本身有 `nodeScaleRatio: 0.6` 的补偿，不会缩成针尖）。
         */
        roamTrigger: "global",
        scaleLimit: { min: 0.3, max: 3 },
        draggable: true,
        /* 力导向参数（2026-12-16 按节点数自适应，N1-6）。
         *
         * ## 为什么改：旧值（repulsion 1500 / gravity 0.035）铺出来是画布的 4 倍
         *
         * ECharts 的 view 坐标系把力导向的**初始**随机布局当作 dataRect，之后
         * 节点再往外跑不缩放 —— 也就是最终坐标就是像素。旧参数在 120 个节点上
         * 稳定下来是 **4612×4466 px**（画布 716×516），画布上只剩边角几个点。
         * 64 节点时代没暴露：那时 46×46 的簇刚好 ≈ 画布。
         *
         * ## 怎么定：平衡半径 R ∝ (repulsion·n / gravity)^(1/3)
         *
         * 要让 R 不随 n 变，`repulsion` 就得 ∝ 1/n。取 `18000 / n`：
         * 120 个节点 → 150（实测 505×507 ✓）；20 个节点 → 900（412×443）；
         * 夹在 80~1500 之间防止极端图太大/太小。`gravity` 0.035 → 0.5。
         * 模拟（与 ECharts forceHelper 同公式）：
         *   n=120 → 505×507   n=80 → 495×501   n=40 → 467×488   n=20 → 412×443
         * 都不超过 716×516 的画布，且不小于 400（不会缩成中心一小坨）。
         */
        force: {
          repulsion: repulsionFor(nodes.length),
          edgeLength: [45, 130],
          gravity: 0.5,
          friction: 0.12,
          layoutAnimation: true,
        },
        // 悬浮时只亮自己与一跳邻居，其余淡出——这是 Obsidian 的招牌手感
        emphasis: {
          focus: "adjacency",
          // 必须是 "series"，不能是 "coordinateSystem"：
          // graph 用的是 View 坐标系，没有 cartesian 那套矩阵；
          // 设成 coordinateSystem 时 ECharts 内部会去取一个不存在的变换矩阵，
          // 抛 `Cannot read properties of null (reading '0')`（复制的正是矩阵的 [0]），
          // setOption 被打断 → 事件绑不上 → 点了没反应。
          blurScope: "series",
          scale: 1.15,
          label: { show: true, fontSize: 12, fontWeight: 600, color: TITLE_COLOR },
          lineStyle: { width: 2, color: GRAPH_EDGE_FOCUS, opacity: 0.95 },
          itemStyle: { borderWidth: 2, borderColor: CHART_BG },
        },
        blur: {
          itemStyle: { opacity: 0.18 },
          label: { opacity: 0.1 },
          lineStyle: { opacity: 0.08 },
        },
        lineStyle: {
          color: GRAPH_EDGE_COLOR,
          width: 1,
          curveness: 0.14,
          opacity: 0.7,
        },
        // 节点多时标签必打架：只给度数高的出标签，其余悬浮或搜索命中时再出
        label: {
          show: false,
          position: "right",
          distance: 4,
          fontSize: 10.5,
          color: AXIS_TITLE_COLOR,
          fontFamily: CHART_TEXT_STYLE.fontFamily,
        },
        data: nodes.map((node) => {
          const meta = metaOf(node.type);
          const ratio = node.degree / maxDegree;
          const dim = dimByName(node.name);
          const matched = kw !== "" && node.name.toLowerCase().includes(kw);
          return {
            id: node.id,
            name: node.name,
            // 直径 14~34：巨头不至于把邻居全盖住，小点也还看得见
            symbolSize: 14 + Math.round(ratio * 20),
            degree: node.degree,
            mentions: node.mentions,
            type: node.type,
            // 度排名前 15 的才默认出标签（绝对阈值「degree>=10」在现库只命中 2 个，
            // 见上方 `labelTop` 的注释）。搜索命中项另外始终出标签。
            label: {
              show: labelTop.has(node.id) || matched,
              fontWeight: matched ? 600 : 400,
              color: matched ? TITLE_COLOR : AXIS_TITLE_COLOR,
              opacity: dim,
            },
            itemStyle: {
              color: meta.color,
              opacity: dim,
              borderColor: CHART_BG,
              borderWidth: 1.2,
            },
          };
        }),
        links: edges.map((edge) => ({
          // source/target 用节点下标，不能用后端 UUID：
          // 传 UUID 时 ECharts 解析不到节点，adjacency 计算读 null 直接抛异常。
          source: indexById.get(edge.source) ?? 0,
          target: indexById.get(edge.target) ?? 0,
          predicate: edge.predicate,
          support_count: edge.support_count,
          lineStyle: {
            // 关系越有文献支撑，线越实（Obsidian 里也是「强的边更显眼」）
            width: edge.support_count >= 3 ? 1.8 : 1,
            opacity: 0.55 + Math.min(0.35, edge.support_count * 0.06),
          },
        })),
      },
    ],
  };
});

/**
 * 图表的文字替代。
 *
 * ## 为什么必须走 `useECharts` 的第四个参数
 *
 * 组件模板上原来写了一个 `:aria-label="\`知识图谱：N 个实体、M 条关系\`"`。
 * 但 `useECharts` 在初始化后会执行 `describe()`：**没传第四个参数时**
 * 它用兜底文案 `"图表（数据见同页文字说明）"` 直接 `setAttribute`，
 * 把模板上那句覆盖掉（实测读到的就是这个兜底串）。
 *
 * 于是读屏用户听到的是「图表（数据见同页文字说明）」而不是
 * 「72 个实体、146 条关系」—— 一句话把唯一可数的信息丢了。
 * 传进去之后 `describe()` 优先用显式值，两处不再打架。
 */
const chartAriaLabel = computed<string>(
  () =>
    `知识图谱：${visibleGraph.value.nodes.length} 个实体、${visibleGraph.value.edges.length} 条关系`,
);

const { getChart } = useECharts(chartRef, option, (chart) => {
  /** 从事件参数里取出节点 id；取不到返回 null。 */
  const nodeIdOf = (params: unknown): string | null => {
    const event = params as { data?: { id?: unknown } | null } | null;
    const id = event?.data?.id;
    if (typeof id !== "string" || id === "") return null;
    return (raw.value?.nodes ?? []).some((node) => node.id === id) ? id : null;
  };

  chart.on("click", (params) => {
    // 取到节点就选中；点是边/空白就取消选中
    selectedId.value = nodeIdOf(params);
  });

  chart.on("dblclick", (params) => {
    const id = nodeIdOf(params);
    if (id !== null) drillDown(id);
  });
}, chartAriaLabel, { merge: true });

/**
 * 默认选哪个本体 —— 规则在 `@/utils/graphOntology`（N1-1，2026-12-16）。
 *
 * 上一版是「优先 `corporate_finance`，其次第一个非兜底」——
 * 而重抽后的库 1011 实体全是 `generic` 的 6 类，`corporate_finance` 只认 `method`
 * 一种（149 个）→ 子图 80 节点 / 12 边 / 60 孤立点，画布只剩 1–2 个点。
 * 现在改成**按数据挑**（`/domain/graph/stats` 的 `entities_by_type` 求和，谁多选谁），
 * 并列时才看偏好。规则与边界（stats 拿不到 / 全 0 / 并列）都在那个文件 + 它的单测里。
 */

/**
 * 拉注册表（C4）。
 *
 * 失败时**不阻断页面**：`ontologyOptions` 留空 → 类型清单为空 →
 * `metaOf` 全部走兜底（英文 id + 灰），图还能看。
 * 拿不到注册表就整页白屏，比标签退化成英文更糟。
 *
 * 顺带取一次 `entities_by_type`（同一个 try 里，失败当 null）——
 * 默认本体按它挑；`apiGraphStats` 拿不到时 `pickDefaultOntology` 退回旧规则。
 */
async function loadOntologyOptions(): Promise<void> {
  try {
    const res = await apiDomainOntology();
    const list = res.ontologies ?? [];
    ontologyOptions.value = list.map((o) => ({
      id: o.id,
      name: o.name,
      isFallback: o.is_fallback,
      types: o.entity_types.map((t) => ({ id: t.id, label: t.label })),
    }));
    if (!ontology.value) {
      let entitiesByType: Record<string, number> | null = null;
      try {
        entitiesByType = (await apiGraphStats()).entities_by_type ?? null;
      } catch {
        // 统计拿不到就按旧规则挑（偏好 corporate_finance），不阻断
      }
      ontology.value = pickDefaultOntology(ontologyOptions.value, entitiesByType);
    }
  } catch {
    // 静默：图谱本身还能用，只是类型标签退化成 id
  }
}

/** 切本体要彻底重来：类型集合、默认可见性、下钻中心全部失效。 */
async function switchOntology(value: string | number | boolean | undefined): Promise<void> {
  // el-radio-group 的回调签名是宽联合类型，这里只接受字符串（`""` = 全部）
  const next = typeof value === "string" ? value : "";
  if (ontology.value === next) return;
  ontology.value = next;
  typeVisible.value = {};
  centerId.value = null;
  selectedId.value = null;
  // 年份范围要按新本体重算：金融那边只有 2026 一个档，材料的 2004–2026
  // 套过去会得到一个全空的区间
  years.value = null;
  yearRange.value = null;
  await load();
}

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  try {
    // 年份索引只在换本体后重取（`switchOntology` 会把它清成 null）。
    // 每次拖动滑块都重取一遍是白请求 —— 分布不会因为看哪个区间而变。
    if (years.value === null) {
      years.value = await apiGraphYears({ ontology: ontology.value || undefined });
    }

    const payload = await apiGraphSubgraph({
      centerId: centerId.value ?? undefined,
      maxNodes,
      ontology: ontology.value || undefined,
      yearFrom: yearRange.value?.[0],
      yearTo: yearRange.value?.[1],
    });
    raw.value = payload;

    // 首次加载才设默认可见性：用户手动关掉的类型，刷新后不该被强行打开
    if (Object.keys(typeVisible.value).length === 0) {
      const next: Record<string, boolean> = {};
      for (const meta of typeMeta.value) next[meta.key] = !VALUE_TYPES.has(meta.key);
      typeVisible.value = next;
    }
    // 选中的点如果不在新数据里，详情面板会显示空数据，干脆收起
    if (selectedId.value !== null && !payload.nodes.some((n) => n.id === selectedId.value)) {
      selectedId.value = null;
    }
  } catch (error) {
    errorText.value = error instanceof ApiRequestError ? error.message : "加载图谱失败";
    raw.value = null;
  } finally {
    loading.value = false;
  }
}

/* ---------------- 时间轴的交互（B7-5） ---------------- */

/**
 * 滑块的当前值。
 *
 * `yearRange` 为 `null` 表示不限年份，但 `el-slider` 的 range 模式不接受 null ——
 * 用满量程作为它的显示值。**不把 null 直接写成满量程**：那样「不限」与
 * 「正好选了全部年份」两种状态就分不清了，而前者不该带年份参数
 * （不带参数 = 不筛，性能更好，且未来新增的年份自动包含）。
 */
const sliderValue = computed<[number, number]>(() => {
  const bounds = yearBounds.value;
  if (bounds === null) return [0, 0];
  return yearRange.value ?? [bounds.from, bounds.to];
});

/**
 * 滑块的上下界。`null` 表示这条图谱没有可用年份（整块不显示）。
 *
 * 单独一个 computed 而不是在模板里写 `years.year_from`：模板里的 `v-if`
 * 不做类型收窄，`number | null` 会直接报错给 `el-slider` 的 `min`。
 */
const yearBounds = computed<{ from: number; to: number } | null>(() => {
  const index = years.value;
  if (index === null || index.year_from === null || index.year_to === null) return null;
  return { from: index.year_from, to: index.year_to };
});

/**
 * 首尾年份的文案。
 *
 * ## 为什么不做成 `el-slider` 的 `:marks`
 *
 * `marks` 是**绝对定位居中于端点**的，于是首尾两个数字各向外探出半个字宽。
 * 左栏只有 175px，探出的部分被裁掉 —— 实测「2005」显示成「305」。
 *
 * 而给左栏加 padding 治不了：滑块本身也得跟着缩，越缩越挤。
 * 直接写在标题行右侧，既不会被裁，也不占额外高度。
 */
const yearSpanLabel = computed<string>(() => {
  const bounds = yearBounds.value;
  return bounds === null ? "" : `${bounds.from}–${bounds.to}`;
});

/**
 * 拖动过程中同步内部值（`@update:model-value`）。
 *
 * ## 为什么必须有这个，只绑 `:model-value` 不够
 *
 * `el-slider` 的 `model-value` 是**受控**的：拖动时它先改内部位置、再 emit
 * `update:modelValue`。父组件不接着更新，组件下一帧就把滑块**弹回原位**。
 *
 * 实测症状很难查：`@change` 照常触发、`load()` 照常发请求，但请求 URL 里
 * **没有 `year_from`** —— 因为 `@change` 拿到的已经是弹回后的满量程值。
 * 界面上看就是「滑块拖不动」，而控制台一个字都不报。
 */
function onYearInput(value: number | number[]): void {
  if (!Array.isArray(value) || value.length !== 2) return;
  yearRange.value = [value[0], value[1]];
}

/** 松手才请求（`@change`）。拖动中每次变化都请求会一秒发几十个。 */
function onYearChange(value: number | number[]): void {
  if (!Array.isArray(value) || value.length !== 2) return;
  const [from, to] = value;
  const bounds = yearBounds.value;
  // 拖回满量程 = 用户想「看全部」，回到不限年份的状态。
  // 不限时不带参数（不是带一个覆盖全范围的区间）：将来新增年份自动包含，
  // 而且请求更短。
  if (bounds && from <= bounds.from && to >= bounds.to) {
    yearRange.value = null;
  } else {
    yearRange.value = [from, to];
  }
  void load();
}

/** 「全部年份」：清掉范围，回到不筛。 */
function clearYears(): void {
  if (yearRange.value === null) return;
  yearRange.value = null;
  void load();
}

function drillDown(nodeId: string): void {
  if (centerId.value !== null) history.value.push(centerId.value);
  centerId.value = nodeId;
  selectedId.value = nodeId;
  void load();
}

function back(): void {
  const previous = history.value.pop();
  centerId.value = previous ?? null;
  void load();
}

/**
 * 把当前选中的实体当作主题，去综述页生成综述（B4-25「图谱 → 综述」）。
 *
 * ## 为什么直接在组件里跳，而不是 emit 给宿主
 *
 * `GraphPanel` 有两个宿主：独立的 `/graph` 页与 `/domain` 的页签。
 * emit 的话要两个宿主各接一次 —— 只要有一个忘了接，那个入口点下去
 * **一点反应都没有**（本项目「做了但接不上」的典型形态）。
 * 直接 `router.push` 两边同时生效，也不会因为宿主不同而行为不同。
 *
 * ## 为什么直接用实体名当主题
 *
 * 图谱实体本身就是可检索的名词（「激光功率」「致密度」「孔隙率」），
 * 拿它去检索命中率足够。点过去之后主题落在综述页的输入框里，
 * **用户可以再改** —— 所以这里不需要先拼一句完整的研究问句，
 * 拼了反而要他删。
 */
function useAsReviewTopic(): void {
  const name = (selectedNode.value?.name ?? "").trim();
  if (name === "") return;
  void router.push({ path: "/reviews", query: { topic: name } });
}

function resetToHub(): void {
  history.value = [];
  centerId.value = null;
  selectedId.value = null;
  void load();
}

function toggleType(key: string): void {
  typeVisible.value = { ...typeVisible.value, [key]: typeVisible.value[key] === false };
}

function showAllTypes(): void {
  const next: Record<string, boolean> = {};
  for (const meta of typeMeta.value) next[meta.key] = true;
  typeVisible.value = next;
}

function showCoreOnly(): void {
  const next: Record<string, boolean> = {};
  for (const meta of typeMeta.value) next[meta.key] = !VALUE_TYPES.has(meta.key);
  typeVisible.value = next;
}

/**
 * 重置视图（N1-5，2026-12-16）：把缩放与平移复位，**不重排节点**。
 *
 * ## 为什么不用「重新 setOption」
 *
 * 原来这里写的是 `getChart().setOption(option.value, true)` —— 一行字很省事，但
 * notMerge 会把 force 布局整张重算：实测点一下「重置视图」节点位置全换
 * （n 189→355、bbox 全变）。用户只是想「把视角调回去」，不是「换一张图」。
 *
 * ## 现在：两条 graphRoam action
 *
 * ① 缩放：ECharts 的 `payload.zoom` 是**倍数**（和当前 zoom 相乘），
 *    所以复位要传 `1 / zoom`、以画布中心为原点 → zoom 回到 1。
 * ② 平移：`payload.dx/dy` 是像素；center 与画面中心差 `(center - viewCenter)`（数据坐标），
 *    换算 `× zoom` 就是要补的像素。实测：放大 2 格 + 左下拖 120px 后，
 *    dx=-99 / dy=-50 两步后 center 回 (358,258) = 画布中心。
 *
 * 两条都是纯 transform 变更（走 `__updateOnOwnRoam`），**不动节点坐标**
 * —— 这就是和 setOption 的差别。
 */
function resetView(): void {
  const chart = getChart();
  if (chart === null) return;
  type RoamSeries = { zoom?: number; center?: number[] | null };
  const seriesOf = (): RoamSeries | undefined =>
    (chart.getOption() as { series?: RoamSeries[] } | undefined)?.series?.[0];

  const w = chart.getWidth();
  const h = chart.getHeight();
  const zoom = Number(seriesOf()?.zoom ?? 1);
  if (!Number.isFinite(zoom) || zoom <= 0) return;

  chart.dispatchAction({
    type: "graphRoam",
    seriesIndex: 0,
    zoom: 1 / zoom,
    originX: w / 2,
    originY: h / 2,
  });

  const after = seriesOf();
  const center = after?.center;
  const z = Number(after?.zoom ?? 1);
  if (Array.isArray(center) && center.length === 2) {
    const dx = (Number(center[0]) - w / 2) * z;
    const dy = (Number(center[1]) - h / 2) * z;
    if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) {
      chart.dispatchAction({ type: "graphRoam", seriesIndex: 0, dx, dy });
    }
  }
}

onMounted(async () => {
  // 先注册表后画图：图例/类型开关的文字来自它，反过来会先渲一版英文 id 再跳变
  await loadOntologyOptions();
  await load();
});
</script>

<template>
  <div class="kg">
    <!-- 左：过滤器 -->
    <aside class="kg__rail">
      <el-input
        v-model="keyword"
        size="small"
        clearable
        placeholder="搜索实体名…"
        class="kg__search"
      />

      <el-radio-group
        :model-value="ontology"
        size="small"
        class="kg__ontology"
        @update:model-value="switchOntology"
      >
        <!-- 选项来自 `/domain/ontology`（C4）。原先写死「金融 / 材料 / 全部」三个，
             于是 `generic`（通用本体）在界面上根本选不到 —— B9 抽出来的 6 类实体
             只能出现在「全部」里，还带着英文 id。 -->
        <el-radio-button v-for="opt in ontologyOptions" :key="opt.id" :value="opt.id">
          {{ opt.name }}
        </el-radio-button>
        <el-radio-button value="">全部</el-radio-button>
      </el-radio-group>

      <!-- 时间轴（B7-5）：按「首次出现年份」筛关系。
           放在本体切换之后、类型开关之前 —— 它是**同级的范围筛选**，
           而类型开关是「显示哪些类别」，属于下一层。

           `year_from === null` 时整块不渲染（图谱里一条带年份的边都没有），
           而不是显示一个拖不动的滑块。 -->
      <div v-if="yearBounds && years" class="kg__years">
        <div class="kg__rail-head">
          <span>首次出现年份</span>
          <!-- 范围写在这里而不是滑块两端：`marks` 的绝对定位会让首尾数字
               探出左栏被裁掉（「2005」→「305」）。 -->
          <span class="kg__year-span">{{ yearSpanLabel }}</span>
          <button
            type="button"
            class="kg__link"
            :disabled="yearRange === null"
            @click="clearYears"
          >
            全部
          </button>
        </div>

        <el-slider
          :model-value="sliderValue"
          range
          size="small"
          :min="yearBounds.from"
          :max="yearBounds.to"
          :show-tooltip="true"
          :format-tooltip="(v: number) => `${v} 年`"
          class="kg__year-slider"
          @update:model-value="onYearInput"
          @change="onYearChange"
        />

        <p class="kg__year-hint">
          {{
            yearRange === null
              ? `${years.relations_with_year} 条关系有年份证据`
              : `${yearRange[0]}–${yearRange[1]} 年首次提出`
          }}
          <span v-if="years.relations_without_year > 0" class="kg__year-gap">
            · {{ years.relations_without_year }} 条无年份证据
          </span>
        </p>
      </div>

      <div class="kg__rail-head">
        <span>按类型显示</span>
        <button type="button" class="kg__link" @click="showCoreOnly">只看主干</button>
      </div>

      <ul class="kg__types">
        <li
          v-for="meta in activeTypes"
          :key="meta.key"
          class="kg__type"
          :class="{ 'kg__type--off': typeVisible[meta.key] === false }"
        >
          <button type="button" class="kg__type-btn" @click="toggleType(meta.key)">
            <span class="kg__dot" :style="{ background: meta.color }" />
            <span class="kg__type-label">{{ meta.label }}</span>
            <span class="kg__type-count">{{ typeCounts[meta.key] }}</span>
          </button>
        </li>
      </ul>

      <button type="button" class="kg__link kg__link--block" @click="showAllTypes">
        全部显示
      </button>

      <div class="kg__rail-foot">
        <span v-if="raw">{{ raw.total_nodes }} 实体 / {{ raw.total_edges }} 关系</span>
        <span v-else>加载中…</span>
      </div>
    </aside>

    <!-- 中：画布 -->
    <section class="kg__stage">
      <div class="kg__bar">
        <span class="kg__view-title">
          {{ centerId === null ? "全局视图" : "邻域视图" }}
        </span>
        <span class="kg__muted">单击选中 · 双击下钻 · 滚轮缩放</span>
        <span class="kg__spacer" />
        <el-button size="small" :disabled="history.length === 0" @click="back">
          返回上一级
        </el-button>
        <el-button size="small" :disabled="centerId === null" @click="resetToHub">
          回到全局
        </el-button>
        <el-button size="small" @click="resetView">重置视图</el-button>
      </div>

      <el-alert
        v-if="errorText"
        type="error"
        :closable="false"
        show-icon
        :title="errorText"
        class="kg__alert"
      />

      <EmptyState
        v-if="!loading && !hasData && !errorText"
        tone="chart"
        description="图谱里还没有实体"
        hint="请先在「工艺参数与缺陷」里对一篇文献执行分析建图。"
      />

      <EmptyState
        v-else-if="isEmptyAfterFilter"
        tone="chart"
        description="当前筛选下没有实体"
        hint="左侧的类型都被关掉了，点「全部显示」把节点找回来。"
      />

      <div
        v-show="hasData && !isEmptyAfterFilter"
        ref="chartRef"
        class="kg__canvas"
      />

      <p v-if="raw?.truncated" class="kg__muted kg__truncated">
        节点数已达上限 {{ raw.limit }}，只显示主干。双击任一点可下钻看它的邻域。
      </p>
    </section>

    <!-- 右：详情 -->
    <aside class="kg__detail">
      <template v-if="selectedNode">
        <div class="kg__detail-head">
          <span
            class="kg__dot kg__dot--lg"
            :style="{ background: metaOf(selectedNode.type).color }"
          />
          <div class="kg__detail-title">
            <h3>{{ selectedNode.name }}</h3>
            <span class="kg__muted">{{ metaOf(selectedNode.type).label }}</span>
          </div>
        </div>

        <dl class="kg__stats">
          <div>
            <dt>相连</dt>
            <dd>{{ selectedNode.degree }}</dd>
          </div>
          <div>
            <dt>被提及</dt>
            <dd>{{ selectedNode.mentions }}</dd>
          </div>
        </dl>

        <div class="kg__detail-sub">
          <span>关联实体</span>
          <span class="kg__muted">{{ neighbors.length }} 条</span>
        </div>

        <ul class="kg__neighbors">
          <li v-for="row in neighbors" :key="row.node.id + row.predicate">
            <button type="button" class="kg__neighbor" @click="selectedId = row.node.id">
              <span class="kg__pred">{{ predicateLabel(row.predicate) }}</span>
              <span class="kg__dot kg__dot--sm" :style="{ background: metaOf(row.node.type).color }" />
              <span class="kg__neighbor-name">{{ row.node.name }}</span>
            </button>
          </li>
        </ul>

        <div class="kg__detail-actions">
          <el-button size="small" class="kg__drill" @click="drillDown(selectedNode.id)">
            以此为中心查看
          </el-button>          <!-- 图谱 → 综述（B4-25）：拿这个实体当主题去写综述。
               与「以此为中心查看」并排 —— 两个都是「用这个实体做点什么」，
               分开摆会让人以为其中一个是次要的。 -->
          <el-button
            size="small"
            plain
            :disabled="(selectedNode.name ?? '').trim() === ''"
            @click="useAsReviewTopic"
          >
            用它做综述
          </el-button>
        </div>
      </template>

      <p v-else class="kg__detail-empty">
        点画布上的任意实体，这里会显示它的类型、被提及次数和全部关联实体。<br /><br />
        双击实体可以以它为中心重载，看清局部结构。
      </p>
    </aside>
  </div>
</template>

<style scoped>
/* 三栏：过滤器 / 画布 / 详情。高度用视口算，整页不出现滚动条。
   默认值是按「嵌在 DomainView 的页签里」算的（252px = 顶栏 + 卡片内边距 + 页签条 + 页头；
   2026-11-20 · P0-4 随 .layout__main 顶部内边距 24→32 同步 +8，原 244）。
   独立页面（GraphView）没有页签条，会用 --kg-height 覆盖成 100%，由父容器给高度。 */
.kg {
  display: grid;
  grid-template-columns: 176px minmax(0, 1fr) 232px;
  gap: 12px;
  height: var(--kg-height, calc(100vh - 252px));
  min-height: 420px;
}

/* ---- 左栏 ---- */
.kg__rail {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 12px;
  border-right: 1px solid var(--scia-border, var(--scia-border));
  overflow-y: auto;
  /* 横向溢出 2px（实测 scrollWidth 177 / clientWidth 175）——
   * 来自滑块首尾刻度文字居中后各探出半个字。
   * 不修的话栏底会出现一条横向滚动条，视觉上像「页面坏了」。
   *
   * 用 `hidden` 而不是给更小的 padding：padding 再小也治不了
   * 「绝对定位的文字居中于端点」这个来源，只会让滑块更窄。 */
  overflow-x: hidden;
}

.kg__search :deep(.el-input__wrapper) {
  border-radius: var(--r-0, 0);
  /* 与下方 `size="small"` 的按钮对齐到 32（2026-12-08）
   *
   * EP 的 small 档：el-input 26px、el-button 32px。同一栏里
   * 「搜索实体名…」比下面几个按钮矮 6px，下沿是阶梯状。
   * 统一到 32，与全站 .toolbar 口径一致。 */
  min-height: 32px;
}

/* 本体切换：三个按钮铺满侧栏宽度，字号压小以省纵向空间 */
/* 本体切换：**纵向排**，不是横排。
 *
 * ## 为什么改（2026-12-10，C4 之后暴露的回归）
 *
 * 原先这里是 `display: flex` + 每个按钮 `flex: 1` + `padding: 5px 0`（左右内边距清零）。
 * 那时选项写死成「金融 / 材料 / 全部」三个短词，勉强放得下。
 * C4 改成本体注册表里的**学科名**后：
 *   - 「公司金融实证」六个字被压成紧贴的一坨，几乎没有内边距；
 *   - 「全部」被挤到第二行，与上面三个错位。
 *
 * 而且**选项文字长度不可控** —— 将来加一个「材料科学与工程」，
 * 横排无论怎么分配宽度都会溢出。纵向排是唯一稳定的解。
 *
 * 代价是多占约 3 行（≈78px）。侧栏本身 `overflow-y: auto`，窄屏另有
 * `flex-wrap` 兜底，所以不会把下面的类型列表顶出可视区。
 */
.kg__ontology {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  width: 100%;
  gap: 4px;
}

.kg__ontology :deep(.el-radio-button) {
  width: 100%;
}

/* EP 的 radio-button 默认按"横向连体"设计：只给首尾圆角、中间共享边框。
 * 竖排后会变成一列共享边框的格子，看起来像被压扁的表格 —— 所以逐个给边框与圆角。 */
.kg__ontology :deep(.el-radio-button__inner) {
  width: 100%;
  padding: 6px 10px;
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius-tag);
  font-size: 11.5px;
  line-height: 1.5;
  text-align: left;
  /* 长学科名换行，而不是撑破侧栏 */
  white-space: normal;
  box-shadow: none;
}

.kg__ontology :deep(.el-radio-button:not(:first-child) .el-radio-button__inner) {
  border-left: 1px solid var(--scia-border);
}

.kg__ontology :deep(.el-radio-button.is-active .el-radio-button__inner) {
  border-color: var(--scia-primary);
}

/* ---------------- 时间轴（B7-5） ----------------
 *
 * 上下各留 2px：`el-slider` 的 marks 文字在轨道下方，会与下一块
 * 「按类型显示」贴在一起（实测标签底边与它只差 1px）。
 */
.kg__years {
  margin: 2px 0 4px;
}

/* 上内边距给滑块与标题之间留气口。
 *
 * 实测没留时标题底边 = 滑块顶边（都在 y=299），轨道紧贴标题文字，
 * 而滑块的 tooltip 是向上弹的 —— 会直接压住「首次出现年份」。
 * 6px 是能容下 tooltip 尖角的余量（再大左侧栏就浪费一行）。
 *
 * ## 左右为什么是 18px 而不是 2px（2026-12-10 修）
 *
 * EP 的 `.el-slider__button-wrapper` 是 **36×36**，并用 `translateX(-50%)`
 * 把**中心**对齐到端点位置 —— 所以手柄向两侧各探出 18px。
 *
 * 原来左右只给 2px，实测：
 *
 * | 元素 | 左 | 右 |
 * |---|---:|---:|
 * | `.kg__years` 容器 | 232 | 395 |
 * | 左手柄 | **216**（探出 16px） | 252 |
 * | 右手柄 | 375 | **411**（探出 16px） |
 *
 * 而 `.kg__rail` 是 `overflow-x: hidden`（为裁 marks 文字的探出），
 * 于是手柄两端被**直接切掉** —— 看起来就是「滑块溢出了」「左边缺一块」。
 *
 * 下面虽然把视觉 button 改成了 10×16，**但 wrapper 的 36×36 没变**，
 * 探出量按 wrapper 算，所以 padding 仍要给 18px。
 * ⚠️ 改这个值前先量 `--el-slider-button-wrapper-size`。
 */
.kg__year-slider {
  padding: 6px 18px 0;
}

/* 年份范围：与「首次出现年份」同一行，字号比标题小一档 */
.kg__year-span {
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.kg__year-slider :deep(.el-slider__runway) {
  /* 与稿纸风格一致：轨道不用圆角胶囊 */
  border-radius: 0;
}

.kg__year-slider :deep(.el-slider__button) {
  /* 方形滑块，与全站的 0 圆角语言一致（`verify:radius` 白名单里没有 50%） */
  border-radius: 0;
  width: 10px;
  height: 16px;
}

.kg__year-hint {
  /* 与滑块轨道留 4px：轨道本身有 6px 粗，贴着读起来像同一行 */
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

/* 无年份证据的那部分用更淡的字：它是「分母缺口」，不是错误 */
.kg__year-gap {
  color: var(--scia-text-faint, var(--scia-text-muted));
  opacity: 0.85;
}

.kg__rail-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.kg__types {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.kg__type-btn {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  padding: 5px 7px;
  border: none;
  border-radius: var(--r-0, 0);
  background: transparent;
  font-size: 11.5px;
  color: var(--scia-text-body, var(--scia-text-body));
  cursor: pointer;
  transition: background 0.14s ease, opacity 0.14s ease;
}

.kg__type-btn:hover {
  /* 2026-12-03：surface-sunken 映射到 paper-2，在纸底上 1.00:1（完全看不见）。 */
  background: var(--hover-wash);
}

.kg__type--off .kg__type-btn {
  opacity: 0.42;
}

.kg__type--off .kg__dot {
  background: var(--scia-text-disabled) !important;
}

.kg__type-label {
  flex: 1;
  text-align: left;
}

.kg__type-count {
  font-size: 11px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

.kg__dot {
  width: 8px;
  height: 8px;
  flex: none;
  border-radius: 50%;
}

.kg__dot--lg {
  width: 11px;
  height: 11px;
}

.kg__dot--sm {
  width: 6px;
  height: 6px;
}

.kg__link {
  padding: 0;
  border: none;
  background: none;
  font-size: 11.5px;
  color: var(--scia-primary, var(--scia-primary));
  cursor: pointer;
}

.kg__link--block {
  align-self: flex-start;
  padding: 2px 0;
}

.kg__link:hover {
  text-decoration: underline;
}

/* 统计条：钉在左栏底部。
 *
 * 原来用 `margin-top: auto` 顶到底 —— 但父级 `.kg__rail` 是 `overflow-y: auto`，
 * **在可滚动容器里 auto 外边距不生效**（滚动内容的高度由内容决定，
 * 没有「剩余空间」可分）。实测结果：59 实体 / 127 关系 被推到内容末尾，
 * 一屏看不见，掉到画布下方。
 *
 * 改成 sticky：它留在视口底部，滚动类型列表时也一直在。
 * 这比「固定在最后一屏」更有用 —— 实体数是随时要看的参照。 */
.kg__rail-foot {
  position: sticky;
  bottom: 0;
  padding: 8px 0 2px;
  background: var(--paper-1, #f7f7f4);
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

/* ---- 中栏 ---- */
.kg__stage {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.kg__bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.kg__view-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.kg__muted {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.kg__spacer {
  flex: 1 1 auto;
}

.kg__alert {
  margin-bottom: 0;
}

.kg__canvas {
  flex: 1 1 auto;
  width: 100%;
  min-height: 300px;
  border-radius: var(--r-0, 0);
  /* 极淡的径向渐变，让力导向的聚团感更明显（Obsidian 也是深/浅纯底） */
  background: radial-gradient(circle at 50% 45%, var(--scia-surface-subtle) 0%, var(--scia-surface-sunken) 100%);
  border: 1px solid var(--scia-border, var(--scia-border));
}

.kg__truncated {
  margin: 0;
}

/* ---- 右栏 ---- */
.kg__detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-left: 12px;
  border-left: 1px solid var(--scia-border, var(--scia-border));
  overflow-y: auto;
}

.kg__detail-head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.kg__detail-title h3 {
  margin: 0 0 1px;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--scia-text-title, var(--scia-text-title));
  word-break: break-word;
}

.kg__stats {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-sunken);
}

.kg__stats dt {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.kg__stats dd {
  margin: 1px 0 0;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.1;
  color: var(--scia-text-title, var(--scia-text-title));
  font-variant-numeric: tabular-nums;
}

.kg__detail-sub {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.kg__neighbors {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.kg__neighbor {
  display: flex;
  align-items: center;
  gap: 5px;
  width: 100%;
  padding: 5px 6px;
  border: none;
  border-radius: var(--r-0, 0);
  background: transparent;
  font-size: 11.5px;
  text-align: left;
  color: var(--scia-text-body, var(--scia-text-body));
  cursor: pointer;
}

.kg__neighbor:hover {
  background: var(--scia-surface-sunken);
}

.kg__pred {
  flex: none;
  font-size: 11px;
  padding: 1px 5px;
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-sunken);
  color: var(--scia-text-muted);
}

.kg__neighbor-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 两个动作竖排、各自贴左（B4-25）。
 * 右栏只有 232px，并排两个按钮会把「以此为中心查看」挤成两行。
 * 竖排也让「下钻」与「去综述」在视觉上同级 —— 它们是两个平行的下一步。 */
.kg__detail-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

/* Element 的按钮在 flex 列里默认 `align-self: stretch` 之外还会占满宽度，
   这里限成内容宽 —— 232px 的栏里两个满宽按钮会显得像「表单提交」。 */
.kg__detail-actions :deep(.el-button) {
  margin-left: 0;
  width: auto;
}

.kg__detail-empty {
  margin: 20px 0 0;
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

/* ---- 窄屏：详情收到画布下方，过滤器横排 ---- */
@media (max-width: 1180px) {
  .kg {
    grid-template-columns: 152px minmax(0, 1fr);
  }

  .kg__detail {
    display: none;
  }
}

@media (max-width: 768px) {
  .kg {
    grid-template-columns: 1fr;
    height: auto;
    min-height: 0;
  }

  .kg__rail {
    flex-direction: row;
    flex-wrap: wrap;
    align-items: center;
    padding: 0 0 10px;
    border-right: none;
    border-bottom: 1px solid var(--scia-border, var(--scia-border));
    overflow: visible;
  }

  .kg__search {
    flex: 1 1 160px;
  }

  .kg__rail-head,
  .kg__rail-foot {
    display: none;
  }

  .kg__types {
    flex-direction: row;
    flex-wrap: wrap;
    gap: 4px;
  }

  .kg__type-btn {
    padding: 3px 7px;
  }

  .kg__canvas {
    height: 380px;
    flex: none;
  }
}
</style>
