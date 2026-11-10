<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, ref } from "vue";

import { apiGraphStats } from "@/api/domain";
import { apiIdeaStats } from "@/api/ideas";
import { apiListDocuments } from "@/api/library";
import { fetchHealth, fetchReadiness } from "@/api/health";
import { ApiRequestError } from "@/api/http";
import StatCard from "@/components/StatCard.vue";
import { useCountUp } from "@/composables/useCountUp";
import {
  CHART_COLORS,
  CHART_TEXT_STYLE,
  CHART_TOOLTIP,
  useECharts,
  type EChartsCoreOption,
} from "@/composables/useECharts";
import { ROLE_LABELS, STATUS_LABELS } from "@/constants/labels";
import { useAuthStore } from "@/stores/auth";
import { formatDateTime } from "@/utils/format";
import type { HealthResponse, ReadinessResponse } from "@/types/api";

const auth = useAuthStore();

const health = ref<HealthResponse | null>(null);
const readiness = ref<ReadinessResponse | null>(null);
const healthError = ref("");
const loading = ref(false);

/* 快捷入口统计（接口已存在，仅展示，不新增后端能力） */
const docTotal = ref<number | null>(null);
const ideaTotal = ref<number | null>(null);
const entityTotal = ref<number | null>(null);
const statsLoading = ref(false);

/* 数字滚动展示：数据到达后 400ms 内从 0 缓动到目标值 */
const docTotalDisplay = useCountUp(docTotal);
const ideaTotalDisplay = useCountUp(ideaTotal);
const entityTotalDisplay = useCountUp(entityTotal);

/* ---- 欢迎区：称呼 + 当天日期 + 一句状态文案（纯前端计算，不新增接口） ---- */
const greeting = computed<string>(() => {
  const name = auth.user?.full_name?.trim() ?? "";
  if (name === "") {
    return "你好";
  }
  // 已存在全名时取姓氏习惯称呼（中文默认保留全名更自然，这里保留全名）
  return `你好，${name}`;
});

const todayText = computed<string>(() => {
  const now = new Date();
  const weekdays = ["日", "一", "二", "三", "四", "五", "六"];
  return `${now.getFullYear()} 年 ${now.getMonth() + 1} 月 ${now.getDate()} 日 · 星期${
    weekdays[now.getDay()]
  }`;
});

/** 可选依赖：缺席不影响核心链路，单独给一句不带故障感的说明 */
const OPTIONAL_DEPS: Record<string, string> = {
  redis: "定时任务队列",
};

/** 状态文案：按依赖就绪情况给一句人话，避免一上来就展示技术术语 */
const statusHint = computed<string>(() => {
  if (healthError.value !== "") {
    return "后端服务未响应，请检查服务是否已启动";
  }
  if (readiness.value === null) {
    return "正在检查依赖服务状态…";
  }
  const failed = Object.entries(readiness.value.checks ?? {})
    .filter(([, ok]) => !ok)
    .map(([name]) => name);
  if (failed.length === 0) {
    return "所有依赖服务运行正常，可以开始今天的检索与写作";
  }
  const blocking = failed.filter((name) => OPTIONAL_DEPS[name] === undefined);
  if (blocking.length === 0) {
    const names = failed.map((name) => OPTIONAL_DEPS[name]).join("、");
    return `${names}未启动，问答、综述、检索等功能不受影响`;
  }
  return `依赖服务 ${blocking.join("、")} 暂不可用，其余功能不受影响`;
});

async function refreshAll(): Promise<void> {
  await Promise.all([loadHealth(), loadStats()]);
}

async function loadHealth(): Promise<void> {
  loading.value = true;
  healthError.value = "";
  try {
    health.value = await fetchHealth();
    readiness.value = await fetchReadiness();
  } catch (error) {
    health.value = null;
    readiness.value = null;
    healthError.value =
      error instanceof ApiRequestError ? error.message : "无法连接后端服务";
    ElMessage.error(healthError.value);
  } finally {
    loading.value = false;
  }
}

async function loadStats(): Promise<void> {
  statsLoading.value = true;
  const results = await Promise.allSettled([
    apiListDocuments({ page: 1, page_size: 1 }),
    apiIdeaStats("mine"),
    apiGraphStats(),
  ]);
  if (results[0].status === "fulfilled") docTotal.value = results[0].value.total;
  if (results[1].status === "fulfilled") ideaTotal.value = results[1].value.total;
  if (results[2].status === "fulfilled") entityTotal.value = results[2].value.entity_total;
  statsLoading.value = false;
  void loadDocTrend();
}

/* ---- 文献按月入库量：分页拉全量 created_at 后本地聚合，不新增后端接口 ---- */
const monthTrend = ref<{ month: string; count: number }[]>([]);
const trendLoading = ref(false);

async function loadDocTrend(): Promise<void> {
  trendLoading.value = true;
  try {
    const pageSize = 100;
    const first = await apiListDocuments({ page: 1, page_size: pageSize });
    const items = [...first.items];
    const pages = Math.ceil(first.total / pageSize);
    // 后端 page_size 上限 100，超过部分逐页补齐（最多取 5 页，避免异常数据拖慢首屏）
    for (let page = 2; page <= Math.min(pages, 5); page += 1) {
      const next = await apiListDocuments({ page, page_size: pageSize });
      items.push(...next.items);
    }
    monthTrend.value = aggregateByMonth(items.map((item) => item.created_at));
  } catch {
    monthTrend.value = [];
  } finally {
    trendLoading.value = false;
  }
}

/** 把 ISO 时间列表聚合成最近 6 个自然月的入库量，缺失月份补 0 */
function aggregateByMonth(dates: string[]): { month: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const raw of dates) {
    if (typeof raw !== "string" || raw.length < 7) continue;
    const month = raw.slice(0, 7); // YYYY-MM
    counts.set(month, (counts.get(month) ?? 0) + 1);
  }
  const now = new Date();
  const series: { month: string; count: number }[] = [];
  for (let offset = 5; offset >= 0; offset -= 1) {
    const d = new Date(now.getFullYear(), now.getMonth() - offset, 1);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
    series.push({ month: key, count: counts.get(key) ?? 0 });
  }
  // 演示库的入库时间高度集中在同一月，缺失月份已由上面的循环补 0，
  // 折线自然呈现"前期贴底、末月抬升"的真实形态，不做任何人为平滑或补值。
  return series;
}

onMounted(() => {
  void loadHealth();
  void loadStats();
});

/* ---- 文献入库趋势图（最近 6 个自然月，数据源为文献列表的 created_at） ---- */
const docTrendRef = ref<HTMLElement | null>(null);
const hasTrend = computed<boolean>(
  () => monthTrend.value.some((item) => item.count > 0),
);

const docTrendOption = computed<EChartsCoreOption>(() => ({
  grid: { left: 8, right: 12, top: 16, bottom: 4, containLabel: true },
  tooltip: {
    ...CHART_TOOLTIP,
    trigger: "axis",
    axisPointer: { type: "line", lineStyle: { color: "#d9dce1" } },
    valueFormatter: (value: unknown) => `${value as number} 篇`,
  },
  xAxis: {
    type: "category",
    boundaryGap: false,
    data: monthTrend.value.map((item) => item.month.slice(5) + " 月"),
    axisLine: { lineStyle: { color: "#e5e6eb" } },
    axisTick: { show: false },
    axisLabel: { ...CHART_TEXT_STYLE, fontSize: 11 },
  },
  yAxis: {
    type: "value",
    minInterval: 1,
    splitLine: { lineStyle: { color: "#f2f3f5" } },
    axisLabel: { ...CHART_TEXT_STYLE, fontSize: 11 },
  },
  series: [
    {
      type: "line",
      name: "入库量",
      smooth: true,
      symbol: "circle",
      symbolSize: 6,
      data: monthTrend.value.map((item) => item.count),
      lineStyle: { width: 2, color: CHART_COLORS[0] },
      itemStyle: { color: CHART_COLORS[0], borderColor: "#ffffff", borderWidth: 1.5 },
      // 只在有值的月份标数字：全为 0 的月份连排 0 会显得嘈杂
      label: {
        show: true,
        position: "top",
        distance: 6,
        fontSize: 11,
        color: "#4e5969",
        formatter: (params: { value: number }) => (params.value > 0 ? String(params.value) : ""),
      },
      areaStyle: {
        color: {
          type: "linear",
          x: 0,
          y: 0,
          x2: 0,
          y2: 1,
          colorStops: [
            { offset: 0, color: "rgba(37, 99, 235, 0.18)" },
            { offset: 1, color: "rgba(37, 99, 235, 0.01)" },
          ],
        },
      },
    },
  ],
}));

useECharts(docTrendRef, docTrendOption);
</script>

<template>
  <div class="dashboard">
    <!-- 欢迎区：左侧问候 + 日期 + 状态文案，右侧刷新 -->
    <section class="hero">
      <div class="hero__text">
        <h2 class="hero__title">{{ greeting }}</h2>
        <p class="hero__meta">{{ todayText }}</p>
        <p class="hero__hint">{{ statusHint }}</p>
      </div>
      <el-button :loading="loading || statsLoading" @click="refreshAll">刷新</el-button>
    </section>

    <!-- KPI 指标卡网格：页面视觉重心 -->
    <section v-loading="statsLoading" class="stat-grid stagger">
      <StatCard
        label="文献库"
        :value="docTotalDisplay"
        hint="篇文献已入库"
        tone="blue"
        to="/library"
        :icon="'M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5zM4 17.5h16M8 7h8M8 10.5h5'"
      />
      <StatCard
        label="科研 Idea"
        :value="ideaTotalDisplay"
        hint="条我的 Idea"
        tone="purple"
        to="/ideas"
        :icon="'M9 18h6M10 21h4M12 3a6 6 0 0 1 4 10.5c-.7.6-1 1.5-1 2.5h-6c0-1-.3-1.9-1-2.5A6 6 0 0 1 12 3z'"
      />
      <StatCard
        label="领域图谱"
        :value="entityTotalDisplay"
        hint="个图谱实体"
        tone="green"
        to="/domain"
        :icon="'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2c3 3.5 3 16.5 0 20M12 2c-3 3.5-3 16.5 0 20'"
      />
    </section>

    <!-- 文献入库趋势：最近 6 个自然月，无数据时整块不出图 -->
    <el-card v-if="hasTrend" v-loading="trendLoading" class="page-card">
      <div class="toolbar trend__head">
        <span class="card-title" style="margin-bottom: 0">文献入库趋势</span>
        <span class="trend__hint">最近 6 个月 · 按入库时间统计</span>
      </div>
      <div ref="docTrendRef" class="trend__chart" />
    </el-card>

    <!-- 账号信息：降级为紧凑单行信息条，不再占据首屏 -->
    <section v-if="auth.user" class="info-bar">
      <span class="info-bar__item">
        <span class="info-bar__label">姓名</span>{{ auth.user.full_name }}
      </span>
      <span class="info-bar__sep" aria-hidden="true" />
      <span class="info-bar__item">
        <span class="info-bar__label">角色</span>{{ ROLE_LABELS[auth.user.role] }}
      </span>
      <span class="info-bar__sep" aria-hidden="true" />
      <span class="info-bar__item">
        <span class="info-bar__label">邮箱</span>{{ auth.user.email }}
      </span>
      <span class="info-bar__sep" aria-hidden="true" />
      <span class="info-bar__item">
        <span class="info-bar__label">上次登录</span>{{ formatDateTime(auth.user.last_login_at) }}
      </span>
      <span class="info-bar__spacer" />
      <el-tag size="small" type="info">{{ STATUS_LABELS[auth.user.status] }}</el-tag>
    </section>

    <!-- 服务状态：保留，但视觉权重降到最低 -->
    <el-card class="page-card">
      <template #header>
        <div class="toolbar" style="margin-bottom: 0">
          <span class="card-title" style="margin-bottom: 0">后端服务状态</span>
          <el-button size="small" :loading="loading" @click="loadHealth">刷新</el-button>
        </div>
      </template>

      <el-alert
        v-if="healthError !== ''"
        :title="healthError"
        type="error"
        show-icon
        :closable="false"
      />

      <template v-else-if="health">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="服务名称">{{ health.app }}</el-descriptions-item>
          <el-descriptions-item label="版本">{{ health.version }}</el-descriptions-item>
          <el-descriptions-item label="运行环境">{{ health.env }}</el-descriptions-item>
          <el-descriptions-item label="存活状态">
            <el-tag type="success" size="small" class="en-label">{{ health.status }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="就绪状态">
            <el-tag
              :type="readiness?.status === 'ok' ? 'success' : 'warning'"
              size="small"
              class="en-label"
            >
              {{ readiness?.status ?? "未知" }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="依赖检查">
            <template v-if="readiness">
              <el-tag
                v-for="(ok, name) in readiness.checks"
                :key="name"
                :type="ok ? 'success' : 'danger'"
                size="small"
                style="margin-right: 8px"
              >
                {{ name }}：{{ ok ? "正常" : "不可用" }}
              </el-tag>
            </template>
            <span v-else>—</span>
          </el-descriptions-item>
        </el-descriptions>
        <p v-if="readiness?.status === 'degraded'" class="page-desc" style="margin: 12px 0 0">
          依赖不可用属预期情况：数据库与 Redis 未启动时，就绪探针返回 503。
        </p>
      </template>

      <el-skeleton v-else :rows="3" animated />
    </el-card>
  </div>
</template>

<style scoped>
.dashboard {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

/* ---- 欢迎区：无卡片包裹，直接躺在页面背景上，留白充足 ---- */
.hero {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  padding: 4px 4px 0;
}

.hero__title {
  margin: 0;
  font-size: 24px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: 0.2px;
  color: var(--scia-text-title, var(--scia-text-title));
}

.hero__meta {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

.hero__hint {
  margin: 10px 0 0;
  font-size: 14px;
  color: var(--scia-text-body, var(--scia-text-body));
}

/* ---- KPI 指标卡网格：桌面三列，窄屏单列 ---- */
.stat-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 16px;
}

/* ---- 入库趋势图 ---- */
.trend__head {
  margin-bottom: 8px;
}

.trend__hint {
  font-size: 12px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.trend__chart {
  width: 100%;
  height: 220px;
}

/* ---- 账号信息条：紧凑单行，浅色底 + 细分隔 ---- */
.info-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 12px 20px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius-card, 12px);
  background: var(--scia-surface, #ffffff);
  box-shadow: var(--scia-shadow-card);
  font-size: 13px;
  color: var(--scia-text-body, var(--scia-text-body));
}

.info-bar__item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-variant-numeric: tabular-nums;
}

.info-bar__label {
  font-size: 12px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.info-bar__sep {
  width: 1px;
  height: 12px;
  background: var(--scia-border, var(--scia-border));
}

.info-bar__spacer {
  flex: 1 1 auto;
}

@media (max-width: 768px) {
  .stat-grid {
    grid-template-columns: 1fr;
  }

  .hero {
    flex-direction: column;
    gap: 12px;
  }

  .hero__title {
    font-size: 20px;
  }

  .info-bar__sep {
    display: none;
  }
}
</style>
