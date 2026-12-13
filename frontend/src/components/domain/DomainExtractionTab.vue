<script setup lang="ts">
/**
 * 领域知识 · 「工艺参数与缺陷」页签（S2-2 拆分，2026-11-22）。
 *
 * 从 DomainView 拆出的抽取侧：抽取质量概览（环形图带值率 + 构成柱状图，
 * FR5.1）、可溯源工艺参数表、缺陷标注表（含否定语境）。整块数据自治，
 * 只有 `failLoad` 来自父组件 —— 加载失败要显示在页头上那个覆盖四个页签的
 * 常驻 alert 上，不能只飘一条 toast。
 */
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import { apiAnalyzeDocuments, apiListDefects, apiListParameters, apiParameterQuality } from "@/api/domain";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import { CHART_TOOLTIP, useECharts, type EChartsCoreOption } from "@/composables/useECharts";
import { useAuthStore } from "@/stores/auth";
import type { DefectAnnotation, ParameterQuality, ProcessParameter } from "@/types/api";
import { clampPageOrNull, pageOffset } from "@/utils/paging";
import {
  AXIS_LABEL,
  AXIS_LINE_BOTTOM,
  CHART_BG,
  CHART_COLORS,
  CHART_SEMANTIC,
  CHART_TEXT_STYLE,
  GRID_HORIZONTAL,
  SPLIT_LINE,
  TITLE_COLOR,
  TRACK_COLOR,
} from "@/utils/chart-theme";

const props = defineProps<{
  /** 父组件 useLoadError().failLoad —— 失败要出现在页头常驻 alert 上 */
  failLoad: (error: unknown, fallback?: string) => void;
}>();

const auth = useAuthStore();
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");

function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

function pct(value: number | null): string {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

const EVIDENCE_KIND_LABELS: Record<string, string> = {
  observed: "文献观察到",
  suppressed: "否定语境",
};

// ---------------- 工艺参数抽取（FR5.1） ----------------

const quality = ref<ParameterQuality | null>(null);
const analyzing = ref(false);

/* ---- 抽取质量可视化：环形图（带值率）+ 柱状图（构成分布），数据全部来自 quality 接口 ---- */
const qualityRingRef = ref<HTMLElement | null>(null);
const qualityBarRef = ref<HTMLElement | null>(null);

const qualityRingOption = computed<EChartsCoreOption | null>(() => {
  const q = quality.value;
  if (q === null || q.total === 0 || q.with_value_rate === null) {
    return null;
  }
  const rate = Math.round(q.with_value_rate * 1000) / 10;
  return {
    color: CHART_COLORS,
    tooltip: { ...CHART_TOOLTIP, trigger: "item", formatter: "{b}：{c} 条（{d}%）" },
    series: [
      {
        type: "pie",
        radius: ["62%", "84%"],
        avoidLabelOverlap: false,
        itemStyle: { borderColor: CHART_BG, borderWidth: 2 },
        label: {
          show: true,
          position: "center",
          formatter: `${rate}%`,
          fontSize: 22,
          fontWeight: 600,
          color: TITLE_COLOR,
        },
        emphasis: { scale: false, label: { show: true } },
        labelLine: { show: false },
        data: [
          { value: q.with_value, name: "带取值", itemStyle: { color: CHART_COLORS[0] } },
          {
            value: Math.max(q.total - q.with_value, 0),
            name: "缺数值",
            itemStyle: { color: TRACK_COLOR },
          },
        ],
      },
    ],
  };
});

const qualityBarOption = computed<EChartsCoreOption | null>(() => {
  const q = quality.value;
  if (q === null || q.total === 0) {
    return null;
  }
  const withValue = q.with_value;
  const outliers = q.outliers;
  const lowConf = q.low_confidence;
  // 「其余」= 总数扣除三项标记后的剩余，保证四段之和等于总数（不编造独立数据）
  const rest = Math.max(q.total - withValue - outliers - lowConf, 0);
  return {
    grid: GRID_HORIZONTAL,
    tooltip: { ...CHART_TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: {
      type: "value",
      splitLine: SPLIT_LINE,
      axisLabel: AXIS_LABEL,
      axisLine: { show: false },
      axisTick: { show: false },
    },
    yAxis: {
      type: "category",
      data: ["低置信度", "越界可疑", "带取值", "其余标记"],
      axisLabel: { ...CHART_TEXT_STYLE, fontSize: 12 },
      axisLine: AXIS_LINE_BOTTOM,
      axisTick: { show: false },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 16,
        itemStyle: { borderRadius: [0, 4, 4, 0] },
        data: [
          { value: lowConf, itemStyle: { color: CHART_SEMANTIC.warn } },
          { value: outliers, itemStyle: { color: CHART_SEMANTIC.error } },
          { value: withValue, itemStyle: { color: CHART_COLORS[0] } },
          { value: rest, itemStyle: { color: CHART_COLORS[2] } },
        ],
      },
    ],
  };
});

useECharts(qualityRingRef, qualityRingOption, undefined, "环形图：参数带值率（有数值的参数占比）");
useECharts(qualityBarRef, qualityBarOption, undefined, "柱状图：各类工艺参数的出现次数构成");

const parameterQuery = reactive<{ canonical: string; outliers_only: boolean; min_confidence: number }>({
  canonical: "",
  outliers_only: false,
  min_confidence: 0,
});
const parameters = ref<ProcessParameter[]>([]);
const parametersLoading = ref(false);

/**
 * 分页状态（2026-12-09）。
 *
 * ## 为什么必须改服务端分页
 *
 * 改造前两个表各写死 `limit: 200`，而库里实测 **577 个参数 / 349 个缺陷** ——
 * 377 + 149 条数据在界面上**永远看不到**。
 *
 * 原记录（`docs/骨架屏收益实测.md`）说「那是前端渲染 400 行 DOM 造成的 300ms」，
 * 这句话只对了一半：慢是真的，但**更严重的是数据不可达**。
 * 只做前端分页（把 200 行切成每页 20）能让页面变快，仍然只能看到 200 条。
 * 所以 offset 必须由后端支持。
 */
const PAGE_SIZE = 20;
const parameterPage = ref(1);
const parameterTotal = ref(0);

const defectQuery = reactive<{ canonical: string; evidence_kind: string }>({ canonical: "", evidence_kind: "" });
const defects = ref<DefectAnnotation[]>([]);
const defectsLoading = ref(false);
const defectPage = ref(1);
const defectTotal = ref(0);

/**
 * 空态文案分两种（C3，2026-12-09 浏览器实测发现）。
 *
 * 改造前两张表的空态都写死成「请管理员先执行分析」。
 * 而带着筛选条件筛不出东西时，这句话会把用户指去找管理员 —— **错的动作**，
 * 因为他只要清空筛选就有数据。
 *
 * 判据用「筛选值是否非默认」，不用 `total === 0`：后者两张空态都成立，分不出来。
 */
const parameterFilterActive = computed<boolean>(
  () =>
    parameterQuery.canonical.trim() !== "" ||
    parameterQuery.outliers_only ||
    parameterQuery.min_confidence > 0,
);

const parameterEmptyText = computed<string>(() =>
  parameterFilterActive.value
    ? "没有符合条件的参数"
    : "还没有抽取到参数：请管理员先执行「分析全部文献」",
);

const defectFilterActive = computed<boolean>(
  () => defectQuery.canonical.trim() !== "" || defectQuery.evidence_kind !== "",
);

const defectEmptyText = computed<string>(() =>
  defectFilterActive.value
    ? "没有符合条件的缺陷标注"
    : "还没有缺陷标注数据",
);

async function loadQuality(): Promise<void> {
  try {
    quality.value = await apiParameterQuality();
  } catch (error) {
    props.failLoad(error, "加载抽取质量失败");
  }
}

async function loadParameters(): Promise<void> {
  parametersLoading.value = true;
  try {
    const paged = await apiListParameters({
      canonical: parameterQuery.canonical || undefined,
      outliers_only: parameterQuery.outliers_only,
      min_confidence: parameterQuery.min_confidence || undefined,
      offset: pageOffset(parameterPage.value, PAGE_SIZE),
      limit: PAGE_SIZE,
    });
    parameters.value = paged.items;
    parameterTotal.value = paged.total;
    // 删数据 / 换筛选后当前页可能已经越界 —— 自动退到最后一页，
    // 否则表格空白而分页器显示"第 30 / 3 页"，看起来像坏了。
    // 判定在 utils/paging.ts（有单测），这里只负责重拉。
    const back = clampPageOrNull(parameterPage.value, paged.total, PAGE_SIZE);
    if (back !== null) {
      parameterPage.value = back;
      await loadParameters();
    }
  } catch (error) {
    props.failLoad(error, "加载工艺参数失败");
  } finally {
    parametersLoading.value = false;
  }
}

/** 换筛选条件时回到第 1 页 —— 停在第 3 页会看到"筛完是空的"。 */
async function reloadParameters(): Promise<void> {
  parameterPage.value = 1;
  await loadParameters();
}

async function loadDefects(): Promise<void> {
  defectsLoading.value = true;
  try {
    const paged = await apiListDefects({
      canonical: defectQuery.canonical || undefined,
      evidence_kind: defectQuery.evidence_kind || undefined,
      offset: pageOffset(defectPage.value, PAGE_SIZE),
      limit: PAGE_SIZE,
    });
    defects.value = paged.items;
    defectTotal.value = paged.total;
    const back = clampPageOrNull(defectPage.value, paged.total, PAGE_SIZE);
    if (back !== null) {
      defectPage.value = back;
      await loadDefects();
    }
  } catch (error) {
    props.failLoad(error, "加载缺陷标注失败");
  } finally {
    defectsLoading.value = false;
  }
}

async function reloadDefects(): Promise<void> {
  defectPage.value = 1;
  await loadDefects();
}

async function runAnalyze(): Promise<void> {
  try {
    await ElMessageBox.confirm(
      "将对文献库全部文献执行领域分析（抽取工艺参数 + 标注缺陷），结果落库并留审计。继续？",
      "领域分析",
      { confirmButtonText: "开始分析", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }
  analyzing.value = true;
  try {
    const result = await apiAnalyzeDocuments([]);
    ElMessage.success(result.message);
    await Promise.all([loadQuality(), loadParameters(), loadDefects()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "领域分析失败"));
  } finally {
    analyzing.value = false;
  }
}


onMounted(async () => {
  // 拆前这三个请求由父组件的 Promise.all 一起发，仍是并发，顺序不变。
  await Promise.all([loadQuality(), loadParameters(), loadDefects()]);
});
</script>

<template>
        <el-card class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">抽取质量概览（人工抽检抓手）</span>
            <el-button v-if="isAdmin" type="primary" size="small" :loading="analyzing" @click="runAnalyze">
              分析全部文献
            </el-button>
          </div>
          <el-descriptions :column="5" border size="small">
            <el-descriptions-item label="参数总数">{{ quality?.total ?? "—" }}</el-descriptions-item>
            <el-descriptions-item label="带取值">{{ quality?.with_value ?? "—" }}</el-descriptions-item>
            <el-descriptions-item label="带值率">{{ pct(quality?.with_value_rate ?? null) }}</el-descriptions-item>
            <el-descriptions-item label="越界可疑值">{{ quality?.outliers ?? "—" }}</el-descriptions-item>
            <el-descriptions-item label="低置信度">{{ quality?.low_confidence ?? "—" }}</el-descriptions-item>
          </el-descriptions>

          <!-- 可视化：带值率环形图 + 参数构成柱状图；无数据时不出图 -->
          <div v-if="quality !== null && quality.total > 0" class="quality-charts">
            <div class="quality-charts__ring">
              <div ref="qualityRingRef" class="quality-chart" />
              <span class="quality-charts__caption">带值率</span>
            </div>
            <div ref="qualityBarRef" class="quality-chart quality-chart--bar" />
          </div>
          <p class="hint">{{ quality?.note }}</p>
        </el-card>

        <el-card class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">工艺参数（可溯源）</span>
            <el-input
              v-model="parameterQuery.canonical"
              placeholder="参数名，如：激光功率"
              clearable
              style="width: 180px"
              @change="reloadParameters"
            />
            <!-- `@change` 不能少（C3）：原先只有「查询」按钮能触发重载，
                 用户把置信度从 0 调到 0.8，表格纹丝不动，会以为这个控件是坏的 -->
            <el-input-number
              v-model="parameterQuery.min_confidence"
              aria-label="最低置信度"
              :min="0"
              :max="1"
              :step="0.1"
              style="width: 130px"
              @change="reloadParameters"
            />
            <el-checkbox v-model="parameterQuery.outliers_only" @change="reloadParameters">仅看越界值</el-checkbox>
            <el-button size="small" :loading="parametersLoading" @click="reloadParameters">查询</el-button>
          </div>
          <el-table v-loading="parametersLoading" :data="parameters" size="small" max-height="420">
            <el-table-column label="参数" width="130">
              <template #default="{ row }">{{ (row as ProcessParameter).canonical }}</template>
            </el-table-column>
            <el-table-column label="取值" width="150">
              <template #default="{ row }">{{ (row as ProcessParameter).display_value ?? (row as ProcessParameter).text_value ?? "—" }}</template>
            </el-table-column>
            <el-table-column label="限定词" width="110">
              <template #default="{ row }">{{ (row as ProcessParameter).qualifier ?? "—" }}</template>
            </el-table-column>
            <el-table-column label="材料" min-width="140">
              <template #default="{ row }">
                <el-tag v-for="m in (row as ProcessParameter).materials.slice(0, 3)" :key="m" size="small" style="margin-right: 4px">
                  {{ m }}
                </el-tag>
                <span v-if="(row as ProcessParameter).materials.length === 0">—</span>
              </template>
            </el-table-column>
            <el-table-column align="right" label="置信度" width="90">
              <template #default="{ row }">{{ (row as ProcessParameter).confidence.toFixed(2) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag :type="(row as ProcessParameter).outlier ? 'danger' : 'success'" size="small">
                  {{ (row as ProcessParameter).outlier ? "越界" : "正常" }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="原文依据" min-width="260">
              <template #default="{ row }">
                <span class="hint">{{ (row as ProcessParameter).sentence ?? "—" }}</span>
              </template>
            </el-table-column>
            <template #empty>
              <EmptyState
                compact
                :description="parameterEmptyText"
                :hint="parameterFilterActive ? '清空参数名、把置信度调回 0、取消「仅看越界值」' : '分析会抽取参数与取值，并保留来源片段'"
                :tone="parameterFilterActive ? 'search' : 'document'"
              />
            </template>
          </el-table>
          <!-- 服务端分页：库里 577 个参数，写死 limit=200 时 377 条不可达 -->
          <div class="pager-row">
            <span class="hint">共 {{ parameterTotal }} 条</span>
            <el-pagination
              v-model:current-page="parameterPage"
              :page-size="PAGE_SIZE"
              :total="parameterTotal"
              layout="prev, pager, next, jumper"
              size="small"
              background
              @current-change="loadParameters"
            />
          </div>
        </el-card>

        <el-card class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">缺陷标注（含否定语境）</span>
            <el-input
              v-model="defectQuery.canonical"
              placeholder="缺陷名，如：气孔"
              clearable
              style="width: 180px"
              @change="reloadDefects"
            />
            <el-select
              v-model="defectQuery.evidence_kind"
              aria-label="缺陷证据类型"
              placeholder="全部证据"
              clearable
              style="width: 150px"
              @change="reloadDefects"
            >
              <el-option
                v-for="(label, value) in EVIDENCE_KIND_LABELS"
                :key="value"
                :label="label"
                :value="value"
              />
            </el-select>
            <el-button size="small" :loading="defectsLoading" @click="reloadDefects">查询</el-button>
          </div>
          <el-table v-loading="defectsLoading" :data="defects" size="small" max-height="380">
            <el-table-column label="缺陷" width="140">
              <template #default="{ row }">{{ (row as DefectAnnotation).canonical }}</template>
            </el-table-column>
            <el-table-column label="类别" width="110">
              <template #default="{ row }">{{ (row as DefectAnnotation).category }}</template>
            </el-table-column>
            <el-table-column label="证据" width="120">
              <template #default="{ row }">
                <el-tag :type="(row as DefectAnnotation).negated ? 'info' : 'warning'" size="small">
                  {{ (row as DefectAnnotation).negated ? "否定语境" : EVIDENCE_KIND_LABELS[(row as DefectAnnotation).evidence_kind] ?? (row as DefectAnnotation).evidence_kind }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column align="right" label="置信度" width="90">
              <template #default="{ row }">{{ (row as DefectAnnotation).confidence.toFixed(2) }}</template>
            </el-table-column>
            <el-table-column label="原文依据" min-width="320">
              <template #default="{ row }">
                <span class="hint">{{ (row as DefectAnnotation).sentence ?? "—" }}</span>
              </template>
            </el-table-column>
            <template #empty>
              <EmptyState
                compact
                :description="defectEmptyText"
                :hint="defectFilterActive ? '清空缺陷名或把证据类型切回「全部」' : '标注会随文献分析一起产出'"
                :tone="defectFilterActive ? 'search' : 'document'"
              />
            </template>
          </el-table>
          <!-- 服务端分页：库里 349 条缺陷，写死 limit=200 时 149 条不可达 -->
          <div class="pager-row">
            <span class="hint">共 {{ defectTotal }} 条</span>
            <el-pagination
              v-model:current-page="defectPage"
              :page-size="PAGE_SIZE"
              :total="defectTotal"
              layout="prev, pager, next, jumper"
              size="small"
              background
              @current-change="loadDefects"
            />
          </div>
        </el-card>

</template>

<style scoped>
/* 公共原子样式：scoped 下子组件拿不到父组件的 data-v，必须各自复制一份；
   父组件 views/domain-view.css 里那份继续给页头 / 提示条用。 */
.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* 分页行：左边「共 N 条」，右边页码。
   不用 justify-content: space-between 以外的布局 —— 分页器宽度随总页数变化，
   居中或右对齐都会在页数少时看起来"浮在中间"。 */
/* 分页行：左边「共 N 条」，右边页码。
   
   间距用 14px 而不是 10px：`el-table` 在列宽总和超容器时会出**横向滚动条**（实测
   scrollWidth 1106 / clientWidth 1096），那条滚动条占掉底部 ~10px，
   分页器贴着 10px 就会被视觉压住 —— 截图看起来像「被裁切」，量几何却全在框内。
   加大到 14px 后滚动条与分页器之间有明确分隔。 */
.pager-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 14px;
  flex-wrap: wrap;
}

/* ---- 抽取质量可视化：左侧环形图 + 右侧柱状图 ---- */
.quality-charts {
  display: grid;
  grid-template-columns: 180px minmax(0, 1fr);
  gap: 24px;
  align-items: center;
  margin: 16px 0 4px;
  padding-top: 16px;
  border-top: 1px solid var(--scia-border-subtle);
}

.quality-charts__ring {
  position: relative;
  text-align: center;
}

.quality-charts__caption {
  display: block;
  margin-top: -6px;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.quality-chart {
  width: 100%;
  height: 160px;
}

/* 170 不是随意值，**不要"统一"成 160**（P2-⑯ 2026-11-25 实测确认）。
   左列是「160px 环形图 + 19.2px caption（margin-top:-6px 后净 13.2px）」= 173.2px，
   容器 `align-items: center`，所以右列要 170px 才能让两者**底部对齐**：
     实测 ring-wrap 底 580.6 / bar 底 579.0 —— 差 1.6px（不可辨）
   若改成 160：bar 底 569，比左侧短 11.6px，肉眼能看出左列"更长"，图表组歪掉。
   这类"看着不一致、其实是对齐补偿"的值，改之前必须先量底部坐标。 */
.quality-chart--bar {
  height: 170px;
}

@media (max-width: 768px) {
  .quality-charts {
    grid-template-columns: 1fr;
    gap: 8px;
  }
}
</style>
