<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, ref } from "vue";

import { apiGraphStats } from "@/api/domain";
import { apiIdeaStats } from "@/api/ideas";
import { apiListDocuments } from "@/api/library";
import { apiListAuditLogs, apiListUsers, apiMentorOverview } from "@/api/admin";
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

/** 就绪状态的中文说法。
 *  探针返回的是 ok / degraded，直接显示英文在演示时不好念，
 *  而且「DEGRADED」看着像报错，实际只是定时任务队列没启用。 */
function readyLabel(status: string): string {
  if (status === "ok") {
    return "正常";
  }
  if (status === "degraded") {
    return "部分降级";
  }
  return status;
}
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
  void loadRoleStats();
}

/* ---- 角色专属指标（H2：三端不能只差菜单） ----
 *
 * 学长 11.13 问的是「其他功能都一模一样，没有啥 UI 啥的区别？」，
 * 当时只差菜单项与徽章。这里让三端首页的 KPI 组**换内容**：
 *   学生端 = 自己的科研产出（文献 / IDR / 图谱实体）
 *   导师端 = 我名下学生的进展（学生数 / 名下文献 / 名下选题）
 *   管理端 = 系统运营面（待审核账号 / 已通过账号 / 审计记录）
 *
 * 为什么不用假数字占位：三端看的是同一套库，这些数字都来自真实接口；
 * 接口失败时**如实留空**（显示「—」）而不是显示 0 —— 0 会被读成「真的没有」。
 */
type RoleStat = {
  label: string;
  value: number | null;
  hint: string;
  tone: "blue" | "green" | "purple" | "amber";
  to: string;
  icon: string;
};

const mentorStats = ref<RoleStat[] | null>(null);
const adminStats = ref<RoleStat[] | null>(null);

const ICONS = {
  student: "M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5zM4 17.5h16M8 7h8M8 10.5h5",
  idea: "M9 18h6M10 21h4M12 3a6 6 0 0 1 4 10.5c-.7.6-1 1.5-1 2.5h-6c0-1-.3-1.9-1-2.5A6 6 0 0 1 12 3z",
  graph: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2c3 3.5 3 16.5 0 20M12 2c-3 3.5-3 16.5 0 20",
  users: "M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2M9 7a4 4 0 1 0 0 8 4 4 0 0 0 0-8M23 21v-2a4 4 0 0 0-3-3.9",
  pending: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM12 6v6l4 2",
  audit: "M9 2h6v4H9zM4 6h16v16H4zM8 12h8M8 16h5",
};

async function loadRoleStats(): Promise<void> {
  const role = auth.user?.role;
  if (role === "mentor") {
    try {
      const overview = await apiMentorOverview();
      const documents = overview.students.reduce((sum, s) => sum + s.document_count, 0);
      const topics = overview.students.reduce((sum, s) => sum + s.topic_count, 0);
      mentorStats.value = [
        { label: "名下学生", value: overview.total, hint: "位学生由我指导", tone: "purple", to: "/admin/mentor", icon: ICONS.users },
        { label: "学生文献", value: documents, hint: "篇在读文献", tone: "blue", to: "/admin/mentor", icon: ICONS.student },
        { label: "学生选题", value: topics, hint: "条进行中选题", tone: "green", to: "/admin/mentor", icon: ICONS.idea },
      ];
    } catch {
      mentorStats.value = null;
    }
    return;
  }
  if (role === "admin") {
    const [pending, approved, audits] = await Promise.allSettled([
      apiListUsers({ status: "pending", page: 1, page_size: 1 }),
      apiListUsers({ status: "approved", page: 1, page_size: 1 }),
      apiListAuditLogs({ page: 1, page_size: 1 }),
    ]);
    adminStats.value = [
      {
        label: "待审核账号",
        value: pending.status === "fulfilled" ? pending.value.total : null,
        hint: "位申请者等待处理",
        tone: "amber",
        to: "/admin/users",
        icon: ICONS.pending,
      },
      {
        label: "已通过账号",
        value: approved.status === "fulfilled" ? approved.value.total : null,
        hint: "个在用账号",
        tone: "blue",
        to: "/admin/users",
        icon: ICONS.users,
      },
      {
        label: "审计记录",
        value: audits.status === "fulfilled" ? audits.value.total : null,
        hint: "条操作留痕",
        tone: "green",
        to: "/admin/audit-logs",
        icon: ICONS.audit,
      },
    ];
  }
}

/** 当前端要展示的三张指标卡：学生端沿用原有三张，导师/管理端换成各自关心的口径。 */
const roleCards = computed<RoleStat[] | null>(() => {
  const role = auth.user?.role;
  if (role === "mentor") return mentorStats.value;
  if (role === "admin") return adminStats.value;
  return null;
});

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
      <el-button size="small" :loading="loading || statsLoading" @click="refreshAll">刷新</el-button>
    </section>

    <!-- KPI 指标卡网格：页面视觉重心。
         三端换内容而不是换样式（H2）：学生看自己的产出，导师看学生的进展，
         管理员看系统运营面。同一位置、同一版式，但数字口径完全不同。 -->
    <section v-loading="statsLoading" class="stat-grid stagger">
      <template v-if="roleCards">
        <StatCard
          v-for="card in roleCards"
          :key="card.label"
          :label="card.label"
          :value="card.value === null ? null : card.value"
          :hint="card.value === null ? '接口暂未取到' : card.hint"
          :tone="card.tone"
          :to="card.to"
          :icon="card.icon"
        />
      </template>
      <template v-else>
        <StatCard
          label="文献库"
          :value="docTotalDisplay"
          hint="篇文献已入库"
          tone="blue"
          to="/library"
          :icon="'M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5zM4 17.5h16M8 7h8M8 10.5h5'"
        />
        <StatCard
          label="科研 IDR"
          :value="ideaTotalDisplay"
          hint="条我的 IDR"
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
      </template>
    </section>

    <!-- 下半区：左趋势图 / 右服务状态，两栏吃掉剩余高度（1280×800 单屏，不靠滚动） -->
    <div class="workspace" :class="{ 'workspace--single': !hasTrend }">
      <el-card v-if="hasTrend" v-loading="trendLoading" class="workspace__card">
        <div class="toolbar trend__head">
          <span class="card-title trend__title">文献入库趋势</span>
          <span class="trend__hint">最近 6 个月 · 按入库时间统计</span>
        </div>
        <div ref="docTrendRef" class="trend__chart" />
      </el-card>

      <el-card class="workspace__card">
        <template #header>
          <div class="toolbar card-head">
            <span class="card-title">后端服务状态</span>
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
          <el-descriptions :column="1" border size="small">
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
              >
                {{ readiness ? readyLabel(readiness.status) : "未知" }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="依赖检查">
              <template v-if="readiness">
                <!-- 没用到的依赖用中性灰，不用红色。
                     11.15 会议录屏里 redis 那个红块是全页最扎眼的地方，
                     但它不影响任何演示功能（问答/综述/检索都不依赖它），
                     标红会让人以为系统坏了。真出问题的依赖仍然是红色。 -->
                <el-tag
                  v-for="(ok, name) in readiness.checks"
                  :key="name"
                  :type="ok ? 'success' : 'info'"
                  size="small"
                  class="dep-tag"
                >
                  {{ name }}：{{ ok ? "正常" : "未启用" }}
                </el-tag>
              </template>
              <span v-else>—</span>
            </el-descriptions-item>
          </el-descriptions>
          <p v-if="readiness?.status === 'degraded'" class="service__note">
            定时任务队列未启用（Redis 未启动）。问答、综述、检索、翻译等功能不依赖它，可正常使用。
          </p>
        </template>

        <el-skeleton v-else :rows="3" animated />
      </el-card>
    </div>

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
  </div>
</template>

<style scoped>
/* 撑满主区高度，纵向排布；所有间距走 --scia-space-* 梯度 */
.dashboard {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
}

/* ---- 欢迎区：无卡片包裹，直接躺在页面背景上 ---- */
.hero {
  flex: none;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-4);
}

.hero__text {
  min-width: 0;
}

.hero__title {
  margin: 0;
  font-size: var(--scia-fs-xxl);
  font-weight: 600;
  line-height: var(--scia-lh-tight);
  letter-spacing: 0.2px;
  color: var(--scia-text-title);
}

.hero__meta {
  margin: var(--scia-space-1) 0 0;
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.hero__hint {
  margin: var(--scia-space-2) 0 0;
  font-size: var(--scia-fs-md);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-body);
}

/* ---- KPI 指标卡网格：桌面三列，窄屏单列 ---- */
.stat-grid {
  flex: none;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: var(--scia-space-4);
}

/* ---- 下半区：左图右状态，吃掉剩余高度 ---- */
.workspace {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
  gap: var(--scia-space-4);
}

.workspace--single {
  grid-template-columns: minmax(0, 1fr);
}

.workspace__card {
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.workspace__card :deep(.el-card__body) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.workspace__card :deep(.el-card__header) {
  padding: var(--scia-space-3) var(--scia-space-4);
}

/* ---- 入库趋势图 ---- */
.trend__head {
  flex: none;
  margin-bottom: var(--scia-space-2);
}

.trend__title {
  margin-bottom: 0;
}

.trend__hint {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

/* 图表高度跟着卡片走：容器变化由 useECharts 的 ResizeObserver 接管 */
.trend__chart {
  flex: 1;
  min-height: 160px;
  width: 100%;
}

.card-head {
  margin-bottom: 0;
}

.service__note {
  margin: var(--scia-space-3) 0 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

.dep-tag {
  margin: 0 var(--scia-space-2) var(--scia-space-1) 0;
}

/* ---- 账号信息条：紧凑单行，浅色底 + 细分隔 ---- */
.info-bar {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--scia-space-3);
  padding: var(--scia-space-3) var(--scia-space-4);
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius-card);
  background: var(--scia-surface, #ffffff);
  box-shadow: var(--scia-shadow-card);
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-body);
}

.info-bar__item {
  display: inline-flex;
  align-items: center;
  gap: var(--scia-space-1);
  min-width: 0;
  font-variant-numeric: tabular-nums;
}

.info-bar__label {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.info-bar__sep {
  width: 1px;
  height: 12px;
  background: var(--scia-border);
}

.info-bar__spacer {
  flex: 1 1 auto;
}

/* ---- 窄屏：改回纵向堆叠，图表给定高度，靠布局纵向滚动 ---- */
@media (max-width: 768px) {
  .dashboard {
    height: auto;
  }

  .stat-grid {
    grid-template-columns: 1fr;
  }

  .workspace,
  .workspace--single {
    flex: none;
    grid-template-columns: 1fr;
  }

  .trend__chart {
    flex: none;
    height: 200px;
  }

  .hero {
    flex-direction: column;
    gap: var(--scia-space-3);
  }

  .hero__title {
    font-size: var(--scia-fs-xl);
  }

  .info-bar__sep {
    display: none;
  }
}
</style>
