<script setup lang="ts">
/**
 * 领域知识 · 「知识图谱」页签（S2-2 拆分，2026-11-22）。
 *
 * 从 DomainView（1840 行）整块搬出来的第一大块：图谱规模、实体模块
 * （详情 / 双向链接 / 合并 / 人工锁定）、参数影响聚合、路径查询、
 * 合并映射。搬的时候只保留了父组件对它的唯一依赖 —— `failLoad`：
 * 图谱统计加载失败要显示在页头那个常驻 LoadErrorAlert 上，而 alert
 * 由父组件统一渲染（它同时覆盖四个页签的数据）。
 *
 * 其余数据（实体、链接、映射、路径）全部自治，父组件不再持有。
 */
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import {
  apiBuildGraph,
  apiCreateEntity,
  apiCreateRelation,
  apiDeleteEntity,
  apiDeleteMergeMapping,
  apiDeleteRelation,
  apiEntityBacklinks,
  apiEntityDetail,
  apiEntityLinks,
  apiFindPaths,
  apiGraphStats,
  apiListMergeMappings,
  apiLockEntity,
  apiLockRelation,
  apiMaterialProfile,
  apiMergeEntity,
  apiParameterEffects,
  apiSearchEntities,
  apiUpdateEntity,
} from "@/api/domain";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import { useAuthStore } from "@/stores/auth";
import type {
  BacklinkGroup,
  DomainEntityType,
  EntityBacklinks,
  EntityDetail,
  EntityLinks,
  EntityRelationLink,
  GraphEntity,
  GraphStats,
  MaterialProfile,
  MergeMapping,
  ParameterEffects,
  PathResult,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { clampPageOrNull, pageOffset } from "@/utils/paging";

const props = defineProps<{
  /** 父组件 useLoadError().failLoad —— 统计失败要出现在页头常驻 alert 上 */
  failLoad: (error: unknown, fallback?: string) => void;
}>();

const auth = useAuthStore();
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");

function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

// **三套**本体并存：材料（material…property_value）+ 金融（policy…method）
// + 通用（research_object…factor，B9-9 起）。
//
// 金融那套按「制度 → 市场 → 主体 → 结果，机制与理论做解释层」设计，
// 所以标签用研究范式里的叫法，不用泛泛的「实体类型」。
//
// 通用那套刻意用**研究论文的骨架**命名（研究对象/方法/数据/结论/指标/影响因素）——
// 它对任何学科都成立，所以标签要足够抽象，不能带学科色彩。
//
// 漏加映射不会报错，只是界面显示英文 id（如 research_object）——
// 看起来像"没翻译"，实际上是漏配。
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
  // ---- 通用本体（任何学科）
  research_object: "研究对象",
  data: "数据",
  finding: "结论",
  metric: "指标",
  factor: "影响因素",
};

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
    props.failLoad(error, "加载图谱统计失败");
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

/** 实体列表分页（2026-12-09）。原先写死 limit: 100，209 个实体里 109 个不可达。 */
const ENTITY_PAGE_SIZE = 20;
const entityPage = ref(1);
const entityTotal = ref(0);

async function loadEntities(): Promise<void> {
  entitiesLoading.value = true;
  try {
    const paged = await apiSearchEntities({
      keyword: entityQuery.keyword || undefined,
      entity_type: entityQuery.entity_type || undefined,
      offset: pageOffset(entityPage.value, ENTITY_PAGE_SIZE),
      limit: ENTITY_PAGE_SIZE,
    });
    entities.value = paged.items;
    entityTotal.value = paged.total;
    // 越界保护：换筛选后当前页可能超出范围，退到最后一页（判定见 utils/paging.ts）
    const back = clampPageOrNull(entityPage.value, paged.total, ENTITY_PAGE_SIZE);
    if (back !== null) {
      entityPage.value = back;
      await loadEntities();
    }
  } catch (error) {
    ElMessage.error(errMsg(error, "检索实体失败"));
  } finally {
    entitiesLoading.value = false;
  }
}

/** 换筛选条件回第 1 页 —— 否则停在第 3 页看到"筛完是空的"。 */
async function reloadEntities(): Promise<void> {
  entityPage.value = 1;
  await loadEntities();
}

/**
 * 空态文案分两种（C3，同 `DomainExtractionTab`）。
 *
 * 「筛不出东西」和「压根没建过图」都会显示空表格，但下一步动作完全不同：
 * 前者清空筛选就有，后者要去做建图。写死成后者会把用户支去跑一次 5 分钟的分析。
 */
const entityFilterActive = computed<boolean>(
  () => entityQuery.keyword.trim() !== "" || entityQuery.entity_type !== "",
);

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

onMounted(async () => {
  // 原来这两批请求由父组件 onMounted 一起发；拆开后各自发各自的，
  // 仍然是并发（子组件与父组件在同一轮挂载里），顺序与拆前一致。
  await Promise.all([loadGraphStats(), loadEntities()]);
  if (isAdmin.value) {
    await loadMergeMappings();
  }
});
</script>

<template>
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
              @change="reloadEntities"
            />
            <el-select v-model="entityQuery.entity_type" placeholder="全部类型" clearable style="width: 140px" @change="reloadEntities">
              <el-option
                v-for="(label, value) in ENTITY_TYPE_LABELS"
                :key="value"
                :label="label"
                :value="value"
              />
            </el-select>
            <el-button size="small" :loading="entitiesLoading" @click="reloadEntities">检索</el-button>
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
            <template #empty>
              <EmptyState
                compact
                :description="entityFilterActive ? '没有符合条件的实体' : '暂无实体：请先完成领域分析与建图'"
                :hint="entityFilterActive ? '清空关键字或把类型切回「全部」' : '建图会从文献抽实体与关系'"
                :tone="entityFilterActive ? 'search' : 'document'"
              />
            </template>
          </el-table>
          <!-- 服务端分页：图谱 209 个实体，写死 limit=100 时 109 个检索不到 -->
          <div class="pager-row">
            <span class="hint">共 {{ entityTotal }} 个实体</span>
            <el-pagination
              v-model:current-page="entityPage"
              :page-size="ENTITY_PAGE_SIZE"
              :total="entityTotal"
              layout="prev, pager, next, jumper"
              size="small"
              background
              @current-change="loadEntities"
            />
          </div>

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
              <el-input-number v-model="pathMaxHops" aria-label="路径最大跳数" :min="1" :max="6" style="width: 100px" />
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
            <template #empty><EmptyState compact description="这两个实体之间没有通路" hint="换一对起点与终点；若刚建完图，先点「刷新」让最新关系进来" /></template>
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
</template>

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

<style scoped>
/* 只带页签内部用得到的公共原子样式。这份文件原来是 views/domain-view.css 里
   的一部分，scoped 下子组件拿不到父组件的 data-v，必须在这里复制一份；
   父组件那份继续给抽取 / 方案 / 本体页签用。 */
.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.mono {
  font-family: "Consolas", "Courier New", monospace;
  font-size: 11.5px;
  word-break: break-all;
}

.reason {
  margin: 12px 0 0;
  padding: 10px 12px;
  background: var(--scia-surface-sunken);
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 260px;
  overflow: auto;
}
</style>
