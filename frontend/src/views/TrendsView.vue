<script setup lang="ts">
/**
 * 趋势雷达（P7，2026-12-16）——「近 5 年 × 6 个方向」的文献数 + 标题热词迁移。
 *
 * ## 边界（照抄后端 `note`，不自己另说一套）
 *
 * - **不做预测**：只给已发生的年份计数；
 * - **年份为空 / 早于窗口的文献单列**（`no_year` / `older`），不进图 —— 塞进任何一年
 *   都会让那根柱子虚高，和「图谱年份轴」把 `relations_without_year` 单列是同一个理由；
 * - **热词 ≠ 研究热度**：中文没分词库，是 2–5 字 n-gram + 停用字过滤 + 文档集去重，
 *   英文按词与相邻双词 —— 它反映的是「标题措辞」。
 *
 * ## 为什么单独一页（`/trends`）
 *
 * `流程`里没它，但它回答的是「我这批文献在往哪走」——属于「材料」的工具（同知识图谱）。
 * 内容只需一屏：一张折线 + 6 个方向数字 + 一张热词表；并入文献库会把文献库那 4539 行
 * 再撑一圈。
 */
import { computed, onMounted, ref } from "vue";

import { apiLibraryTrends, type TrendDirection, type TrendRadar } from "@/api/library";
import { ApiRequestError } from "@/api/http";
import { CHART_TOOLTIP, useECharts, type EChartsCoreOption } from "@/composables/useECharts";
import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";
import {
  AXIS_LABEL,
  CHART_FONT,
  GRID_DEFAULT,
  SERIES_LINE,
  SPLIT_LINE,
  TITLE_COLOR,
  TRACK_COLOR,
} from "@/utils/chart-theme";
import {
  DIRECTION_COLORS,
  TREND_YEAR_OPTIONS,
  directionPeak,
  separatedLine,
  trendLabel,
  windowLabel,
} from "@/utils/trends";

const radar = ref<TrendRadar | null>(null);
const loading = ref(false);
const errorText = ref("");
const years = ref<number>(5);

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  try {
    radar.value = await apiLibraryTrends({ years: years.value });
  } catch (error) {
    errorText.value = error instanceof ApiRequestError ? error.message : "趋势数据加载失败";
    radar.value = null;
  } finally {
    loading.value = false;
  }
}

onMounted(() => void load());

/* ---------------- 折线图：6 个方向 × 年份 ---------------- */

const chartRef = ref<HTMLElement | null>(null);

/** 某个方向某一年的值（`by_year` 的键是字符串年份）。 */
function valueOf(direction: TrendDirection, year: number): number {
  return direction.by_year[String(year)] ?? 0;
}

const chartOption = computed<EChartsCoreOption>(() => {
  const current = radar.value;
  if (current === null) return {};
  return {
    // legend 在顶部占一行 —— grid.top 要留出它，否则图例压在线上
    grid: { ...GRID_DEFAULT, top: 34 },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 14,
      itemHeight: 8,
      itemGap: 14,
      textStyle: { fontSize: 11, color: TITLE_COLOR, fontFamily: CHART_FONT },
    },
    tooltip: {
      ...CHART_TOOLTIP,
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: TRACK_COLOR } },
      valueFormatter: (value: unknown) => `${value as number} 篇`,
    },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: current.years.map(String),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: AXIS_LABEL,
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      splitNumber: 4,
      splitLine: SPLIT_LINE,
      axisLabel: AXIS_LABEL,
    },
    series: current.directions.map((direction, index) => {
      const color = DIRECTION_COLORS[index % DIRECTION_COLORS.length];
      return {
        ...SERIES_LINE,
        name: direction.subject,
        data: current.years.map((year) => valueOf(direction, year)),
        lineStyle: { ...SERIES_LINE.lineStyle, color },
        itemStyle: { color },
      };
    }),
  };
});

useECharts(chartRef, chartOption, undefined, "折线图：近 5 年各方向文献数");

const windowText = computed(() => (radar.value ? windowLabel(radar.value.years) : ""));
const separated = computed(() => (radar.value ? separatedLine(radar.value) : ""));

/** 热词表里的年份列（从窗口年份来，不写死 5 列）。 */
const tableYears = computed<number[]>(() => radar.value?.years ?? []);
</script>

<template>
  <div class="trends">
    <PageShell
      title="趋势雷达"
      :loading="loading && radar === null"
      :error="errorText"
      :on-retry="load"
      :stats-visible="radar !== null"
    >
      <template #stats>
        <span class="trends__stat">
          窗口 {{ windowText }} 共 {{ radar?.window_total ?? 0 }} 篇 ·
          可见 {{ radar?.total_visible ?? 0 }} 篇 ·
          {{ separated }}
        </span>
      </template>
      <template #actions-extra>
        <el-radio-group v-model="years" size="small" @change="load">
          <el-radio-button v-for="option in TREND_YEAR_OPTIONS" :key="option" :value="option">
            近 {{ option }} 年
          </el-radio-button>
        </el-radio-group>
      </template>
    </PageShell>

    <EmptyState
      v-if="!loading && errorText === '' && radar !== null && radar.total_visible === 0"
      description="还没有可统计的文献"
      hint="导入文献并填好年份后，这里会按方向画出近 5 年的走势"
      action-text="去文献库导入"
      @action="$router.push('/library')"
    />

    <template v-else-if="radar !== null">
      <!-- 方向热度：折线 + 6 个方向数字 -->
      <section class="trends__card">
        <header class="trends__head">
          <h2 class="trends__h">方向热度（{{ windowText }}）</h2>
          <span class="trends__hint">按发表年份 · 每年一篇计一次</span>
        </header>

        <div ref="chartRef" class="trends__chart" />

        <ul class="trends__dirs">
          <li v-for="(direction, index) in radar.directions" :key="direction.subject" class="trends__dir">
            <i
              class="trends__swatch"
              :style="{ background: DIRECTION_COLORS[index % DIRECTION_COLORS.length] }"
              aria-hidden="true"
            />
            <span class="trends__dir-name">{{ direction.subject }}</span>
            <span class="trends__dir-count">{{ direction.total }} 篇</span>
            <span class="trends__dir-peak">{{ directionPeak(direction) }}</span>
          </li>
        </ul>
      </section>

      <!-- 热词迁移：标题措辞按年 -->
      <section class="trends__card">
        <header class="trends__head">
          <h2 class="trends__h">热词迁移（标题措辞）</h2>
          <span class="trends__hint">
            至少出现在 {{ radar.min_term_docs }} 篇标题里才入榜 ·
            「升温/降温」= 后 {{ Math.max(1, Math.floor(radar.years.length / 2)) }} 年较前
            {{ Math.max(1, Math.floor(radar.years.length / 2)) }} 年
          </span>
        </header>

        <div v-if="radar.hot_terms.length === 0" class="trends__none">
          窗口内没有达到门槛的热词（每篇标题的用词太分散，或文献太少）。
        </div>

        <div v-else class="trends__table-wrap">
          <table class="trends__table">
            <thead>
              <tr>
                <th class="trends__th-term">词</th>
                <th v-for="year in tableYears" :key="year" class="trends__th">{{ year }}</th>
                <th class="trends__th">趋势</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in radar.hot_terms" :key="item.term">
                <td class="trends__td-term">{{ item.term }}</td>
                <td v-for="year in tableYears" :key="year" class="trends__td">
                  {{ item.by_year[String(year)] ?? 0 }}
                </td>
                <td class="trends__td">
                  <span class="trends__tag" :class="`trends__tag--${item.trend}`">
                    {{ trendLabel(item.trend) }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <p class="trends__note">{{ radar.note }}</p>
    </template>
  </div>
</template>

<style scoped>
.trends {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 0;
}

.trends__stat {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.trends__card {
  padding: 14px 16px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
}

.trends__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.trends__h {
  margin: 0;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--ink-900);
}

.trends__hint {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.trends__chart {
  width: 100%;
  height: 260px;
}

/* ---------------- 6 个方向数字 ---------------- */

.trends__dirs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px 16px;
  margin: 10px 0 0;
  padding: 10px 0 0;
  border-top: 1px solid var(--rule);
  list-style: none;
}

.trends__dir {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
  font-size: var(--fs-micro);
  line-height: 1.7;
}

.trends__swatch {
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  align-self: center;
}

.trends__dir-name {
  color: var(--ink-900);
  font-weight: 600;
}

.trends__dir-count {
  color: var(--ink-600);
  font-variant-numeric: tabular-nums;
}

.trends__dir-peak {
  color: var(--ink-400);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* ---------------- 热词表 ---------------- */

.trends__none {
  font-size: var(--fs-label);
  color: var(--ink-400);
  line-height: 1.6;
}

.trends__table-wrap {
  overflow-x: auto;
}

.trends__table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-micro);
}

.trends__th {
  padding: 4px 6px;
  border-bottom: 1px solid var(--rule-strong);
  font-weight: 400;
  color: var(--ink-400);
  text-align: right;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.trends__th-term {
  padding: 4px 6px;
  border-bottom: 1px solid var(--rule-strong);
  font-weight: 400;
  color: var(--ink-400);
  text-align: left;
}

.trends__td {
  padding: 4px 6px;
  border-bottom: 1px solid var(--rule);
  color: var(--ink-600);
  text-align: right;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.trends__td-term {
  padding: 4px 6px;
  border-bottom: 1px solid var(--rule);
  color: var(--ink-900);
  font-weight: 600;
  text-align: left;
  word-break: break-word;
}

.trends__tag {
  display: inline-block;
  padding: 0 6px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  line-height: 1.6;
  color: var(--ink-600);
}

.trends__tag--up {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.trends__tag--down {
  color: var(--ink-400);
}

.trends__note {
  margin: 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

@media (max-width: 900px) {
  .trends__dirs {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
