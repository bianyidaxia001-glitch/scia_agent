<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import { ApiRequestError } from "@/api/http";
import {
  apiCreateKeywordGroup,
  apiDeleteKeywordGroup,
  apiImportHits,
  apiListKeywordGroups,
  apiListRunHits,
  apiListRuns,
  apiListSources,
  apiAutoImportStatus,
  apiRunKeywordGroup,
  apiTestSource,
  apiUpdateKeywordGroup,
} from "@/api/search";
import { useAuthStore } from "@/stores/auth";
import type {
  AutoImportStatus,
  KeywordGroup,
  KeywordGroupPayload,
  SearchHit,
  SearchRun,
  SourceInfo,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";
const auth = useAuthStore();

const sources = ref<SourceInfo[]>([]);

/* ---------------- A-1 自动入库状态（只读） ---------------- */
const autoImport = ref<AutoImportStatus | null>(null);

async function loadAutoImport(): Promise<void> {
  try {
    autoImport.value = await apiAutoImportStatus();
  } catch {
    // 状态是辅助信息，取不到不影响主流程，静默降级
    autoImport.value = null;
  }
}
const enabledSources = computed(() => sources.value.filter((item) => item.enabled));
const sourceLabels = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {};
  for (const item of sources.value) {
    map[item.name] = item.label;
  }
  return map;
});
const testState = reactive<Record<string, { loading: boolean; ok: boolean; message: string }>>({});

const groups = ref<KeywordGroup[]>([]);
const groupTotal = ref(0);
const groupLoading = ref(false);
const groupQuery = reactive<{ q: string; mine: boolean; page: number; page_size: number }>({
  q: "",
  mine: false,
  page: 1,
  page_size: 10,
});

const runs = ref<SearchRun[]>([]);
const runTotal = ref(0);
const runLoading = ref(false);
const runQuery = reactive<{ source: string; page: number; page_size: number }>({
  source: "",
  page: 1,
  page_size: 10,
});

const hits = ref<SearchHit[]>([]);
const hitTotal = ref(0);
const hitLoading = ref(false);
const hitQuery = reactive<{ min_score: number | undefined; only_new: boolean }>({
  min_score: undefined,
  only_new: false,
});
const currentRun = ref<SearchRun | null>(null);
const selectedHits = ref<SearchHit[]>([]);

const submitting = ref(false);
const formDialog = reactive<{ visible: boolean; editing: KeywordGroup | null }>({
  visible: false,
  editing: null,
});
const form = reactive<KeywordGroupPayload>({
  name: "",
  description: "",
  keywords: [],
  synonyms: [],
  boolean_logic: "AND",
  authors: [],
  venues: [],
  year_from: null,
  year_to: null,
  sources: [],
  schedule: "manual",
  is_shared: false,
  enabled: true,
});

async function loadSources(): Promise<void> {
  try {
    sources.value = await apiListSources();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载检索源失败");
  }
}

async function loadGroups(): Promise<void> {
  groupLoading.value = true;
  try {
    const page = await apiListKeywordGroups(groupQuery);
    groups.value = page.items;
    groupTotal.value = page.total;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载关键词组失败");
  } finally {
    groupLoading.value = false;
  }
}

async function loadRuns(): Promise<void> {
  runLoading.value = true;
  try {
    const page = await apiListRuns({
      source: runQuery.source,
      page: runQuery.page,
      page_size: runQuery.page_size,
    });
    runs.value = page.items;
    runTotal.value = page.total;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载检索日志失败");
  } finally {
    runLoading.value = false;
  }
}

async function loadHits(): Promise<void> {
  if (currentRun.value === null) {
    hits.value = [];
    hitTotal.value = 0;
    return;
  }
  hitLoading.value = true;
  try {
    const page = await apiListRunHits(currentRun.value.id, {
      min_score: hitQuery.min_score ?? undefined,
      only_new: hitQuery.only_new,
      page: 1,
      page_size: 20,
    });
    hits.value = page.items;
    hitTotal.value = page.total;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载命中记录失败");
  } finally {
    hitLoading.value = false;
  }
}

function selectRun(run: SearchRun): void {
  currentRun.value = run;
  selectedHits.value = [];
  void loadHits();
}

async function testSource(info: SourceInfo): Promise<void> {
  testState[info.name] = { loading: true, ok: false, message: "测试中…" };
  try {
    const result = await apiTestSource(info.name);
    testState[info.name] = { loading: false, ok: result.ok, message: result.message };
  } catch (error) {
    const message = error instanceof ApiRequestError ? error.message : "测试失败";
    testState[info.name] = { loading: false, ok: false, message };
  }
}

function openCreate(): void {
  // 现在整个复选框组都渲染 sources 了，列表没加载全时「空」会很明显，
  // 与其让用户对着一片空白勾选，不如明确告知。
  if (sources.value.length === 0) {
    ElMessage.warning("检索源列表尚未加载，请稍后重试");
    return;
  }
  formDialog.editing = null;
  Object.assign(form, {
    name: "",
    description: "",
    keywords: [],
    synonyms: [],
    boolean_logic: "AND",
    authors: [],
    venues: [],
    year_from: null,
    year_to: null,
    sources: enabledSources.value.map((item) => item.name),
    schedule: "manual",
    is_shared: false,
    enabled: true,
  });
  formDialog.visible = true;
}

function openEdit(group: KeywordGroup): void {
  formDialog.editing = group;
  Object.assign(form, {
    name: group.name,
    description: group.description ?? "",
    keywords: [...group.keywords],
    synonyms: group.synonyms.map((items) => [...items]),
    boolean_logic: group.boolean_logic,
    authors: [...group.authors],
    venues: [...group.venues],
    year_from: group.year_from,
    year_to: group.year_to,
    sources: [...group.sources],
    schedule: group.schedule,
    is_shared: group.is_shared,
    enabled: group.enabled,
  });
  formDialog.visible = true;
}

function addSynonymGroup(): void {
  if (form.synonyms.length < 10) {
    form.synonyms.push([]);
  }
}

function removeSynonymGroup(index: number): void {
  form.synonyms.splice(index, 1);
}

async function submitForm(): Promise<void> {
  if (form.name.trim() === "") {
    ElMessage.warning("请填写关键词组名称");
    return;
  }
  if (form.keywords.length === 0) {
    ElMessage.warning("请至少填写一个关键词");
    return;
  }
  if (form.sources.length === 0) {
    ElMessage.warning("请至少选择一个检索源");
    return;
  }
  // 灰显的未授权源可能残留在旧数据里（历史关键词组曾选过，或后端未来放开）。
  // 整体赋值而不是 splice：Object.assign 在 openCreate/openEdit 里换过一次数组引用，
  // 再原地 splice 容易在不同 Vue 版本下出现「视图没更新」的错觉。
  const activeNames = new Set(enabledSources.value.map((item) => item.name));
  form.sources = form.sources.filter((name) => activeNames.has(name));
  if (form.sources.length === 0) {
    ElMessage.warning("请至少选择一个可用的检索源");
    return;
  }

  submitting.value = true;
  try {
    if (formDialog.editing === null) {
      await apiCreateKeywordGroup(form);
      ElMessage.success("关键词组已创建");
    } else {
      await apiUpdateKeywordGroup(formDialog.editing.id, form);
      ElMessage.success("关键词组已更新");
    }
    formDialog.visible = false;
    void loadGroups();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败");
  } finally {
    submitting.value = false;
  }
}

async function toggleEnabled(group: KeywordGroup): Promise<void> {
  try {
    await apiUpdateKeywordGroup(group.id, { enabled: !group.enabled });
    ElMessage.success(group.enabled ? "已停用" : "已启用");
    void loadGroups();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "操作失败");
  }
}

async function removeGroup(group: KeywordGroup): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除关键词组「${group.name}」？其检索日志与命中记录将一并删除。`,
      "删除确认",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteKeywordGroup(group.id);
    ElMessage.success("已删除");
    void loadGroups();
    void loadRuns();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

async function runGroup(group: KeywordGroup): Promise<void> {
  const loading = ElMessage({ message: `正在检索「${group.name}」…`, duration: 0 });
  try {
    const result = await apiRunKeywordGroup(group.id);
    loading.close();
    const completeness = Object.entries(result.aggregate_completeness)
      .map(([key, value]) => `${key} ${Math.round(value * 100)}%`)
      .join("，");
    ElMessage.success(`${result.message}${completeness ? "；字段完整率：" + completeness : ""}`);
    await loadRuns();
    if (result.runs.length > 0) {
      selectRun(result.runs[0]);
    }
  } catch (error) {
    loading.close();
    ElMessage.error(error instanceof ApiRequestError ? error.message : "检索失败");
  }
}

async function importSelected(): Promise<void> {
  if (selectedHits.value.length === 0) {
    ElMessage.warning("请先勾选要导入的命中记录");
    return;
  }
  try {
    const result = await apiImportHits(
      selectedHits.value.map((item) => item.id),
      currentRun.value?.group_name ? [currentRun.value.group_name] : [],
    );
    ElMessage.success(result.message);
    selectedHits.value = [];
    void loadHits();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导入失败");
  }
}

function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function filterLabel(applied: Record<string, boolean>): string {
  const labels: Record<string, string> = {
    keywords: "关键词",
    booleans: "布尔",
    authors: "作者",
    venues: "期刊",
    year_range: "年份",
  };
  return Object.entries(labels)
    .map(([key, label]) => `${applied[key] ? "✓" : "✗"}${label}`)
    .join(" ");
}

onMounted(() => {
  // 四路并发；自动入库状态是辅助信息，不参与首屏等待
  void Promise.all([loadSources(), loadGroups(), loadRuns()]);
  void loadAutoImport();
});
</script>

<template>
  <div>
    <!-- A-1 自动入库状态：只读展示，开关由服务端环境变量控制 -->
    <div v-if="autoImport" class="auto-import">
      <span class="auto-import__dot" :class="autoImport.enabled ? 'is-on' : 'is-off'" />
      <span class="auto-import__title">命中自动入库</span>
      <span class="auto-import__state">{{ autoImport.enabled ? "已开启" : "未开启" }}</span>
      <span class="auto-import__sep" aria-hidden="true" />
      <span class="auto-import__item">阈值 {{ autoImport.min_score }}</span>
      <span class="auto-import__item">单次上限 {{ autoImport.max_hits }}</span>
      <span class="auto-import__item">
        待入库 {{ autoImport.pending }} 条（达标 {{ autoImport.eligible }}）
      </span>
      <span v-if="autoImport.last_at" class="auto-import__item">
        上次自动入库 {{ autoImport.last_imported ?? 0 }} 篇 · {{ formatDateTime(autoImport.last_at) }}
      </span>
      <span v-else class="auto-import__item">尚无自动入库记录</span>
    </div>

    <el-card class="page-card">
      <p class="page-desc">
        仅接入官方开放接口（Crossref / Semantic Scholar / arXiv / PubMed）。需机构授权的源不会提供任何抓取方式。
      </p>
      <el-table :data="sources" size="small">
        <el-table-column prop="label" label="检索源" width="150" />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag v-if="(row as SourceInfo).enabled" type="success" size="small">可用</el-tag>
            <el-tag v-else type="info" size="small">需授权</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="能力" min-width="220">
          <template #default="{ row }">
            <span class="hint">
              {{ filterLabel((row as SourceInfo).capabilities as unknown as Record<string, boolean>) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="240">
          <template #default="{ row }">{{ (row as SourceInfo).notes }}</template>
        </el-table-column>
        <el-table-column label="连接测试" min-width="260">
          <template #default="{ row }">
            <template v-if="(row as SourceInfo).enabled">
              <el-button
                size="small"
                :loading="testState[(row as SourceInfo).name]?.loading"
                @click="testSource(row as SourceInfo)"
              >
                测试
              </el-button>
              <span v-if="testState[(row as SourceInfo).name]" class="test-result">
                <el-tag
                  :type="testState[(row as SourceInfo).name].ok ? 'success' : 'danger'"
                  size="small"
                >
                  {{ testState[(row as SourceInfo).name].ok ? "正常" : "失败" }}
                </el-tag>
                {{ testState[(row as SourceInfo).name].message }}
              </span>
            </template>
            <span v-else class="hint">未授权，不提供采集</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card class="page-card">
      <div class="toolbar" style="margin-bottom: 12px">
        <span class="card-title">关键词组</span>
        <el-input
          v-model="groupQuery.q"
          placeholder="按名称搜索"
          style="width: 200px"
          clearable
          @keyup.enter="loadGroups"
        />
        <el-checkbox v-model="groupQuery.mine" @change="loadGroups">仅看我的</el-checkbox>
        <el-button size="small" :loading="groupLoading" @click="loadGroups">刷新</el-button>
        <el-button type="primary" size="small" @click="openCreate">新建关键词组</el-button>
      </div>

      <el-table v-loading="groupLoading" :data="groups">
        <el-table-column label="名称" min-width="160">
          <template #default="{ row }">
            <div>{{ (row as KeywordGroup).name }}</div>
            <div class="hint">
              {{ (row as KeywordGroup).owner_display_name ?? "—" }}
              <el-tag v-if="(row as KeywordGroup).is_shared" size="small" type="warning">共享</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="查询表达式" min-width="240">
          <template #default="{ row }">
            <span class="mono">{{ (row as KeywordGroup).query_preview }}</span>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="150">
          <template #default="{ row }">
            {{ (row as KeywordGroup).sources.map((s) => sourceLabels[s] ?? s).join("、") }}
          </template>
        </el-table-column>
        <el-table-column label="频率" width="80">
          <template #default="{ row }">
            {{
              (row as KeywordGroup).schedule === "daily"
                ? "每日"
                : (row as KeywordGroup).schedule === "weekly"
                  ? "每周"
                  : "手动"
            }}
          </template>
        </el-table-column>
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <el-tag :type="(row as KeywordGroup).enabled ? 'success' : 'info'" size="small">
              {{ (row as KeywordGroup).enabled ? "启用" : "停用" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="上次检索" width="160">
          <template #default="{ row }">{{ formatDateTime((row as KeywordGroup).last_run_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="runGroup(row as KeywordGroup)">立即检索</el-button>
            <el-button link type="primary" @click="openEdit(row as KeywordGroup)">编辑</el-button>
            <el-button link type="info" @click="toggleEnabled(row as KeywordGroup)">
              {{ (row as KeywordGroup).enabled ? "停用" : "启用" }}
            </el-button>
            <el-button link type="danger" @click="removeGroup(row as KeywordGroup)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="还没有关键词组，点击「新建关键词组」开始" /></template>
      </el-table>

      <div class="pagination">
        <el-pagination
          v-model:current-page="groupQuery.page"
          :page-size="groupQuery.page_size"
          :total="groupTotal"
          layout="total, prev, pager, next"
          background
          @current-change="loadGroups"
        />
      </div>
    </el-card>

    <el-card class="page-card">
      <div class="toolbar" style="margin-bottom: 12px">
        <span class="card-title">检索日志</span>
        <el-select v-model="runQuery.source" placeholder="全部源" clearable style="width: 170px" @change="loadRuns">
          <el-option
            v-for="item in enabledSources"
            :key="item.name"
            :label="item.label"
            :value="item.name"
          />
        </el-select>
        <el-button size="small" :loading="runLoading" @click="loadRuns">刷新</el-button>
        <span class="hint">点击某行可查看该次检索的命中记录</span>
      </div>

      <el-table
        v-loading="runLoading"
        class="table-clickable"
        :data="runs"
        border
        size="small"
        highlight-current-row
        @row-click="selectRun"
      >
        <el-table-column label="时间" width="160">
          <template #default="{ row }">{{ formatDateTime((row as SearchRun).started_at) }}</template>
        </el-table-column>
        <el-table-column label="关键词组" width="150">
          <template #default="{ row }">{{ (row as SearchRun).group_name ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="源" width="140">
          <template #default="{ row }">
            {{ sourceLabels[(row as SearchRun).source] ?? (row as SearchRun).source }}
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="(row as SearchRun).status === 'success' ? 'success' : 'danger'" size="small">
              {{ (row as SearchRun).status === "success" ? "成功" : "失败" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="查询串" min-width="220">
          <template #default="{ row }">
            <span class="mono">{{ (row as SearchRun).query_text }}</span>
          </template>
        </el-table-column>
        <el-table-column label="生效条件" width="150">
          <template #default="{ row }">
            <span class="hint">{{ filterLabel((row as SearchRun).applied_filters) }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="result_count" label="结果" width="70" />
        <el-table-column prop="new_count" label="新增" width="70" />
        <el-table-column label="耗时" width="80">
          <template #default="{ row }">
            {{ (row as SearchRun).duration_ms === null ? "—" : (row as SearchRun).duration_ms + " ms" }}
          </template>
        </el-table-column>
        <el-table-column label="字段完整率" min-width="200">
          <template #default="{ row }">
            <span class="hint">
              {{
                Object.entries((row as SearchRun).field_completeness)
                  .map(([key, value]) => `${key} ${percent(value as number)}`)
                  .join(" / ")
              }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="错误" min-width="180">
          <template #default="{ row }">
            <span class="error-text">{{ (row as SearchRun).error ?? "—" }}</span>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="暂无检索日志" /></template>
      </el-table>

      <div class="pagination">
        <el-pagination
          v-model:current-page="runQuery.page"
          :page-size="runQuery.page_size"
          :total="runTotal"
          layout="total, prev, pager, next"
          background
          @current-change="loadRuns"
        />
      </div>
    </el-card>

    <el-card class="page-card">
      <div class="toolbar" style="margin-bottom: 12px">
        <span class="card-title">命中记录</span>
        <span class="hint" v-if="currentRun">
          {{ currentRun.group_name }} / {{ sourceLabels[currentRun.source] ?? currentRun.source }} /
          {{ formatDateTime(currentRun.started_at) }}
        </span>
        <el-input-number
          v-model="hitQuery.min_score"
          :min="0"
          :max="1"
          :step="0.1"
          size="small"
          controls-position="right"
          placeholder="最低得分"
          style="width: 140px"
          @change="loadHits"
        />
        <el-checkbox v-model="hitQuery.only_new" @change="loadHits">仅看未入库</el-checkbox>
        <el-button
          type="primary"
          size="small"
          :disabled="selectedHits.length === 0"
          @click="importSelected"
        >
          导入文献库（{{ selectedHits.length }}）
        </el-button>
      </div>

      <el-table
        v-loading="hitLoading"
        :data="hits"
        border
        size="small"
        @selection-change="(rows: SearchHit[]) => (selectedHits = rows)"
      >
        <el-table-column type="selection" width="46" :selectable="(row: SearchHit) => !row.library_duplicate" />
        <el-table-column label="相关性" width="90">
          <template #default="{ row }">
            <el-tag :type="(row as SearchHit).relevance_score >= 0.66 ? 'success' : 'info'" size="small">
              {{ percent((row as SearchHit).relevance_score) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="标题" min-width="260">
          <template #default="{ row }">
            <div>{{ (row as SearchHit).title }}</div>
            <div class="hint">
              {{ (row as SearchHit).score_reason }} · {{ (row as SearchHit).venue ?? "—" }} ·
              {{ (row as SearchHit).year ?? "—" }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="作者" min-width="150">
          <template #default="{ row }">
            {{ (row as SearchHit).authors.join("、") || "—" }}
          </template>
        </el-table-column>
        <el-table-column label="DOI" min-width="170">
          <template #default="{ row }"><span class="mono">{{ (row as SearchHit).doi ?? "—" }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag v-if="(row as SearchHit).library_duplicate" type="warning" size="small">库中已有</el-tag>
            <el-tag v-else-if="(row as SearchHit).state === 'imported'" type="success" size="small">已导入</el-tag>
            <el-tag v-else type="info" size="small">未入库</el-tag>
          </template>
        </el-table-column>
        <template #empty>{{ currentRun === null ? "请先在上方点击一条检索日志" : "该次检索没有命中记录" }}</template>
      </el-table>

      <div class="pagination">
        <el-pagination
          :page-size="20"
          :total="hitTotal"
          layout="total"
          background
        />
      </div>
    </el-card>

    <el-dialog
      v-model="formDialog.visible"
      :title="formDialog.editing === null ? '新建关键词组' : '编辑关键词组'"
      width="min(92%, 640px)"
    >
      <el-form label-position="top">
        <el-form-item label="名称（必填）">
          <el-input v-model="form.name" maxlength="128" placeholder="例如：激光增材制造缺陷" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" maxlength="500" />
        </el-form-item>
        <el-form-item label="关键词（各为一个条件，多个条件之间按下方的逻辑组合）">
          <el-select
            v-model="form.keywords"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入后回车创建"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="同义词组（同一组内为「或」关系）">
          <div class="synonym-list">
            <div v-for="(_, index) in form.synonyms" :key="index" class="synonym-row">
              <el-select
                v-model="form.synonyms[index]"
                multiple
                filterable
                allow-create
                default-first-option
                placeholder="例如 LPBF, laser powder bed fusion"
                style="flex: 1"
              />
              <el-button link type="danger" @click="removeSynonymGroup(index)">删除组</el-button>
            </div>
            <el-button size="small" @click="addSynonymGroup">新增同义词组</el-button>
          </div>
        </el-form-item>
        <el-form-item label="组合逻辑">
          <el-radio-group v-model="form.boolean_logic">
            <el-radio value="AND">AND（全部关键词都要命中）</el-radio>
            <el-radio value="OR">OR（命中任一关键词即可）</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="作者过滤（可选，部分源不支持时不生效并在日志中标注）">
          <el-select
            v-model="form.authors"
            multiple
            filterable
            allow-create
            default-first-option
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="期刊/会议过滤（可选）">
          <el-select
            v-model="form.venues"
            multiple
            filterable
            allow-create
            default-first-option
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="年份范围（可选）">
          <div style="display: flex; gap: 12px; align-items: center">
            <el-input-number v-model="form.year_from" :min="1800" :max="2100" controls-position="right" />
            <span>—</span>
            <el-input-number v-model="form.year_to" :min="1800" :max="2100" controls-position="right" />
          </div>
        </el-form-item>
        <el-form-item label="检索源（必填）">
          <el-checkbox-group v-model="form.sources">
            <el-checkbox
              v-for="item in sources"
              :key="item.name"
              :value="item.name"
              :disabled="!item.enabled"
              :title="item.enabled ? '' : item.notes"
            >
              {{ item.label }}
              <el-tag v-if="!item.enabled" size="small" type="info" class="source-lock">
                需授权
              </el-tag>
            </el-checkbox>
          </el-checkbox-group>
          <div class="hint">
            灰色源需要机构订阅或官方 API 授权，未获授权前不提供任何采集方式。悬停可看原因。
          </div>
        </el-form-item>
        <el-form-item label="检索频率（一期为手动触发，定时任务在后续迭代接入）">
          <el-radio-group v-model="form.schedule">
            <el-radio value="manual">手动</el-radio>
            <el-radio value="daily">每日</el-radio>
            <el-radio value="weekly">每周</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="auth.isAdmin" label="共享给全部会员（仅管理员）">
          <el-switch v-model="form.is_shared" />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitForm">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.hint {
  font-size: 12px;
  color: var(--scia-text-muted);
}

/* 用 scale 而不是改 font-size：el-tag 的高度由内部 padding + line-height 决定，
   只缩字号会撑高行高、打乱与 checkbox 的对齐基线。 */
.source-lock {
  margin-left: 4px;
  transform: scale(0.9);
}

.mono {
  font-family: Consolas, "Courier New", monospace;
  font-size: 12px;
}

.error-text {
  font-size: 12px;
  color: #c45656;
}

.test-result {
  margin-left: 8px;
  font-size: 12px;
}

.synonym-list {
  width: 100%;
}

.synonym-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}


.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 16px;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--scia-text-title);
}

/* ---------------- A-1 自动入库状态条 ---------------- */
.auto-import {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  padding: 10px 16px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius-card, 12px);
  background: var(--scia-surface, #ffffff);
  box-shadow: var(--scia-shadow-card);
  font-size: 12px;
  color: var(--scia-text-body, var(--scia-text-body));
}

.auto-import__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex: 0 0 auto;
}

.auto-import__dot.is-on {
  background: var(--scia-tone-green-fg, #16a34a);
}

.auto-import__dot.is-off {
  background: #c9cdd4;
}

.auto-import__title {
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.auto-import__state {
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.auto-import__sep {
  width: 1px;
  height: 12px;
  background: var(--scia-border, var(--scia-border));
}

.auto-import__item {
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}
</style>
