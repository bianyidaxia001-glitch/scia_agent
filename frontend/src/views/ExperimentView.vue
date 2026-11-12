<script setup lang="ts">
/**
 * 实验对比辅助（菜单 #6）左栏：我的实验录入与列表。
 *
 * 右栏（文献同指标对比）由 B05 填充，这里只占位。
 */

import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import {
  apiAdviseExperiment,
  apiCompareExperiment,
  apiCreateExperiment,
  apiDeleteExperiment,
  apiListExperiments,
  apiUpdateExperiment,
  type AdviceResult,
  type CompareResult,
  type ExperimentPayload,
  type ExperimentRecord,
  type ExperimentStatus,
  type MetricItem,
} from "@/api/experiments";
import {
  compareVerdict,
  comparableMetricCount,
  conditionRows,
  formatCompareValue,
  formatDelta,
  formatMetric,
  isLowerBetter,
  statusBadge,
  STATUS_META,
} from "@/utils/experiment";

const records = ref<ExperimentRecord[]>([]);
const loading = ref(false);
const error = ref("");
const keyword = ref("");
const statusFilter = ref<ExperimentStatus | "">("");
const selectedId = ref<string | null>(null);

const dialogVisible = ref(false);
const saving = ref(false);
const editingId = ref<string | null>(null);

interface FormState {
  title: string;
  status: ExperimentStatus;
  conditions: { label: string; value: string }[];
  metrics: { name: string; value: string; unit: string }[];
  notes: string;
}

function emptyForm(): FormState {
  return {
    title: "",
    status: "planning",
    conditions: [{ label: "", value: "" }],
    metrics: [{ name: "", value: "", unit: "" }],
    notes: "",
  };
}

const form = ref<FormState>(emptyForm());

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  return records.value.filter((r) => {
    if (statusFilter.value && r.status !== statusFilter.value) {
      return false;
    }
    if (!kw) {
      return true;
    }
    const hay = [r.title, r.notes ?? "", ...Object.keys(r.conditions ?? {}), ...Object.values(r.conditions ?? {}).map(String)]
      .join(" ")
      .toLowerCase();
    return hay.includes(kw);
  });
});

const selectedRecord = computed(
  () => records.value.find((r) => r.id === selectedId.value) ?? null
);

/** 右栏对比结果。切换记录时清空，避免看到上一条的旧数据。 */
const compare = ref<CompareResult | null>(null);
const comparing = ref(false);
const compareError = ref("");

/** 指标名 → 单位，用于给对比值补单位（后端 rows 不带单位）。 */
const metricUnitMap = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {};
  for (const m of selectedRecord.value?.metrics ?? []) {
    const u = (m.unit ?? "").trim();
    if (u) {
      map[m.name] = u;
    }
  }
  return map;
});

function unitOf(metric: string): string {
  return metricUnitMap.value[metric] ?? "";
}

/** 有原文可核对的行——只有这些才展示引用片段。 */
const rowsWithQuotes = computed(() =>
  (compare.value?.rows ?? []).filter((r) => (r.literature?.length ?? 0) > 0)
);

/** 差距分析与建议。 */
const advice = ref<AdviceResult | null>(null);
const advising = ref(false);
const adviceError = ref("");

async function runAdvice() {
  const record = selectedRecord.value;
  if (!record) {
    return;
  }

  advising.value = true;
  adviceError.value = "";
  advice.value = null;

  try {
    const res = await apiAdviseExperiment(record.id);
    advice.value = res;
    // 后端把对比结果一并返回了，顺手同步到右栏，省一次请求
    if (res.compared) {
      compare.value = res.compared;
    }
  } catch (e: unknown) {
    adviceError.value = e instanceof Error ? e.message : "分析失败，请稍后重试";
  } finally {
    advising.value = false;
  }
}

/** 置信度 → 标签样式与中文。 */
function confidenceMeta(raw: string): { type: "success" | "warning" | "info"; label: string } {
  if (raw === "high") {
    return { type: "success", label: "把握较大" };
  }
  if (raw === "medium") {
    return { type: "warning", label: "需试验验证" };
  }
  return { type: "info", label: "仅供参考" };
}

async function runCompare() {
  const record = selectedRecord.value;
  if (!record) {
    return;
  }

  comparing.value = true;
  compareError.value = "";
  compare.value = null;

  try {
    compare.value = await apiCompareExperiment(record.id);
  } catch (e: unknown) {
    compareError.value = e instanceof Error ? e.message : "对比失败，请稍后重试";
  } finally {
    comparing.value = false;
  }
}

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const res = await apiListExperiments({ page: 1, page_size: 100 });
    records.value = res.items;
    if (!selectedId.value && res.items.length > 0) {
      selectedId.value = res.items[0].id;
    }
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "加载实验记录失败";
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  editingId.value = null;
  form.value = emptyForm();
  dialogVisible.value = true;
}

function openEdit(record: ExperimentRecord) {
  editingId.value = record.id;
  form.value = {
    title: record.title,
    status: record.status,
    conditions:
      Object.keys(record.conditions ?? {}).length > 0
        ? Object.entries(record.conditions).map(([label, v]) => ({
            label,
            value: typeof v === "object" ? JSON.stringify(v) : String(v ?? ""),
          }))
        : [{ label: "", value: "" }],
    metrics:
      record.metrics.length > 0
        ? record.metrics.map((m) => ({
            name: m.name,
            value: String(m.value ?? ""),
            unit: m.unit ?? "",
          }))
        : [{ name: "", value: "", unit: "" }],
    notes: record.notes ?? "",
  };
  dialogVisible.value = true;
}

function addCondition() {
  form.value.conditions.push({ label: "", value: "" });
}

function removeCondition(i: number) {
  form.value.conditions.splice(i, 1);
  if (form.value.conditions.length === 0) {
    addCondition();
  }
}

function addMetric() {
  form.value.metrics.push({ name: "", value: "", unit: "" });
}

function removeMetric(i: number) {
  form.value.metrics.splice(i, 1);
  if (form.value.metrics.length === 0) {
    addMetric();
  }
}

/** 数值能转成数字就转，转不了保留原文（后端 metrics_key 会跳过非数值）。 */
function toMetricValue(raw: string): number | string {
  const t = raw.trim();
  if (t === "") {
    return "";
  }
  const n = Number(t);
  return Number.isFinite(n) ? n : t;
}

function buildPayload(): ExperimentPayload {
  const conditions: Record<string, unknown> = {};
  for (const row of form.value.conditions) {
    const k = row.label.trim();
    if (k) {
      conditions[k] = row.value.trim();
    }
  }

  const metrics: MetricItem[] = form.value.metrics
    .filter((m) => m.name.trim())
    .map((m) => ({
      name: m.name.trim(),
      value: toMetricValue(m.value),
      unit: m.unit.trim() || null,
    }));

  return {
    title: form.value.title.trim(),
    status: form.value.status,
    conditions,
    metrics,
    notes: form.value.notes.trim() || null,
  };
}

async function handleSave() {
  if (!form.value.title.trim()) {
    ElMessage.warning("请先填写实验标题");
    return;
  }

  saving.value = true;
  try {
    const payload = buildPayload();
    if (editingId.value) {
      const updated = await apiUpdateExperiment(editingId.value, payload);
      const i = records.value.findIndex((r) => r.id === updated.id);
      if (i >= 0) {
        records.value[i] = updated;
      }
      ElMessage.success("已保存修改");
    } else {
      const created = await apiCreateExperiment(payload);
      records.value.unshift(created);
      selectedId.value = created.id;
      ElMessage.success("已新增实验记录");
    }
    dialogVisible.value = false;
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : "保存失败");
  } finally {
    saving.value = false;
  }
}

async function handleDelete(record: ExperimentRecord) {
  try {
    await ElMessageBox.confirm(
      `删除后不可恢复，确认删除「${record.title}」？`,
      "删除实验记录",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }

  try {
    await apiDeleteExperiment(record.id);
    records.value = records.value.filter((r) => r.id !== record.id);
    if (selectedId.value === record.id) {
      selectedId.value = records.value[0]?.id ?? null;
    }
    ElMessage.success("已删除");
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : "删除失败");
  }
}

function selectRecord(id: string) {
  if (selectedId.value !== id) {
    // 换记录必须清掉旧结果，否则会混着上一条的数据
    compare.value = null;
    compareError.value = "";
    advice.value = null;
    adviceError.value = "";
  }
  selectedId.value = id;
}

/** 空态里的「清除筛选」：把搜索词和状态都清掉。 */
function clearFilters() {
  keyword.value = "";
  statusFilter.value = "";
}

onMounted(load);
</script>

<template>
  <div class="exp-view">
    <header class="exp-view__head">
      <div>
        <h2 class="exp-view__title">实验对比辅助</h2>
        <p class="exp-view__desc">
          左边录入自己的实验数据，右边列出文献里同一指标的数值，下面给出差距分析。
        </p>
      </div>
      <el-button type="primary" @click="openCreate">新增实验</el-button>
    </header>

    <div class="exp-view__body">
      <!-- 左栏：我的实验 -->
      <section class="panel">
        <div class="panel__head">
          <h3 class="panel__title">我的实验记录</h3>
          <span class="panel__count">{{ filtered.length }} / {{ records.length }}</span>
        </div>

        <div class="panel__filters">
          <el-input v-model="keyword" placeholder="搜索标题、备注、条件" clearable size="small" />
          <el-select v-model="statusFilter" placeholder="全部状态" clearable size="small" style="width: 132px">
            <el-option v-for="s in STATUS_META" :key="s.value" :label="s.label" :value="s.value" />
          </el-select>
        </div>

        <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

        <div v-if="loading" class="panel__hint">正在加载…</div>

        <el-empty
          v-else-if="records.length === 0"
          description="还没有实验记录，点右上角「新增实验」录入第一条"
          :image-size="72"
        />

        <el-empty
          v-else-if="filtered.length === 0"
          description="没有符合筛选条件的记录"
          :image-size="72"
        >
          <el-button size="small" @click="clearFilters">清除筛选条件</el-button>
        </el-empty>

        <ul v-else class="rec-list">
          <li
            v-for="r in filtered"
            :key="r.id"
            class="rec"
            :class="{ 'is-active': r.id === selectedId }"
            @click="selectRecord(r.id)"
          >
            <div class="rec__top">
              <span class="rec__title">{{ r.title }}</span>
              <el-tag :type="statusBadge(r.status).type" size="small" effect="plain">
                {{ statusBadge(r.status).label }}
              </el-tag>
            </div>

            <div class="rec__meta">
              <span>{{ r.metrics.length }} 项指标</span>
              <span v-if="comparableMetricCount(r) < r.metrics.length" class="rec__warn">
                （{{ comparableMetricCount(r) }} 项可对比）
              </span>
              <span>{{ new Date(r.created_at).toLocaleDateString("zh-CN") }}</span>
            </div>

            <div v-if="r.metrics.length" class="rec__metrics">
              <span v-for="(m, i) in r.metrics.slice(0, 4)" :key="i" class="rec__metric">
                {{ formatMetric(m) }}
              </span>
            </div>

            <div v-if="conditionRows(r.conditions).length" class="rec__conds">
              <span v-for="c in conditionRows(r.conditions).slice(0, 3)" :key="c.label" class="rec__cond">
                {{ c.label }}：{{ c.value }}
              </span>
            </div>

            <div class="rec__actions">
              <el-button link type="primary" size="small" @click.stop="openEdit(r)">编辑</el-button>
              <el-button link type="danger" size="small" @click.stop="handleDelete(r)">删除</el-button>
            </div>
          </li>
        </ul>
      </section>

      <!-- 右栏：文献对比（B05） -->
      <section class="panel panel--right">
        <div class="panel__head">
          <h3 class="panel__title">文献同指标对比</h3>
          <el-button
            v-if="selectedRecord"
            type="primary"
            size="small"
            :loading="comparing"
            @click="runCompare"
          >
            {{ compare ? "重新对比" : "开始对比" }}
          </el-button>
        </div>

        <div v-if="!selectedRecord" class="panel__hint">
          在左边选一条实验记录，这里会列出文献里的同指标数值。
        </div>

        <div v-else-if="!compare && !comparing" class="compare-wait">
          <p class="compare-wait__title">{{ selectedRecord.title }}</p>
          <p class="compare-wait__hint">
            已选 {{ selectedRecord.metrics.length }} 项指标，
            其中 {{ comparableMetricCount(selectedRecord) }} 项可与文献数值对比。
          </p>
          <el-button type="primary" plain :disabled="comparableMetricCount(selectedRecord) === 0" @click="runCompare">
            扫描文献并对比
          </el-button>
          <p v-if="comparableMetricCount(selectedRecord) === 0" class="compare-wait__hint">
            这条记录没有数值指标（都是文本），无法与文献做数值对比。
          </p>
        </div>

        <div v-else-if="comparing" class="panel__hint">正在扫描文献分块并抽取数值…</div>

        <el-alert v-else-if="compareError" :title="compareError" type="error" :closable="false" show-icon />

        <div v-else-if="compare" class="compare">
          <!-- 对比表 -->
          <el-table v-if="compare.rows.length" :data="compare.rows" size="small" border>
            <el-table-column prop="metric" label="指标" width="104" />

            <el-table-column label="我的值" width="104">
              <template #default="{ row }">
                <span :class="{ 'cell--missing': formatCompareValue(row.mine, unitOf(row.metric)).missing }">
                  {{ formatCompareValue(row.mine, unitOf(row.metric)).text }}
                </span>
              </template>
            </el-table-column>

            <el-table-column label="文献最高" width="104">
              <template #default="{ row }">
                <span :class="{ 'cell--missing': formatCompareValue(row.literature_best, unitOf(row.metric)).missing }">
                  {{ formatCompareValue(row.literature_best, unitOf(row.metric)).text }}
                </span>
              </template>
            </el-table-column>

            <el-table-column label="差值" width="110">
              <template #default="{ row }">
                <span v-if="row.delta === null" class="cell--missing">—</span>
                <span
                  v-else
                  :class="{
                    'cell--better': compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === 'better',
                    'cell--worse': compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === 'worse',
                  }"
                >
                  {{ formatDelta(row.delta, unitOf(row.metric)) }}
                </span>
              </template>
            </el-table-column>

            <el-table-column label="结论" width="88">
              <template #default="{ row }">
                <el-tag
                  v-if="compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) !== 'unknown'"
                  :type="compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === 'better'
                    ? 'success'
                    : compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === 'worse'
                      ? 'danger'
                      : 'info'"
                  size="small"
                  effect="plain"
                >
                  {{ compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === "better"
                    ? "优于"
                    : compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === "worse"
                      ? "落后"
                      : "持平" }}
                </el-tag>
                <span v-else class="cell--missing">无数据</span>
              </template>
            </el-table-column>
          </el-table>

          <!-- 原文出处 -->
          <div v-if="rowsWithQuotes.length" class="quotes">
            <p class="quotes__title">文献原文（可核对）</p>
            <div v-for="q in rowsWithQuotes" :key="q.metric" class="quote">
              <div class="quote__head">
                <strong>{{ q.metric }}</strong>
                <span class="quote__value">{{ q.literature[0].value }} {{ q.literature[0].unit }}</span>
              </div>
              <p class="quote__text">“{{ q.literature[0].quote }}”</p>
            </div>
          </div>

          <!-- 参与对比的文献 -->
          <div v-if="compare.documents.length" class="docs">
            <p class="quotes__title">参与对比的文献（{{ compare.documents.length }} 篇）</p>
            <ul class="docs__list">
              <li v-for="d in compare.documents" :key="d.id" class="docs__item">
                {{ d.title }}<span v-if="d.year">（{{ d.year }}）</span>
                <span class="docs__hits">命中 {{ d.metric_hits }} 条</span>
              </li>
            </ul>
          </div>

          <!-- 提示：抽不到要如实说明，不能默默显示空表 -->
          <el-alert
            v-for="(n, i) in compare.notes"
            :key="i"
            :title="n"
            type="info"
            :closable="false"
            show-icon
            class="note"
          />
        </div>
      </section>
    </div>

    <!-- 底部：差距分析与建议（B06） -->
    <section v-if="selectedRecord" class="panel advice-panel">
      <div class="panel__head">
        <h3 class="panel__title">差距分析与调整建议</h3>
        <el-button
          type="primary"
          size="small"
          :loading="advising"
          :disabled="comparableMetricCount(selectedRecord) === 0"
          @click="runAdvice"
        >
          {{ advice ? "重新分析" : "生成分析" }}
        </el-button>
      </div>

      <div v-if="advising" class="panel__hint">正在对比文献并生成分析，约需 20–60 秒…</div>

      <el-alert v-else-if="adviceError" :title="adviceError" type="error" :closable="false" show-icon />

      <div v-else-if="advice" class="advice">
        <!-- 无可比数据：如实说明，不硬给建议 -->
        <el-alert
          v-if="advice.skipped"
          :title="advice.summary"
          type="info"
          :closable="false"
          show-icon
        />

        <template v-else>
          <p class="advice__summary">{{ advice.summary }}</p>

          <div v-for="item in advice.items" :key="item.metric" class="advice-item">
            <div class="advice-item__head">
              <strong class="advice-item__metric">{{ item.metric }}</strong>
              <el-tag :type="confidenceMeta(item.confidence).type" size="small" effect="plain">
                {{ confidenceMeta(item.confidence).label }}
              </el-tag>
            </div>
            <p class="advice-item__row">
              <span class="advice-item__label">差距</span>
              <span class="advice-item__text">{{ item.gap_analysis }}</span>
            </p>
            <p class="advice-item__row">
              <span class="advice-item__label">建议</span>
              <span class="advice-item__text">{{ item.suggestion }}</span>
            </p>
          </div>

          <p v-if="advice.items.length === 0" class="panel__hint">
            模型没有给出可用建议，请参考右栏对比数据自行判断。
          </p>
        </template>

        <!-- 提示必须始终可见，不能藏在折叠里 -->
        <ul class="caveats">
          <li v-for="(c, i) in advice.caveats" :key="i">{{ c }}</li>
        </ul>
      </div>

      <p v-else class="panel__hint">
        点「生成分析」会根据右栏的文献对比结果，逐个指标说明差距并给出参数调整方向。
      </p>
    </section>

    <!-- 新增 / 编辑 -->
    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? '编辑实验记录' : '新增实验记录'"
      width="680px"
      :close-on-click-modal="false"
    >
      <el-form label-width="88px" label-position="left">
        <el-form-item label="实验标题" required>
          <el-input v-model="form.title" placeholder="例如：激光功率 200W 扫描速度 800mm/s 成形试验" />
        </el-form-item>

        <el-form-item label="状态">
          <el-select v-model="form.status" style="width: 100%">
            <el-option v-for="s in STATUS_META" :key="s.value" :label="s.label" :value="s.value" />
          </el-select>
        </el-form-item>

        <el-form-item label="工艺条件">
          <div class="rows">
            <div v-for="(c, i) in form.conditions" :key="i" class="row">
              <el-input v-model="c.label" placeholder="名称，如 激光功率" style="width: 180px" />
              <el-input v-model="c.value" placeholder="值，如 200 W" />
              <el-button link type="danger" @click="removeCondition(i)">删除</el-button>
            </div>
            <el-button link type="primary" @click="addCondition">+ 添加条件</el-button>
          </div>
        </el-form-item>

        <el-form-item label="指标">
          <div class="rows">
            <div v-for="(m, i) in form.metrics" :key="i" class="row">
              <el-input v-model="m.name" placeholder="指标名，如 致密度" style="width: 180px" />
              <el-input v-model="m.value" placeholder="数值，如 99.2" />
              <el-input v-model="m.unit" placeholder="单位，如 %" style="width: 96px" />
              <el-button link type="danger" @click="removeMetric(i)">删除</el-button>
            </div>
            <el-button link type="primary" @click="addMetric">+ 添加指标</el-button>
            <p class="rows__hint">
              数值填成数字才能与文献对比；填「未测」这类文本会保留展示但不参与对比。
            </p>
          </div>
        </el-form-item>

        <el-form-item label="备注">
          <el-input v-model="form.notes" type="textarea" :rows="3" placeholder="可选" />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSave">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.exp-view {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 24px;
}

.exp-view__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.exp-view__title {
  margin: 0 0 6px;
  font-size: 20px;
  font-weight: 600;
  color: #1f2430;
}

.exp-view__desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: #6b7280;
}

/* ---- 双栏 ---- */

.exp-view__body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border: 1px solid #e3e6ec;
  border-radius: 10px;
  background: #fff;
  min-width: 0;
}

.panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.panel__title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #1f2430;
}

.panel__count {
  font-size: 12px;
  color: #9aa1b0;
}

.panel__filters {
  display: flex;
  gap: 8px;
}

.panel__hint {
  font-size: 13px;
  color: #8a91a3;
}

/* ---- 记录列表 ---- */

.rec-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.rec {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border: 1px solid #e8ebf1;
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.2s;
}

.rec:hover {
  border-color: #c9d4e8;
}

.rec.is-active {
  border-color: var(--scia-primary, #2563eb);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.1);
}

.rec__top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.rec__title {
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.5;
  color: #1f2430;
}

.rec__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: #8a91a3;
}

.rec__warn {
  color: #d97706;
}

.rec__metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.rec__metric {
  padding: 1px 8px;
  border-radius: 4px;
  background: #f4f6fa;
  font-size: 12px;
  color: #5a6273;
}

.rec__conds {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.rec__cond {
  font-size: 12px;
  color: #8a91a3;
}

.rec__actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
}

/* ---- 右栏占位 ---- */

.compare-wait {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.compare-wait__title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: #1f2430;
}

.compare-wait__hint {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.7;
  color: #8a91a3;
}

/* ---- 对比结果 ---- */

.compare {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.cell--missing {
  color: #a6adbb;
}

.cell--better {
  color: #0d9488;
  font-weight: 600;
}

.cell--worse {
  color: #d97706;
  font-weight: 600;
}

.quotes__title {
  margin: 0 0 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: #3f4756;
}

.quote {
  padding: 10px 12px;
  margin-bottom: 8px;
  border-left: 3px solid #dbeafe;
  border-radius: 0 6px 6px 0;
  background: #f8fafc;
}

.quote__head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 4px;
  font-size: 12.5px;
  color: #3f4756;
}

.quote__value {
  color: var(--scia-primary, #2563eb);
  font-weight: 600;
}

.quote__text {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.7;
  color: #5a6273;
  word-break: break-word;
}

.docs__list {
  margin: 0;
  padding-left: 18px;
}

.docs__item {
  font-size: 12.5px;
  line-height: 1.9;
  color: #5a6273;
}

.docs__hits {
  margin-left: 8px;
  color: #9aa1b0;
}

.note {
  margin-top: 2px;
}

/* ---- 差距分析与建议 ---- */

.advice-panel {
  min-width: 0;
}

.advice {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.advice__summary {
  margin: 0;
  padding: 10px 12px;
  border-radius: 6px;
  background: #f4f7fd;
  font-size: 13px;
  line-height: 1.7;
  color: #3f4756;
}

.advice-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px;
  border: 1px solid #e8ebf1;
  border-radius: 8px;
}

.advice-item__head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.advice-item__metric {
  font-size: 13.5px;
  color: #1f2430;
}

.advice-item__row {
  display: flex;
  gap: 10px;
  margin: 0;
  font-size: 12.5px;
  line-height: 1.75;
}

.advice-item__label {
  flex: none;
  width: 32px;
  color: #9aa1b0;
}

.advice-item__text {
  flex: 1;
  color: #5a6273;
}

.caveats {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.9;
  color: #8a91a3;
}

/* ---- 弹窗内动态行 ---- */

.rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}

.row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.rows__hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: #9aa1b0;
}

@media (max-width: 1100px) {
  .exp-view__body {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 640px) {
  .exp-view {
    padding: 16px;
  }

  .exp-view__head {
    flex-direction: column;
  }

  .row {
    flex-wrap: wrap;
  }
}
</style>
