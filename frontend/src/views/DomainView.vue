<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import {
  apiAnalyzeDocuments,
  apiBuildGraph,
  apiCreateEntity,
  apiCreateRelation,
  apiDeleteEntity,
  apiDeleteMergeMapping,
  apiDeleteRelation,
  apiDomainOntology,
  apiEntityBacklinks,
  apiEntityDetail,
  apiEntityLinks,
  apiEvaluatePlan,
  apiFindPaths,
  apiGetPlan,
  apiGraphStats,
  apiListDefects,
  apiListMergeMappings,
  apiListParameters,
  apiListPlans,
  apiLockEntity,
  apiLockRelation,
  apiMaterialProfile,
  apiMergeEntity,
  apiParameterEffects,
  apiParameterQuality,
  apiPlanStats,
  apiRecommendPlan,
  apiSearchEntities,
  apiUpdateEntity,
  type OntologyOverview,
} from "@/api/domain";
import { ApiRequestError } from "@/api/http";
import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import { useLoadError } from "@/composables/useLoadError";
import { CHART_TOOLTIP, useECharts, type EChartsCoreOption } from "@/composables/useECharts";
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
import { useAuthStore } from "@/stores/auth";
import type {
  BacklinkGroup,
  DefectAnnotation,
  DomainEntityType,
  EntityBacklinks,
  EntityDetail,
  EntityLinks,
  EntityRelationLink,
  ExperimentPlan,
  GraphEntity,
  GraphStats,
  MaterialProfile,
  MergeMapping,
  ParameterEffects,
  ParameterQuality,
  PathResult,
  PlanStats,
  ProcessParameter,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";
import GraphPanel from "@/components/GraphPanel.vue";
const auth = useAuthStore();
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");
const activeTab = ref("extraction");

function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

function pct(value: number | null): string {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

// 两套本体并存：材料（material…property_value）+ 金融（policy…method）。
// 金融那套按「制度 → 市场 → 主体 → 结果，机制与理论做解释层」设计，
// 所以标签用研究范式里的叫法，不用泛泛的「实体类型」。
const ENTITY_TYPE_LABELS: Record<string, string> = {
  material: "材料",
  process: "工艺",
  parameter: "工艺参数",
  parameter_value: "参数取值",
  defect: "缺陷",
  property: "性能",
  property_value: "性能取值",
  policy: "制度/政策",
  market: "市场",
  subject: "主体",
  outcome: "结果变量",
  mechanism: "机制",
  theory: "理论",
  method: "方法",
};

const EVIDENCE_KIND_LABELS: Record<string, string> = {
  observed: "文献观察到",
  suppressed: "否定语境",
};

const CATEGORY_LABELS: Record<string, string> = {
  parameters: "工艺参数",
  defects: "缺陷",
  materials: "材料",
  properties: "性能",
  processes: "工艺",
  atmospheres: "气氛/环境",
};

const FINANCE_CATEGORY_LABELS: Record<string, string> = {
  policies: "制度/政策",
  markets: "市场",
  subjects: "主体",
  outcomes: "结果变量",
  mechanisms: "机制",
  theories: "理论",
  methods: "方法",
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

useECharts(qualityRingRef, qualityRingOption);
useECharts(qualityBarRef, qualityBarOption);

const parameterQuery = reactive<{ canonical: string; outliers_only: boolean; min_confidence: number }>({
  canonical: "",
  outliers_only: false,
  min_confidence: 0,
});
const parameters = ref<ProcessParameter[]>([]);
const parametersLoading = ref(false);

const defectQuery = reactive<{ canonical: string; evidence_kind: string }>({ canonical: "", evidence_kind: "" });
const defects = ref<DefectAnnotation[]>([]);
const defectsLoading = ref(false);

const { loadError, resetLoadError, failLoad } = useLoadError();

async function loadQuality(): Promise<void> {
  try {
    quality.value = await apiParameterQuality();
  } catch (error) {
    failLoad(error, "加载抽取质量失败");
  }
}

async function loadParameters(): Promise<void> {
  parametersLoading.value = true;
  try {
    parameters.value = await apiListParameters({
      canonical: parameterQuery.canonical || undefined,
      outliers_only: parameterQuery.outliers_only,
      min_confidence: parameterQuery.min_confidence || undefined,
      limit: 200,
    });
  } catch (error) {
    failLoad(error, "加载工艺参数失败");
  } finally {
    parametersLoading.value = false;
  }
}

async function loadDefects(): Promise<void> {
  defectsLoading.value = true;
  try {
    defects.value = await apiListDefects({
      canonical: defectQuery.canonical || undefined,
      evidence_kind: defectQuery.evidence_kind || undefined,
      limit: 200,
    });
  } catch (error) {
    failLoad(error, "加载缺陷标注失败");
  } finally {
    defectsLoading.value = false;
  }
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

// ---------------- 知识图谱（FR5.3） ----------------

const stats = ref<GraphStats | null>(null);
const building = ref(false);

const entityQuery = reactive<{ keyword: string; entity_type: string }>({ keyword: "", entity_type: "" });
const entities = ref<GraphEntity[]>([]);
const entitiesLoading = ref(false);

const entityDetail = ref<EntityDetail | null>(null);
const entityLinks = ref<EntityLinks | null>(null);
const entityBacklinks = ref<EntityBacklinks | null>(null);
const profile = ref<MaterialProfile | null>(null);
const detailLoading = ref(false);
/** 实体浏览历史（用于双向链接跳转与返回） */
const entityHistory = ref<{ id: string; name: string }[]>([]);
const entityBusy = ref(false);

const editForm = reactive<{ display_name: string; attributesText: string }>({
  display_name: "",
  attributesText: "{}",
});

const relationForm = reactive<{
  predicate: string;
  target_id: string;
  polarity: number;
  reversePolarity: number;
  note: string;
  createReverse: boolean;
}>({
  predicate: "influences",
  target_id: "",
  polarity: 0,
  reversePolarity: 0,
  note: "",
  createReverse: true,
});

const mergeSourceId = ref("");
const mergeNote = ref("");
const newEntityVisible = ref(false);
const newEntityForm = reactive<{ entity_type: DomainEntityType; display_name: string; attributesText: string }>({
  entity_type: "material",
  display_name: "",
  attributesText: "{}",
});
const lockNote = ref("");
const mergeMappings = ref<MergeMapping[]>([]);

const effectsKeyword = ref("");
const effects = ref<ParameterEffects | null>(null);

const pathSourceId = ref("");
const pathTargetId = ref("");
const pathMaxHops = ref(3);
const paths = ref<PathResult[]>([]);
const pathsLoading = ref(false);

async function loadGraphStats(): Promise<void> {
  try {
    stats.value = await apiGraphStats();
  } catch (error) {
    failLoad(error, "加载图谱统计失败");
  }
}

async function runBuildGraph(): Promise<void> {
  try {
    await ElMessageBox.confirm(
      "将基于当前抽取结果整体重建知识图谱（派生数据会被替换）。继续？",
      "重建知识图谱",
      { confirmButtonText: "重建", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }
  building.value = true;
  try {
    const result = await apiBuildGraph();
    ElMessage.success(result.message);
    await loadGraphStats();
  } catch (error) {
    ElMessage.error(errMsg(error, "重建图谱失败"));
  } finally {
    building.value = false;
  }
}

async function loadEntities(): Promise<void> {
  entitiesLoading.value = true;
  try {
    entities.value = await apiSearchEntities({
      keyword: entityQuery.keyword || undefined,
      entity_type: entityQuery.entity_type || undefined,
      limit: 100,
    });
  } catch (error) {
    ElMessage.error(errMsg(error, "检索实体失败"));
  } finally {
    entitiesLoading.value = false;
  }
}

const PREDICATE_LABELS: Record<string, string> = {
  uses_process: "使用工艺",
  has_parameter: "具有参数",
  has_value: "取值",
  exhibits_defect: "存在缺陷",
  has_property: "具有性能",
  reported_value: "报告值",
  influences: "影响",
  mitigates: "抑制",
};

function predicateLabel(predicate: string): string {
  return PREDICATE_LABELS[predicate] ?? predicate;
}

function polarityTag(polarity: number): { text: string; type: "success" | "danger" | "info" } {
  if (polarity > 0) return { text: "提升/加剧", type: "danger" };
  if (polarity < 0) return { text: "降低/抑制", type: "success" };
  return { text: "中性", type: "info" };
}

/** 关系证据的可读标签：文献抽取证据显示题名，人工证据显示备注 */
function evidenceLabel(ev: unknown): string {
  const item = (ev ?? {}) as { document_title?: string; note?: string; source?: string };
  if (item.document_title) return item.document_title;
  if (item.note) return `${item.source === "manual" ? "人工证据：" : ""}${item.note}`;
  return item.source === "manual" ? "人工证据" : "文献证据";
}

/** 解析用户输入的 JSON 对象；非法输入返回 null 并提示（不静默忽略） */
function parseJsonObject(text: string, fieldLabel: string): Record<string, unknown> | null {
  const trimmed = text.trim();
  if (trimmed === "") return {};
  try {
    const parsed = JSON.parse(trimmed) as unknown;
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      ElMessage.error(`${fieldLabel}必须是 JSON 对象`);
      return null;
    }
    return parsed as Record<string, unknown>;
  } catch {
    ElMessage.error(`${fieldLabel}不是合法 JSON`);
    return null;
  }
}

async function loadEntityModule(entityId: string): Promise<void> {
  detailLoading.value = true;
  entityDetail.value = null;
  entityLinks.value = null;
  entityBacklinks.value = null;
  profile.value = null;
  try {
    const [detail, links, backlinks] = await Promise.all([
      apiEntityDetail(entityId),
      apiEntityLinks(entityId),
      apiEntityBacklinks(entityId),
    ]);
    entityDetail.value = detail;
    entityLinks.value = links;
    entityBacklinks.value = backlinks;
    editForm.display_name = detail.entity.name;
    editForm.attributesText = JSON.stringify(detail.attributes ?? {}, null, 2);
    lockNote.value = detail.entity.lock_note ?? "";
    mergeSourceId.value = "";
    if (detail.entity.type === "material") {
      try {
        profile.value = await apiMaterialProfile(entityId);
      } catch {
        profile.value = null;
      }
    }
  } catch (error) {
    ElMessage.error(errMsg(error, "加载实体详情失败"));
  } finally {
    detailLoading.value = false;
  }
}

/** 从检索列表打开实体：重置浏览历史 */
async function openEntity(entity: { id: string; name?: string; display_name?: string }): Promise<void> {
  const name = entity.name ?? entity.display_name ?? entity.id;
  entityHistory.value = [{ id: entity.id, name }];
  await loadEntityModule(entity.id);
}

/** 经由双向链接跳转到相邻实体：压入历史，可返回 */
async function jumpToEntity(id: string, name: string): Promise<void> {
  entityHistory.value = [...entityHistory.value, { id, name }];
  await loadEntityModule(id);
}

async function goBackEntity(): Promise<void> {
  if (entityHistory.value.length <= 1) return;
  const trimmed = entityHistory.value.slice(0, -1);
  entityHistory.value = trimmed;
  await loadEntityModule(trimmed[trimmed.length - 1].id);
}

async function jumpToHistory(index: number): Promise<void> {
  if (index === entityHistory.value.length - 1) return;
  entityHistory.value = entityHistory.value.slice(0, index + 1);
  await loadEntityModule(entityHistory.value[index].id);
}

async function refreshAfterMutation(): Promise<void> {
  await Promise.all([loadGraphStats(), loadEntities()]);
  const currentId = entityDetail.value?.entity.id;
  if (currentId !== undefined) {
    await loadEntityModule(currentId);
  }
}

async function saveEntityEdit(): Promise<void> {
  const current = entityDetail.value;
  if (current === null) return;
  const attributes = parseJsonObject(editForm.attributesText, "实体属性");
  if (attributes === null) return;
  if (editForm.display_name.trim() === "") {
    ElMessage.warning("实体名称不能为空");
    return;
  }
  entityBusy.value = true;
  try {
    await apiUpdateEntity(current.entity.id, {
      display_name: editForm.display_name.trim(),
      attributes,
    });
    ElMessage.success("实体已更新");
    entityHistory.value = entityHistory.value.map((item, index) =>
      index === entityHistory.value.length - 1 ? { ...item, name: editForm.display_name.trim() } : item,
    );
    await refreshAfterMutation();
  } catch (error) {
    ElMessage.error(errMsg(error, "更新实体失败"));
  } finally {
    entityBusy.value = false;
  }
}

async function removeEntity(): Promise<void> {
  const current = entityDetail.value;
  if (current === null) return;
  try {
    await ElMessageBox.confirm(
      `将删除实体「${current.entity.name}」及其 ${current.outgoing_count + current.incoming_count} 条关联关系，操作会写入审计。继续？`,
      "删除实体",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }
  entityBusy.value = true;
  try {
    const result = await apiDeleteEntity(current.entity.id);
    ElMessage.success(result.message);
    entityDetail.value = null;
    entityLinks.value = null;
    entityBacklinks.value = null;
    entityHistory.value = [];
    await Promise.all([loadGraphStats(), loadEntities()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "删除实体失败"));
  } finally {
    entityBusy.value = false;
  }
}

async function mergeIntoCurrent(): Promise<void> {
  const current = entityDetail.value;
  if (current === null || mergeSourceId.value.trim() === "") {
    ElMessage.warning("请填写要并入的源实体 ID");
    return;
  }
  try {
    await ElMessageBox.confirm(
      `将把源实体的全部关系改挂到「${current.entity.name}」并删除源实体（重复关系自动去重）。继续？`,
      "合并实体",
      { confirmButtonText: "合并", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }
  entityBusy.value = true;
  try {
    const result = await apiMergeEntity(current.entity.id, mergeSourceId.value.trim(), mergeNote.value || null);
    ElMessage.success(result.message);
    mergeNote.value = "";
    await refreshAfterMutation();
    await loadMergeMappings();
  } catch (error) {
    ElMessage.error(errMsg(error, "合并失败（需同类型实体）"));
  } finally {
    entityBusy.value = false;
  }
}

async function addRelation(): Promise<void> {
  const current = entityDetail.value;
  if (current === null) return;
  if (relationForm.target_id.trim() === "") {
    ElMessage.warning("请填写目标实体 ID（可从上游列表「设为起点/终点」或复制实体 ID）");
    return;
  }
  entityBusy.value = true;
  try {
    await apiCreateRelation({
      subject_id: current.entity.id,
      predicate: relationForm.predicate,
      object_id: relationForm.target_id.trim(),
      polarity: relationForm.polarity,
      confidence: 1,
      note: relationForm.note || null,
    });
    if (relationForm.createReverse) {
      await apiCreateRelation({
        subject_id: relationForm.target_id.trim(),
        predicate: relationForm.predicate,
        object_id: current.entity.id,
        polarity: relationForm.reversePolarity,
        confidence: 1,
        note: "人工创建的反向链接（与前一条构成双向链接）",
      });
      ElMessage.success("已创建关系并同时建立反向链接（双向链接）");
    } else {
      ElMessage.success("关系已创建；如需双向链接请勾选「同时创建反向链接」");
    }
    relationForm.note = "";
    await refreshAfterMutation();
  } catch (error) {
    ElMessage.error(errMsg(error, "创建关系失败（重复三元组会返回冲突）"));
  } finally {
    entityBusy.value = false;
  }
}

async function removeRelation(relationId: string): Promise<void> {
  try {
    await ElMessageBox.confirm("删除该关系？重建图谱会按文献重新生成。", "删除关系", {
      confirmButtonText: "删除",
      cancelButtonText: "取消",
      type: "warning",
    });
  } catch {
    return;
  }
  entityBusy.value = true;
  try {
    const result = await apiDeleteRelation(relationId);
    ElMessage.success(result.message);
    await refreshAfterMutation();
  } catch (error) {
    ElMessage.error(errMsg(error, "删除关系失败"));
  } finally {
    entityBusy.value = false;
  }
}

async function createEntity(): Promise<void> {
  if (newEntityForm.display_name.trim() === "") {
    ElMessage.warning("请填写实体名称");
    return;
  }
  const attributes = parseJsonObject(newEntityForm.attributesText, "实体属性");
  if (attributes === null) return;
  entityBusy.value = true;
  try {
    const created = await apiCreateEntity({
      entity_type: newEntityForm.entity_type,
      display_name: newEntityForm.display_name.trim(),
      attributes,
    });
    ElMessage.success("实体已创建");
    newEntityVisible.value = false;
    newEntityForm.display_name = "";
    newEntityForm.attributesText = "{}";
    await loadEntities();
    await openEntity({ id: created.id, name: created.display_name });
  } catch (error) {
    ElMessage.error(errMsg(error, "创建失败（同类型同名实体已存在）"));
  } finally {
    entityBusy.value = false;
  }
}

async function loadMergeMappings(): Promise<void> {
  if (!isAdmin.value) return;
  try {
    mergeMappings.value = await apiListMergeMappings();
  } catch {
    mergeMappings.value = [];
  }
}

async function toggleEntityLock(locked: boolean): Promise<void> {
  const current = entityDetail.value;
  if (current === null) return;
  entityBusy.value = true;
  try {
    await apiLockEntity(current.entity.id, {
      locked,
      note: locked ? lockNote.value || "人工锁定" : null,
    });
    ElMessage.success(locked ? "已锁定：重建图谱会保留该实体" : "已解锁：重建图谱将按文献重建该实体");
    await Promise.all([loadEntityModule(current.entity.id), loadGraphStats()]);
  } catch (error) {
    ElMessage.error(errMsg(error, locked ? "锁定失败" : "解锁失败"));
  } finally {
    entityBusy.value = false;
  }
}

async function toggleRelationLock(relationId: string, locked: boolean): Promise<void> {
  entityBusy.value = true;
  try {
    const result = await apiLockRelation(relationId, locked);
    ElMessage.success(result.message);
    const currentId = entityDetail.value?.entity.id;
    await Promise.all([currentId ? loadEntityModule(currentId) : Promise.resolve(), loadGraphStats()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "关系锁定状态更新失败"));
  } finally {
    entityBusy.value = false;
  }
}

async function removeMergeMapping(mapping: MergeMapping): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `取消「${mapping.source_display_name} → ${mapping.target_display_name}」映射后，下次重建图谱将不再自动合并这两个实体。继续？`,
      "取消合并映射",
      { confirmButtonText: "取消映射", cancelButtonText: "返回", type: "warning" },
    );
  } catch {
    return;
  }
  entityBusy.value = true;
  try {
    const result = await apiDeleteMergeMapping(mapping.id);
    ElMessage.success(result.message);
    await Promise.all([loadMergeMappings(), loadGraphStats()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "取消映射失败"));
  } finally {
    entityBusy.value = false;
  }
}

async function loadEffects(): Promise<void> {
  if (effectsKeyword.value.trim() === "") {
    ElMessage.warning("请输入参数关键词，如：扫描速度");
    return;
  }
  try {
    effects.value = await apiParameterEffects(effectsKeyword.value.trim());
  } catch (error) {
    ElMessage.error(errMsg(error, "查询参数影响失败"));
  }
}

async function loadPaths(): Promise<void> {
  if (pathSourceId.value.trim() === "" || pathTargetId.value.trim() === "") {
    ElMessage.warning("请先在实体列表中设定起点与终点");
    return;
  }
  pathsLoading.value = true;
  try {
    paths.value = await apiFindPaths({
      source_id: pathSourceId.value.trim(),
      target_id: pathTargetId.value.trim(),
      max_hops: pathMaxHops.value,
    });
    if (paths.value.length === 0) {
      ElMessage.info("未找到 ≤ 指定跳数的路径");
    }
  } catch (error) {
    ElMessage.error(errMsg(error, "路径查询失败"));
  } finally {
    pathsLoading.value = false;
  }
}

// ---------------- 实验方案（FR5.4） ----------------

const planForm = reactive<{ target_property: string; target_value: number | null; material: string; max_values: number }>({
  target_property: "",
  target_value: null,
  material: "",
  max_values: 12,
});
const recommending = ref(false);

const plans = ref<ExperimentPlan[]>([]);
const plansLoading = ref(false);
const planDetail = ref<ExperimentPlan | null>(null);
const planStats = ref<PlanStats | null>(null);

const evaluateForm = reactive<{ plan_id: string; feasibility_score: number; note: string }>({
  plan_id: "",
  feasibility_score: 4,
  note: "",
});

async function loadPlans(): Promise<void> {
  plansLoading.value = true;
  try {
    plans.value = await apiListPlans({ limit: 50 });
  } catch (error) {
    ElMessage.error(errMsg(error, "加载方案列表失败"));
  } finally {
    plansLoading.value = false;
  }
}

async function loadPlanStats(): Promise<void> {
  try {
    planStats.value = await apiPlanStats();
  } catch (error) {
    planStats.value = null;
  }
}

async function recommendPlan(): Promise<void> {
  if (planForm.target_property.trim() === "") {
    ElMessage.warning("请填写目标性能，如：致密度");
    return;
  }
  recommending.value = true;
  try {
    const plan = await apiRecommendPlan({
      target_property: planForm.target_property.trim(),
      target_value: planForm.target_value,
      material: planForm.material.trim() || null,
      max_values: planForm.max_values,
    });
    ElMessage.success(`已生成推荐方案（支持证据 ${plan.support_count} 条，置信度 ${(plan.confidence * 100).toFixed(0)}%）`);
    planDetail.value = plan;
    await Promise.all([loadPlans(), loadPlanStats()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "推荐失败：证据不足或条件过严时可调整目标/材料后重试"));
  } finally {
    recommending.value = false;
  }
}

async function openPlan(plan: ExperimentPlan): Promise<void> {
  try {
    planDetail.value = await apiGetPlan(plan.id);
  } catch (error) {
    ElMessage.error(errMsg(error, "加载方案详情失败"));
  }
}

async function submitEvaluation(): Promise<void> {
  const target = planDetail.value ?? plans.value.find((item) => item.id === evaluateForm.plan_id);
  if (target === undefined) {
    ElMessage.warning("请先在列表中打开一个方案详情");
    return;
  }
  try {
    const updated = await apiEvaluatePlan(target.id, {
      feasibility_score: evaluateForm.feasibility_score,
      note: evaluateForm.note || null,
    });
    ElMessage.success("评估已记录（≥4 分视为可行）");
    planDetail.value = updated;
    await Promise.all([loadPlans(), loadPlanStats()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "提交评估失败"));
  }
}

// ---------------- 本体词表 ----------------

const ontology = ref<OntologyOverview | null>(null);

// 金融本体的两个派生展示值：总条数与各维度词量。
// 写在 computed 里而不是模板内联 —— 模板里连写两层 Object.entries 会难读且重复求值。
const financeTermTotal = computed(() => {
  const terms = ontology.value?.finance?.terms;
  if (!terms) return 0;
  return Object.values(terms).reduce((sum, list) => sum + list.length, 0);
});

const materialTermTotal = computed(() => {
  const terms = ontology.value?.terms;
  if (!terms) return 0;
  return Object.values(terms).reduce((sum, list) => sum + list.length, 0);
});

// 两套本体切换：一次只渲染一套，避免 13 个折叠项把页面顶出屏幕
const ontologyTab = ref<"material" | "finance">("material");

const ontologyStatsText = computed(() => {
  if (ontologyTab.value === "finance") return financeStatsText.value;
  const stats = ontology.value?.stats;
  if (!stats) return "…";
  return Object.entries(stats)
    .map(([k, v]) => `${CATEGORY_LABELS[k] ?? k}:${v}`)
    .join("　");
});

const financeStatsText = computed(() => {
  const stats = ontology.value?.finance?.stats;
  if (!stats) return "…";
  const labels = ontology.value?.finance?.entity_type_labels ?? {};
  return Object.entries(stats)
    .map(([key, value]) => `${labels[key] ?? key}:${value}`)
    .join("　");
});

async function loadOntology(): Promise<void> {
  try {
    ontology.value = await apiDomainOntology();
  } catch (error) {
    ElMessage.error(errMsg(error, "加载本体词表失败"));
  }
}

function switchTab(name: string | number): void {
  if (name === "ontology" && ontology.value === null) {
    void loadOntology();
  }
}

interface OntologyTerm {
  canonical: string;
  aliases: string[];
}

function asTerm(row: unknown): OntologyTerm {
  return row as OntologyTerm;
}

onMounted(async () => {
  // 只在入口清一次：下面六个请求是并发的，若各自开头都 reset，
  // 后执行的那个会把前面刚记下的失败清掉。
  resetLoadError();
  await Promise.all([loadQuality(), loadGraphStats(), loadPlans(), loadEntities(), loadParameters(), loadDefects()]);
  if (isAdmin.value) {
    await Promise.all([loadPlanStats(), loadMergeMappings()]);
  }
});
</script>

<template>
  <!-- 根容器必须有高度链（2026-11-17）：原来是裸 <div>，8 张卡按内容高堆叠，
       1280×800 下整页溢出 962px，且 9.6 万字符的 DOM 全在首屏外等着渲染。
       现在改成「页头固定 + 页签占满剩余 + 页签内容自己滚」。 -->
  <div class="domain-page">
    <!-- 页头走 Page Shell（P2-1 · 3c）。原来这里是一张 113px 的说明卡：
         一段 92 字的口径说明，没有标题。现在拆成两层：
         页头（研究 / 领域知识 / 摘要）+ 一行 hint（口径说明，12px）。
         净省 113 − 80 − 18 ≈ 15px，页签区因此更宽裕。 -->
    <header class="page-head">
      <div class="page-head__text">
        <p class="page-eyebrow">研究</p>
        <h1>领域知识</h1>
        <p class="page-sub">实体、关系与工艺参数</p>
      </div>
    </header>

    <p class="domain-hint">
      两套领域本体并行：材料方向抽取「工艺参数—缺陷—材料—性能」，金融方向抽取「制度—市场—主体—结果变量—机制」；
      均可溯源到原文片段，支持推理查询与按目标性能推荐参数组合（FR5.1—FR5.4）。
    </p>

    <!-- 错误态放在 hint 之后、页签之前：它同时影响四个页签的数据，
         挂在某一个页签里会让另外几个看起来像是好的。 -->
    <LoadErrorAlert
      v-if="loadError"
      what="领域知识"
      :message="loadError"
      hint="可以切换页签重试，或用右上角「重建图谱」重跑；已抽取的数据不受影响。"
    />

    <el-tabs v-model="activeTab" class="domain-tabs" @tab-change="switchTab">
      <!-- 工艺参数抽取 -->
      <el-tab-pane label="工艺参数与缺陷" name="extraction">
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
              @change="loadParameters"
            />
            <el-input-number
              v-model="parameterQuery.min_confidence"
              :min="0"
              :max="1"
              :step="0.1"
              style="width: 130px"
            />
            <el-checkbox v-model="parameterQuery.outliers_only" @change="loadParameters">仅看越界值</el-checkbox>
            <el-button size="small" :loading="parametersLoading" @click="loadParameters">查询</el-button>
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
            <template #empty><EmptyState compact description="暂无数据：请管理员先执行「分析全部文献」" /></template>
          </el-table>
        </el-card>

        <el-card class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">缺陷标注（含否定语境）</span>
            <el-input
              v-model="defectQuery.canonical"
              placeholder="缺陷名，如：气孔"
              clearable
              style="width: 180px"
              @change="loadDefects"
            />
            <el-select v-model="defectQuery.evidence_kind" placeholder="全部证据" clearable style="width: 150px" @change="loadDefects">
              <el-option
                v-for="(label, value) in EVIDENCE_KIND_LABELS"
                :key="value"
                :label="label"
                :value="value"
              />
            </el-select>
            <el-button size="small" :loading="defectsLoading" @click="loadDefects">查询</el-button>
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
            <template #empty><EmptyState compact description="暂无缺陷标注数据" hint="先在上方完成领域分析，标注会随文献分析一起产出" /></template>
          </el-table>
        </el-card>
      </el-tab-pane>

      <!-- 知识图谱 -->
      <el-tab-pane label="知识图谱" name="graph">
        <el-card class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">图谱规模</span>
            <el-tag size="small" :type="(stats?.entity_total ?? 0) >= (stats?.entity_target ?? 1000) ? 'success' : 'info'">
              实体 {{ stats?.entity_total ?? 0 }} / 目标 {{ stats?.entity_target ?? 1000 }}
            </el-tag>
            <el-button v-if="isAdmin" type="primary" size="small" :loading="building" @click="runBuildGraph">
              重建图谱
            </el-button>
          </div>
          <el-descriptions :column="3" border size="small">
            <el-descriptions-item label="实体（按类型）">
              <span v-if="stats">
                {{ Object.entries(stats.entities_by_type).map(([k, v]) => `${ENTITY_TYPE_LABELS[k] ?? k}:${v}`).join("　") || "—" }}
              </span>
              <span v-else>—</span>
            </el-descriptions-item>
            <el-descriptions-item label="关系总数">{{ stats?.relation_total ?? "—" }}</el-descriptions-item>
            <el-descriptions-item label="关系（按谓词）">
              <span v-if="stats">
                {{ Object.entries(stats.relations_by_predicate).map(([k, v]) => `${k}:${v}`).join("　") || "—" }}
              </span>
              <span v-else>—</span>
            </el-descriptions-item>
            <el-descriptions-item label="人工保护">
              <el-tag v-if="stats" size="small" type="warning" style="margin-right: 6px">
                锁定实体 {{ stats.locked_entities }}
              </el-tag>
              <el-tag v-if="stats" size="small" type="warning" style="margin-right: 6px">
                锁定关系 {{ stats.locked_relations }}
              </el-tag>
              <el-tag v-if="stats" size="small" type="info">
                合并映射 {{ stats.merge_mappings }}
              </el-tag>
            </el-descriptions-item>
          </el-descriptions>
          <p class="hint">{{ stats?.note }}</p>
        </el-card>

        <el-card class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">图谱实体（实体模块）</span>
            <el-input
              v-model="entityQuery.keyword"
              placeholder="实体关键词"
              clearable
              style="width: 180px"
              @change="loadEntities"
            />
            <el-select v-model="entityQuery.entity_type" placeholder="全部类型" clearable style="width: 140px" @change="loadEntities">
              <el-option
                v-for="(label, value) in ENTITY_TYPE_LABELS"
                :key="value"
                :label="label"
                :value="value"
              />
            </el-select>
            <el-button size="small" :loading="entitiesLoading" @click="loadEntities">检索</el-button>
            <el-button v-if="isAdmin" type="primary" size="small" @click="newEntityVisible = true">
              新建实体
            </el-button>
          </div>
          <el-table v-loading="entitiesLoading" :data="entities" size="small" max-height="320">
            <el-table-column label="实体" min-width="180">
              <template #default="{ row }">
                {{ (row as GraphEntity).display_name }}
                <el-tag v-if="(row as GraphEntity).locked" size="small" type="warning" style="margin-left: 4px">
                  已锁定
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="类型" width="110">
              <template #default="{ row }">
                <el-tag size="small">{{ ENTITY_TYPE_LABELS[(row as GraphEntity).entity_type] ?? (row as GraphEntity).entity_type }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="提及/文献" width="110">
              <template #default="{ row }">{{ (row as GraphEntity).mention_count }} / {{ (row as GraphEntity).document_count }}</template>
            </el-table-column>
            <el-table-column label="操作" width="250">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="openEntity(row as GraphEntity)">打开</el-button>
                <el-button link size="small" @click="pathSourceId = (row as GraphEntity).id">设为起点</el-button>
                <el-button link size="small" @click="pathTargetId = (row as GraphEntity).id">设为终点</el-button>
                <el-button
                  link
                  size="small"
                  @click="relationForm.target_id = (row as GraphEntity).id"
                >
                  设为链接目标
                </el-button>
              </template>
            </el-table-column>
            <template #empty><EmptyState compact description="暂无实体：请先完成领域分析与建图" /></template>
          </el-table>

          <el-divider content-position="left">实体详情与双向链接</el-divider>
          <div v-loading="detailLoading">
            <template v-if="entityDetail">
              <!-- 浏览历史（双向链接跳转） -->
              <div class="toolbar" style="margin-bottom: 8px">
                <el-button
                  size="small"
                  :disabled="entityHistory.length <= 1"
                  @click="goBackEntity"
                >
                  返回上一实体
                </el-button>
                <el-breadcrumb separator="→">
                  <el-breadcrumb-item v-for="(item, index) in entityHistory" :key="`${item.id}-${index}`">
                    <el-link
                      :type="index === entityHistory.length - 1 ? 'primary' : 'default'"
                      :underline="false"
                      @click="jumpToHistory(index)"
                    >
                      {{ item.name }}
                    </el-link>
                  </el-breadcrumb-item>
                </el-breadcrumb>
              </div>

              <el-descriptions :column="4" border size="small">
                <el-descriptions-item label="实体">
                  {{ entityDetail.entity.name }}
                  <el-tag v-if="entityDetail.entity.locked" size="small" type="warning" style="margin-left: 4px">
                    已锁定（重建保留）
                  </el-tag>
                </el-descriptions-item>
                <el-descriptions-item label="类型">
                  {{ ENTITY_TYPE_LABELS[entityDetail.entity.type] ?? entityDetail.entity.type }}
                </el-descriptions-item>
                <el-descriptions-item label="提及/文献">
                  {{ entityDetail.entity.mentions }} / {{ entityDetail.entity.documents ?? "—" }}
                </el-descriptions-item>
                <el-descriptions-item label="度数">
                  {{ entityDetail.degree }}
                  <span class="hint">
                    （正向 {{ entityDetail.outgoing_count }}｜反向 {{ entityDetail.incoming_count }}｜
                    双向 {{ entityDetail.bidirectional_count }}）
                  </span>
                </el-descriptions-item>
              </el-descriptions>
              <p v-if="entityDetail.entity.locked && entityDetail.entity.lock_note" class="hint">
                锁定说明：{{ entityDetail.entity.lock_note }}
              </p>

              <el-collapse style="margin-top: 8px">
                <el-collapse-item title="属性（attributes）" name="attrs">
                  <pre class="reason">{{ JSON.stringify(entityDetail.attributes ?? {}, null, 2) }}</pre>
                </el-collapse-item>
              </el-collapse>

              <p class="hint">{{ entityLinks?.note }}</p>

              <el-divider content-position="left">
                正向链接（本实体 → 他者）{{ entityLinks?.forward.length ?? 0 }} 条
              </el-divider>
              <el-table :data="entityLinks?.forward ?? []" size="small">
                <el-table-column label="关系" min-width="300">
                  <template #default="{ row }">
                    <strong>{{ entityDetail.entity.name }}</strong>
                    —{{ predicateLabel((row as EntityRelationLink).predicate) }}→
                    <el-link
                      type="primary"
                      :underline="false"
                      @click="jumpToEntity((row as EntityRelationLink).other?.id ?? '', (row as EntityRelationLink).other?.name ?? '')"
                    >
                      {{ (row as EntityRelationLink).other?.name ?? "—" }}
                    </el-link>
                    <el-tag v-if="(row as EntityRelationLink).bidirectional" size="small" type="warning" style="margin-left: 6px">
                      双向
                    </el-tag>
                    <el-tag v-if="(row as EntityRelationLink).locked" size="small" type="danger" style="margin-left: 4px">
                      已锁定
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="极性" width="110">
                  <template #default="{ row }">
                    <el-tag size="small" :type="polarityTag((row as EntityRelationLink).polarity).type">
                      {{ polarityTag((row as EntityRelationLink).polarity).text }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column align="right" label="支持/置信" width="110">
                  <template #default="{ row }">
                    {{ (row as EntityRelationLink).support_count }} / {{ (row as EntityRelationLink).confidence.toFixed(2) }}
                  </template>
                </el-table-column>
                <el-table-column label="证据" min-width="240">
                  <template #default="{ row }">
                    <div v-if="(row as EntityRelationLink).evidence.length === 0" class="hint">无</div>
                    <div
                      v-for="(ev, i) in (row as EntityRelationLink).evidence.slice(0, 2)"
                      :key="i"
                      class="hint"
                    >
                      {{ evidenceLabel(ev) }}
                    </div>
                  </template>
                </el-table-column>
                <el-table-column v-if="isAdmin" label="操作" width="150">
                  <template #default="{ row }">
                    <el-button
                      link
                      size="small"
                      @click="toggleRelationLock((row as EntityRelationLink).relation_id, !(row as EntityRelationLink).locked)"
                    >
                      {{ (row as EntityRelationLink).locked ? "解锁" : "锁定" }}
                    </el-button>
                    <el-button
                      link
                      type="danger"
                      size="small"
                      @click="removeRelation((row as EntityRelationLink).relation_id)"
                    >
                      删除
                    </el-button>
                  </template>
                </el-table-column>
                <template #empty><EmptyState compact description="无正向链接" /></template>
              </el-table>

              <el-divider content-position="left">
                反向链接（backlinks：他者 → 本实体）{{ entityLinks?.backward.length ?? 0 }} 条
              </el-divider>
              <el-table :data="entityLinks?.backward ?? []" size="small">
                <el-table-column label="关系" min-width="300">
                  <template #default="{ row }">
                    <el-link
                      type="primary"
                      :underline="false"
                      @click="jumpToEntity((row as EntityRelationLink).other?.id ?? '', (row as EntityRelationLink).other?.name ?? '')"
                    >
                      {{ (row as EntityRelationLink).other?.name ?? "—" }}
                    </el-link>
                    —{{ predicateLabel((row as EntityRelationLink).predicate) }}→
                    <strong>{{ entityDetail.entity.name }}</strong>
                    <el-tag v-if="(row as EntityRelationLink).bidirectional" size="small" type="warning" style="margin-left: 6px">
                      双向
                    </el-tag>
                    <el-tag v-if="(row as EntityRelationLink).locked" size="small" type="danger" style="margin-left: 4px">
                      已锁定
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="极性" width="110">
                  <template #default="{ row }">
                    <el-tag size="small" :type="polarityTag((row as EntityRelationLink).polarity).type">
                      {{ polarityTag((row as EntityRelationLink).polarity).text }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column align="right" label="支持/置信" width="110">
                  <template #default="{ row }">
                    {{ (row as EntityRelationLink).support_count }} / {{ (row as EntityRelationLink).confidence.toFixed(2) }}
                  </template>
                </el-table-column>
                <el-table-column label="证据" min-width="240">
                  <template #default="{ row }">
                    <div v-if="(row as EntityRelationLink).evidence.length === 0" class="hint">无</div>
                    <div
                      v-for="(ev, i) in (row as EntityRelationLink).evidence.slice(0, 2)"
                      :key="i"
                      class="hint"
                    >
                      {{ evidenceLabel(ev) }}
                    </div>
                  </template>
                </el-table-column>
                <el-table-column v-if="isAdmin" label="操作" width="150">
                  <template #default="{ row }">
                    <el-button
                      link
                      size="small"
                      @click="toggleRelationLock((row as EntityRelationLink).relation_id, !(row as EntityRelationLink).locked)"
                    >
                      {{ (row as EntityRelationLink).locked ? "解锁" : "锁定" }}
                    </el-button>
                    <el-button
                      link
                      type="danger"
                      size="small"
                      @click="removeRelation((row as EntityRelationLink).relation_id)"
                    >
                      删除
                    </el-button>
                  </template>
                </el-table-column>
                <template #empty><EmptyState compact description="无反向链接" /></template>
              </el-table>

              <template v-if="entityBacklinks && entityBacklinks.backlinks.length > 0">
                <el-divider content-position="left">反向链接来源汇总（按实体聚合）</el-divider>
                <el-table :data="entityBacklinks.backlinks" size="small">
                  <el-table-column label="来源实体" min-width="220">
                    <template #default="{ row }">
                      <el-link
                        type="primary"
                        :underline="false"
                        @click="jumpToEntity((row as BacklinkGroup).entity.id, (row as BacklinkGroup).entity.name)"
                      >
                        {{ (row as BacklinkGroup).entity.name }}
                      </el-link>
                      <el-tag v-if="(row as BacklinkGroup).bidirectional" size="small" type="warning" style="margin-left: 6px">
                        双向
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column align="right" label="关系数" width="90">
                    <template #default="{ row }">{{ (row as BacklinkGroup).relation_count }}</template>
                  </el-table-column>
                  <el-table-column label="来源类型" width="120">
                    <template #default="{ row }">
                      {{ ENTITY_TYPE_LABELS[(row as BacklinkGroup).entity.type] ?? (row as BacklinkGroup).entity.type }}
                    </template>
                  </el-table-column>
                </el-table>
              </template>

              <template v-if="profile">
                <el-divider content-position="left">材料画像（推理式连接）</el-divider>
                <el-descriptions :column="4" border size="small">
                  <el-descriptions-item label="材料">{{ profile.material }}</el-descriptions-item>
                  <el-descriptions-item label="工艺">{{ profile.processes.length }} 项</el-descriptions-item>
                  <el-descriptions-item label="参数">{{ profile.parameters.length }} 项</el-descriptions-item>
                  <el-descriptions-item label="缺陷/性能">{{ profile.defects.length }} / {{ profile.properties.length }} 项</el-descriptions-item>
                </el-descriptions>
              </template>

              <template v-if="isAdmin">
                <el-divider content-position="left">人工锁定（重建图谱后保留）</el-divider>
                <el-form :inline="true" size="small">
                  <el-form-item label="锁定说明">
                    <el-input v-model="lockNote" placeholder="可选，如「已人工核对命名」" style="width: 260px" />
                  </el-form-item>
                  <el-form-item>
                    <el-button
                      v-if="!entityDetail.entity.locked"
                      type="warning"
                      :loading="entityBusy"
                      @click="toggleEntityLock(true)"
                    >
                      锁定该实体
                    </el-button>
                    <el-button v-else :loading="entityBusy" @click="toggleEntityLock(false)">
                      解锁该实体
                    </el-button>
                  </el-form-item>
                </el-form>
                <p class="hint">
                  锁定后：重建图谱保留该实体的存在与人工名称/属性（提及与文献计数按新语料重新累计）；
                  关系的锁定请在下方链接行的「锁」按钮操作，锁定关系两端实体也需锁定才能保留。
                </p>

                <el-divider content-position="left">实体维护（管理员，全部写审计）</el-divider>
                <el-form label-width="120px" size="small">
                  <el-form-item label="实体名称">
                    <el-input v-model="editForm.display_name" style="max-width: 320px" />
                  </el-form-item>
                  <el-form-item label="属性 JSON">
                    <el-input v-model="editForm.attributesText" type="textarea" :rows="3" />
                  </el-form-item>
                  <el-form-item>
                    <el-button type="primary" :loading="entityBusy" @click="saveEntityEdit">保存修改</el-button>
                    <el-button type="danger" :loading="entityBusy" @click="removeEntity">删除实体</el-button>
                  </el-form-item>
                </el-form>

                <el-divider content-position="left">新增链接（可同时建立反向链接 → 双向）</el-divider>
                <el-form :inline="true" size="small">
                  <el-form-item label="目标实体 ID">
                    <el-input v-model="relationForm.target_id" placeholder="从列表「设为链接目标」" style="width: 280px" />
                  </el-form-item>
                  <el-form-item label="谓词">
                    <el-select v-model="relationForm.predicate" style="width: 150px">
                      <el-option
                        v-for="(label, value) in PREDICATE_LABELS"
                        :key="value"
                        :label="`${label}（${value}）`"
                        :value="value"
                      />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="极性">
                    <el-select v-model="relationForm.polarity" style="width: 130px">
                      <el-option label="中性" :value="0" />
                      <el-option label="提升/加剧" :value="1" />
                      <el-option label="降低/抑制" :value="-1" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="说明">
                    <el-input v-model="relationForm.note" placeholder="可选，如依据文献结论" style="width: 220px" />
                  </el-form-item>
                  <el-form-item>
                    <el-checkbox v-model="relationForm.createReverse">同时创建反向链接</el-checkbox>
                  </el-form-item>
                  <el-form-item v-if="relationForm.createReverse" label="反向极性">
                    <el-select v-model="relationForm.reversePolarity" style="width: 130px">
                      <el-option label="中性" :value="0" />
                      <el-option label="提升/加剧" :value="1" />
                      <el-option label="降低/抑制" :value="-1" />
                    </el-select>
                  </el-form-item>
                  <el-form-item>
                    <el-button type="primary" :loading="entityBusy" @click="addRelation">创建链接</el-button>
                  </el-form-item>
                </el-form>
                <p class="hint">反向链接的极性需独立判断（例如「扫描速度↑加剧球化」与「球化↑限制扫描速度上限」极性相反）。</p>

                <el-divider content-position="left">合并实体（把源实体并入当前实体）</el-divider>
                <el-form :inline="true" size="small">
                  <el-form-item label="源实体 ID">
                    <el-input v-model="mergeSourceId" placeholder="要并入当前实体的实体 ID" style="width: 300px" />
                  </el-form-item>
                  <el-form-item label="说明">
                    <el-input v-model="mergeNote" placeholder="可选，如「同一材料的不同写法」" style="width: 240px" />
                  </el-form-item>
                  <el-form-item>
                    <el-button :loading="entityBusy" @click="mergeIntoCurrent">合并到当前实体</el-button>
                  </el-form-item>
                </el-form>
                <p class="hint">
                  仅允许合并同类型实体；重复关系会自动去重并并入支持度。合并会登记「合并映射」并自动锁定目标实体，
                  使该合并跨「重建图谱」持续生效（可在下方映射列表中取消）。
                </p>
              </template>
            </template>
            <p v-else-if="!detailLoading" class="hint">
              在上方实体列表点击「打开」进入实体模块，查看正向链接与反向链接（双向链接可互相跳转）
            </p>
          </div>

          <el-divider content-position="left">参数影响聚合</el-divider>
          <el-form :inline="true">
            <el-form-item label="参数">
              <el-input v-model="effectsKeyword" placeholder="如：扫描速度" style="width: 180px" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" @click="loadEffects">查询影响</el-button>
            </el-form-item>
          </el-form>
          <template v-if="effects">
            <p class="hint">{{ effects.note }}</p>
            <pre class="reason">{{ JSON.stringify({ 缺陷影响: effects.defects, 性能影响: effects.properties }, null, 2) }}</pre>
          </template>

          <el-divider content-position="left">路径查询（图谱推理，≤3 跳）</el-divider>
          <el-form :inline="true">
            <el-form-item label="起点 ID">
              <el-input v-model="pathSourceId" placeholder="从实体列表设定" style="width: 280px" />
            </el-form-item>
            <el-form-item label="终点 ID">
              <el-input v-model="pathTargetId" placeholder="从实体列表设定" style="width: 280px" />
            </el-form-item>
            <el-form-item label="最大跳数">
              <el-input-number v-model="pathMaxHops" :min="1" :max="6" style="width: 100px" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="pathsLoading" @click="loadPaths">查询路径</el-button>
            </el-form-item>
          </el-form>
          <el-table v-if="paths.length > 0" :data="paths" border size="small">
            <el-table-column align="right" label="跳数" width="80">
              <template #default="{ row }">{{ (row as PathResult).hops }}</template>
            </el-table-column>
            <el-table-column label="路径" min-width="400">
              <template #default="{ row }">
                <span class="mono">{{ (row as PathResult).path.join(" → ") }}</span>
              </template>
            </el-table-column>
            <template #empty><EmptyState compact description="未找到路径" /></template>
          </el-table>
        </el-card>

        <el-card v-if="isAdmin" class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">合并映射（重建图谱后自动套用）</span>
            <el-button size="small" :loading="entityBusy" @click="loadMergeMappings">刷新</el-button>
          </div>
          <p class="hint" style="margin-bottom: 8px">
            每次人工合并都会登记一条「source 名称 → target 名称」映射：重建图谱重新抽出同名 source 时，
            系统会自动把它并回目标实体，避免合并成果被重建抹掉。取消映射后不再自动合并。
          </p>
          <el-table :data="mergeMappings" size="small">
            <el-table-column label="源实体（被合并）" min-width="200">
              <template #default="{ row }">{{ (row as MergeMapping).source_display_name }}</template>
            </el-table-column>
            <el-table-column label="目标实体（保留）" min-width="200">
              <template #default="{ row }">{{ (row as MergeMapping).target_display_name }}</template>
            </el-table-column>
            <el-table-column label="类型" width="110">
              <template #default="{ row }">
                {{ ENTITY_TYPE_LABELS[(row as MergeMapping).entity_type] ?? (row as MergeMapping).entity_type }}
              </template>
            </el-table-column>
            <el-table-column label="说明" min-width="160">
              <template #default="{ row }">{{ (row as MergeMapping).note ?? "—" }}</template>
            </el-table-column>
            <el-table-column label="登记时间" width="170">
              <template #default="{ row }">{{ formatDateTime((row as MergeMapping).created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="110">
              <template #default="{ row }">
                <el-button link type="danger" size="small" @click="removeMergeMapping(row as MergeMapping)">
                  取消映射
                </el-button>
              </template>
            </el-table-column>
            <template #empty><EmptyState compact description="暂无合并映射：在实体详情中执行「合并到当前实体」会自动登记" /></template>
          </el-table>
        </el-card>

        <el-dialog v-model="newEntityVisible" title="新建图谱实体（管理员）" width="min(92%, 520px)">
          <el-form label-width="100px">
            <el-form-item label="实体类型">
              <el-select v-model="newEntityForm.entity_type" style="width: 100%">
                <el-option
                  v-for="(label, value) in ENTITY_TYPE_LABELS"
                  :key="value"
                  :label="label"
                  :value="value"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="实体名称">
              <el-input v-model="newEntityForm.display_name" placeholder="如：Ti-6Al-4V" />
            </el-form-item>
            <el-form-item label="属性 JSON">
              <el-input v-model="newEntityForm.attributesText" type="textarea" :rows="3" />
            </el-form-item>
          </el-form>
          <p class="hint">同类型下同名实体已存在时会返回冲突并给出已有实体 ID，请改用「合并实体」。</p>
          <template #footer>
            <el-button @click="newEntityVisible = false">取消</el-button>
            <el-button type="primary" :loading="entityBusy" @click="createEntity">创建</el-button>
          </template>
        </el-dialog>
      </el-tab-pane>

      <!-- 关系图（D-1）：只渲染后端子图，前端不做二次聚合 -->
      <el-tab-pane label="图谱视图" name="graphview" lazy>
        <el-card class="page-card" shadow="never">
          <!-- 图谱面板默认按 100vh-244px 算高度，那是「只有页签条」的情形；
               本页顶部还有一张说明卡（约 80px），照默认值会顶出 137px 滚动条。 -->
          <GraphPanel class="domain-graph" />
        </el-card>
      </el-tab-pane>

      <!-- 实验方案 -->
      <el-tab-pane label="实验方案" name="plans">
        <el-card class="page-card" shadow="never">
          <h3 class="card-title">按目标性能推荐参数组合</h3>
          <p class="hint" style="margin-bottom: 12px">
            推荐基于文献证据聚合（非物理仿真）；证据不足时后端明确拒绝（409），不会编造参数。
          </p>
          <el-form :inline="true">
            <el-form-item label="目标性能">
              <el-input v-model="planForm.target_property" placeholder="如：致密度 / 抗拉强度" style="width: 180px" />
            </el-form-item>
            <el-form-item label="目标值">
              <el-input-number v-model="planForm.target_value" :min="0" :step="0.5" style="width: 130px" />
            </el-form-item>
            <el-form-item label="材料">
              <el-input v-model="planForm.material" placeholder="可选，如 Ti-6Al-4V" style="width: 160px" />
            </el-form-item>
            <el-form-item label="参数组合数">
              <el-input-number v-model="planForm.max_values" :min="1" :max="50" style="width: 110px" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="recommending" @click="recommendPlan">生成推荐</el-button>
            </el-form-item>
          </el-form>

          <template v-if="planDetail">
            <el-divider content-position="left">方案详情</el-divider>
            <el-descriptions :column="4" border size="small">
              <el-descriptions-item label="目标">{{ planDetail.target_property }} {{ planDetail.target_value ?? "" }}（{{ planDetail.target_direction }}）</el-descriptions-item>
              <el-descriptions-item label="材料">{{ planDetail.material ?? "—" }}</el-descriptions-item>
              <el-descriptions-item label="支持证据">{{ planDetail.support_count }} 条</el-descriptions-item>
              <el-descriptions-item label="置信度">{{ pct(planDetail.confidence) }}</el-descriptions-item>
              <el-descriptions-item label="状态">
                <el-tag size="small" :type="planDetail.status === 'evaluated' ? 'success' : 'info'">
                  {{ planDetail.status === "evaluated" ? `已评估（${planDetail.feasibility_score} 分）` : "待评估" }}
                </el-tag>
              </el-descriptions-item>
              <el-descriptions-item label="评估说明">{{ planDetail.evaluation_note ?? "—" }}</el-descriptions-item>
              <el-descriptions-item label="创建时间">{{ formatDateTime(planDetail.created_at) }}</el-descriptions-item>
              <el-descriptions-item label="方案 ID">
                <span class="mono">{{ planDetail.id }}</span>
              </el-descriptions-item>
            </el-descriptions>
            <p v-if="planDetail.caveats" class="hint">注意事项：{{ planDetail.caveats }}</p>
            <el-divider content-position="left">推荐参数组合</el-divider>
            <pre class="reason">{{ JSON.stringify(planDetail.combinations, null, 2) }}</pre>
            <el-divider content-position="left">文献证据</el-divider>
            <pre class="reason">{{ JSON.stringify(planDetail.evidence, null, 2) }}</pre>

            <el-divider content-position="left">人工可行性评估（5 分制，≥4 视为可行）</el-divider>
            <el-form :inline="true">
              <el-form-item label="评分">
                <el-rate v-model="evaluateForm.feasibility_score" :max="5" show-score />
              </el-form-item>
              <el-form-item label="说明">
                <el-input v-model="evaluateForm.note" placeholder="评估依据（可选）" style="width: 300px" />
              </el-form-item>
              <el-form-item>
                <el-button type="primary" @click="submitEvaluation">提交评估</el-button>
              </el-form-item>
            </el-form>
          </template>
        </el-card>

        <el-card class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">方案列表</span>
            <el-tag v-if="planStats" size="small" type="info">
              共 {{ planStats.total }} 个｜已评估 {{ planStats.evaluated }}｜可行率 {{ pct(planStats.feasible_rate) }}（目标 {{ pct(planStats.target_rate) }}）
            </el-tag>
            <el-button size="small" :loading="plansLoading" @click="loadPlans">刷新</el-button>
          </div>
          <p v-if="planStats" class="hint" style="margin-bottom: 8px">{{ planStats.note }}</p>
          <el-table v-loading="plansLoading" :data="plans" size="small">
            <el-table-column label="目标" min-width="180">
              <template #default="{ row }">
                {{ (row as ExperimentPlan).target_property }} {{ (row as ExperimentPlan).target_value ?? "" }}
                <span class="hint">（{{ (row as ExperimentPlan).material ?? "不限材料" }}）</span>
              </template>
            </el-table-column>
            <el-table-column label="证据/置信" width="110">
              <template #default="{ row }">{{ (row as ExperimentPlan).support_count }} / {{ pct((row as ExperimentPlan).confidence) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="(row as ExperimentPlan).status === 'evaluated' ? 'success' : 'info'">
                  {{ (row as ExperimentPlan).status === "evaluated" ? `已评估 ${(row as ExperimentPlan).feasibility_score} 分` : "待评估" }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="创建时间" width="170">
              <template #default="{ row }">{{ formatDateTime((row as ExperimentPlan).created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="openPlan(row as ExperimentPlan)">详情</el-button>
              </template>
            </el-table-column>
            <template #empty><EmptyState compact description="暂无方案：请在上方生成推荐" /></template>
          </el-table>
        </el-card>
      </el-tab-pane>

      <!-- 本体词表 -->
      <el-tab-pane label="本体词表" name="ontology" lazy>
        <el-card class="page-card" shadow="never">
          <!-- 两套本体并存，一次只显示一套：13 个折叠项堆在一起会顶出屏幕 -->
          <div class="ontology-switch">
            <el-radio-group v-model="ontologyTab" size="small">
              <el-radio-button value="material">材料本体（{{ materialTermTotal }} 条）</el-radio-button>
              <el-radio-button value="finance">金融本体（{{ financeTermTotal }} 条）</el-radio-button>
            </el-radio-group>
            <span class="hint">{{ ontologyStatsText }}</span>
          </div>

          <template v-if="ontologyTab === 'material'">
            <p class="hint" style="margin-bottom: 10px">
              受控词表全量内容（供核对抽取覆盖范围），覆盖 91 篇材料科学文献
            </p>
            <el-collapse v-if="ontology">
              <el-collapse-item
                v-for="(terms, category) in ontology.terms"
                :key="category"
                :title="`${CATEGORY_LABELS[category] ?? category}（${terms.length}）`"
                :name="category"
              >
                <el-table :data="terms" size="small">
                  <el-table-column label="规范名" prop="canonical" width="180" />
                  <el-table-column label="别名" min-width="300">
                    <template #default="{ row }">
                      <el-tag v-for="alias in asTerm(row).aliases" :key="alias" size="small" style="margin-right: 4px">
                        {{ alias }}
                      </el-tag>
                      <span v-if="asTerm(row).aliases.length === 0">—</span>
                    </template>
                  </el-table-column>
                </el-table>
              </el-collapse-item>
            </el-collapse>
            <p v-else class="hint">加载中…</p>
          </template>

          <template v-else>
            <p class="hint" style="margin-bottom: 10px">
              覆盖 106 篇金融经济文献。材料本体对这批文献抽出 0 个实体，所以单独建一套，
              按文献学科标签分流；结构与材料本体并行，互不干扰。
            </p>
            <el-collapse v-if="ontology?.finance">
              <el-collapse-item
                v-for="(terms, category) in ontology.finance.terms"
                :key="category"
                :title="`${FINANCE_CATEGORY_LABELS[category] ?? category}（${terms.length}）`"
                :name="`fin-${category}`"
              >
                <el-table :data="terms" size="small">
                  <el-table-column label="规范名" prop="canonical" width="180" />
                  <el-table-column label="别名（中英）" min-width="300">
                    <template #default="{ row }">
                      <el-tag v-for="alias in asTerm(row).aliases" :key="alias" size="small" style="margin-right: 4px">
                        {{ alias }}
                      </el-tag>
                      <span v-if="asTerm(row).aliases.length === 0">—</span>
                    </template>
                  </el-table-column>
                </el-table>
              </el-collapse-item>
            </el-collapse>
            <p v-else class="hint">加载中…</p>
          </template>
        </el-card>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.domain-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
  min-height: 0;
}

/* 页头与口径说明不参与压缩 */
.domain-page > .page-head {
  margin-bottom: 0;
}

.domain-hint {
  flex: 0 0 auto;
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

.domain-head {
  flex: 0 0 auto;
}

/* 页签占满剩余高度。四环都要写，少一环里面的卡片就会把整页顶出去：
   .domain-tabs(flex:1) → .el-tabs__content(flex:1) → 内容自己滚 */
.domain-tabs {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.domain-tabs :deep(.el-tabs__header) {
  flex: 0 0 auto;
  margin-bottom: 0;
}

.domain-tabs :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-top: 4px;
  /* 底部留 8px：滚到底时最后一张卡不会正好压在视口下沿，
     看起来才像"内容到底了"，而不是"被切断了"。 */
  padding-bottom: 8px;
}

/* 本页比 GraphView 多一张页头说明卡，所以图谱要再矮一截。
   实测：默认 100vh-244px 在本页溢出 137px；改 324 后仍溢出 57px。
   最终取 384（多的 3px 是容差，避免 1px 亚像素误差又冒出滚动条）。
   **这个数只能用实测得出，别按注释推算** —— 上一版就是按估算写错的。
   2026-11-20 · P0-4：.layout__main 顶部内边距 24→32，384 同步 +8 改 392。
   再改顶部内边距时，这里必须跟着加同样的差值。 */
.domain-graph {
  /* 内容区可滚之后，calc 的结果不再是"页面剩多少"，
     而是"视口高减去一堆固定值"。加 420 的下限，
     避免窗口一矮图谱被压成一条。 */
  --kg-height: max(420px, calc(100vh - 392px));
}

.hint {
  font-size: 12px;
  color: var(--scia-text-muted);
}

/* 本体词表切换条：左边切两套词表，右边一行词量摘要 */
.ontology-switch {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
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
  border-top: 1px solid #f0f1f3;
}

.quality-charts__ring {
  position: relative;
  text-align: center;
}

.quality-charts__caption {
  display: block;
  margin-top: -6px;
  font-size: 12px;
  color: var(--scia-text-muted);
}

.quality-chart {
  width: 100%;
  height: 160px;
}

.quality-chart--bar {
  height: 170px;
}

@media (max-width: 768px) {
  .quality-charts {
    grid-template-columns: 1fr;
    gap: 8px;
  }
}

.mono {
  font-family: "Consolas", "Courier New", monospace;
  font-size: 12px;
  word-break: break-all;
}

.reason {
  margin: 12px 0 0;
  padding: 10px 12px;
  background: var(--scia-surface-sunken);
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 260px;
  overflow: auto;
}


</style>
