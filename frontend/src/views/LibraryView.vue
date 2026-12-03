<script setup lang="ts">
import { ElMessage, ElMessageBox, type UploadRequestOptions } from "element-plus";
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";

import WorkTrace from "@/components/WorkTrace.vue";
import { useElementWidth } from "@/composables/useElementWidth";
import { densityOf } from "@/utils/tableDensity";
import {
  apiBatchSetProject,
  apiCitationExpand,
  apiCreateProject,
  apiDeleteDocument,
  apiDeleteProject,
  apiListProjects,
  apiUpdateProject,
  apiMergeDocuments,
  apiDocumentStats,
  apiExportCitations,
  apiImportDocuments,
  apiListDocuments,
  type DocumentStats,
  apiTopicClusters,
  apiUpdateDocument,
  apiUploadDocument,
} from "@/api/library";
import { ApiRequestError } from "@/api/http";
import { useRequestGuard } from "@/composables/useRequestGuard";
import { useUndoable } from "@/composables/useUndoable";
import {
  DUPLICATE_REASON_LABELS,
  SOURCE_LABELS,
  resolveDocumentScope,
  type DocumentScopeDisplay,
} from "@/constants/labels";
import type {
  CitationCandidate,
  ResearchProject,
  CitationExpandResult,
  DocumentItem,
  DocumentSource,
  DocumentVisibility,
  ImportResult,
  TopicClusterResult,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { saveBlob } from "@/utils/download";

import EmptyState from "@/components/EmptyState.vue";
import DuplicateScanDialog from "@/components/DuplicateScanDialog.vue";
import DossierExportDialog from "@/components/DossierExportDialog.vue";
import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import { useAuthStore } from "@/stores/auth";

const router = useRouter();
/** 「可见范围」列要判断「这条是不是我传的」，需要当前用户 id。 */
const auth = useAuthStore();
const loading = ref(false);
const rowsEnter = ref(false);
const submitting = ref(false);
const rows = ref<DocumentItem[]>([]);
const total = ref(0);

/* ---------------- 存量比例条（A4）----------------
 *
 * ## 为什么要它
 *
 * 学生看文献库只会看到一长串标题和「共 198 篇」。198 这个数不表达任何积累感 ——
 * 他不知道这 198 篇里有多少是能直接读的、有多少是他标过的。
 *
 * 用一根 6px 的横条把「有全文 10 / 198」画出来，同一块面积随数量增长，
 * 比纯数字更有感。**只用存量，不做「本周 +12」** —— 那是打卡，会把科研变游戏。
 * 而且演示库的文献是同一天灌的，任何增量都会算成 +198。
 */
const stats = ref<DocumentStats | null>(null);
/** 列表加载失败的原因。空串表示没出错 */
const loadError = ref("");

/** 有全文占比，0—100 的整数。分母为 0 时返回 0。 */
const filePercent = computed<number>(() => {
  const s = stats.value;
  if (s === null || s.total === 0) return 0;
  return Math.round((s.with_file / s.total) * 100);
});

async function loadStats(): Promise<void> {
  try {
    stats.value = await apiDocumentStats();
  } catch {
    // 统计失败不影响列表本身，静默降级为不显示这条
    stats.value = null;
  }
}

/* ---------------- A-2 引文滚雪球 / A-3 主题聚类 ---------------- */
/** P3-⑱：批量归属的撤销走「立即执行 + 反向请求」 */
const undoable = useUndoable();
const selectedIds = ref<string[]>([]);
/* 选中的行对象。`selectedIds` 只有 id，而合并要显示标题让用户确认
   "哪一篇当主记录"—— 只有 id 是不够的，所以额外留一份对象。 */
const selectedRows = ref<DocumentItem[]>([]);

/* 合并重复文献（2026-11-27 补的前端入口）。
 *
 * 后端 `/library/documents/{id}/merge` 与 `apiMergeDocuments` 一直存在，
 * 但界面只在疑似重复提示里写了「可在列表中手动合并」——**而列表里没有合并功能**。
 * 这属于"文案承诺了不存在的操作"，比没有功能更糟。
 *
 * ## 为什么让用户选主记录，而不是默认第一篇
 *
 * 合并会**删除**被合并的条目（内容并进目标，id 只留目标那一个）。
 * 如果默认"第一篇当主"，而用户点选顺序和想保留的那篇不一致，
 * 他丢掉的是自己引用的那个 id —— 快照救不回来（文献没有快照）。
 * 所以用 radio 显式选，多花一次点击换掉一次不可逆错误。
 */
const mergeDialog = reactive({
  visible: false,
  targetId: "",
  rows: [] as DocumentItem[],
  running: false,
});

/** 全库查重对话框（B3）。合并成功后要刷新列表，那条记录已经不存在了。 */
const dedupScanVisible = ref(false);

/**
 * 阅读材料包导出（C3）。
 *
 * 入口只在**选了文献之后**出现：没选就点导出，用户还得先在弹窗里被拒绝一次。
 * 与「合并 N 篇」同一形态（也是选中后才出现）。
 */
const dossierVisible = ref(false);

function openMerge(): void {
  const picked = selectedRows.value;
  if (picked.length < 2) {
    ElMessage.warning("至少选中 2 篇才能合并");
    return;
  }
  mergeDialog.rows = [...picked];
  mergeDialog.targetId = picked[0]?.id ?? "";
  mergeDialog.visible = true;
}

async function runMerge(): Promise<void> {
  const target = mergeDialog.rows.find((item) => item.id === mergeDialog.targetId);
  if (!target) return;
  const sources = mergeDialog.rows.filter((item) => item.id !== target.id);
  if (sources.length === 0) {
    ElMessage.warning("请选择一篇作为主记录，其余才会被合并进来");
    return;
  }
  try {
    await ElMessageBox.confirm(
      `以《${target.title}》为主记录，把另外 ${sources.length} 篇合并进来。` +
        "被合并的条目会被删除（标签与摘录并入主记录），此操作不可撤销。",
      "合并重复文献",
      { type: "warning", confirmButtonText: "确认合并", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  mergeDialog.running = true;
  try {
    await apiMergeDocuments(
      target.id,
      sources.map((item) => item.id),
    );
    ElMessage.success(`已把 ${sources.length} 篇合并进《${target.title}》`);
    mergeDialog.visible = false;
    selectedIds.value = [];
    selectedRows.value = [];
    await Promise.all([load(), loadStats()]);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "合并失败");
  } finally {
    mergeDialog.running = false;
  }
}
const citationVisible = ref(false);
const citationLoading = ref(false);
const citationDirection = ref<"references" | "citations">("references");
const citationResult = ref<CitationExpandResult | null>(null);
const topicVisible = ref(false);
const topicLoading = ref(false);
const topicResult = ref<TopicClusterResult | null>(null);

/** 库里的学科标签。11.15 起库里有两个学科并存（会议决策 D-02：材料全留、金融追加），
 *  演示要在两秒内切到金融，所以把已知学科做成下拉选项，不用手打。 */
const SUBJECTS = ["金融经济", "材料科学"];

const query = reactive<{
  q: string;
  tag: string;
  starred: boolean;
  /** 研究方向：空串 = 全部，uuid = 某方向，"none" = 未分类 */
  project_id: string;
  page: number;
  page_size: number;
  /* 每页 6 条（2026-12-02 从 5 提到 6）。
   * 原来 5 条是「卡片 + 三条通栏」时代的结论：那时表格可视高 442，
   * 5 × 72 = 360 刚好装满。改轴—面骨架后页头/方向条/工具栏三条合成一条，
   * 实测表格容器 602px、行高 82px（含两行标题）→ (602 − 44 表头) / 82 ≈ 6.8，
   * 6 条能填满且末行完整，7 条会溢出。
   * 这一条不是"能放多少放多少"：留白过多会让表格读作「没画完」，
   * 而 6 条之后只剩 60px 余量，视觉上正好是「列表到此为止」。 */
}>({ q: "", tag: "", starred: false, project_id: "", page: 1, page_size: 6 });

/* ---------------- 研究方向（2026-11-22 文献库分区） ---------------- */

const projects = ref<ResearchProject[]>([]);
const uncategorized = ref(0);
const projectDialog = reactive({
  visible: false,
  mode: "create" as "create" | "edit",
  id: "",
  name: "",
  subject: "other" as "material" | "finance" | "other",
  description: "",
  /* v2：新建方向默认色改成中性灰。这个值会写进后端 projects.color，
     而 v2 里方向圆点已统一渲染成灰（见 layout.css 的 --dot-color）。
     默认给蓝只会让「新建的方向」在列表里多出一个孤立蓝点 ——
     与既有方向的灰点不一致，看起来像没渲染完。 */
  color: "#6b7178",
  saving: false,
});

/** 拉方向列表与各方向文献数。列表页每次改动归属后都要刷新 —— 数字是切换条的一部分。 */
async function loadProjects(): Promise<void> {
  try {
    const data = await apiListProjects();
    projects.value = data.items;
    uncategorized.value = data.uncategorized;
  } catch {
    // 方向加载失败不阻塞文献列表：退化成「只有全部」的切换条，用户仍能正常用文献库
    projects.value = [];
    uncategorized.value = 0;
  }
}

/** 切换方向：改筛选条件并回到第一页（第 3 页切方向后还停在第 3 页会看到空表）。 */
function selectProject(projectId: string): void {
  if (query.project_id === projectId) return;
  query.project_id = projectId;
  query.page = 1;
  void load();
}

/* v2：预设色全部退成中性灰阶。
 *
 * 原来给的是 6 个饱和色（蓝/青/绿/琥珀/紫/红），理由是「方向标识只需要能区分」。
 * 但那 6 个色在 v2 里已经不渲染了 —— 圆点统一走 CSS 的 --dot-color。
 * 保留 6 档灰阶是为了「后端仍有一个 color 字段、且不同方向写入不同值」，
 * 万一将来要做区分，数据层是现成的；同时不会再往库里塞饱和色。
 */
const PROJECT_COLORS = ["#6b7178", "#878e97", "#a5abb3", "#8a9098", "#767c84", "#999fa7"];

/** 弹窗里「删除」用的是当前编辑的对象；找不到就隐藏删除按钮。 */
const editingProject = computed<ResearchProject | null>(
  () => projects.value.find((item) => item.id === projectDialog.id) ?? null,
);

function openProjectDialog(mode: "create" | "edit", project?: ResearchProject): void {
  projectDialog.mode = mode;
  projectDialog.id = project?.id ?? "";
  projectDialog.name = project?.name ?? "";
  projectDialog.subject = (project?.subject as "material" | "finance" | "other") ?? "other";
  projectDialog.description = project?.description ?? "";
  projectDialog.color = project?.color ?? "#6b7178";
  projectDialog.visible = true;
}

async function saveProject(): Promise<void> {
  const name = projectDialog.name.trim();
  if (!name) {
    ElMessage.warning("方向名不能为空");
    return;
  }
  projectDialog.saving = true;
  try {
    if (projectDialog.mode === "create") {
      await apiCreateProject({
        name,
        subject: projectDialog.subject,
        description: projectDialog.description || null,
        color: projectDialog.color,
      });
      ElMessage.success("已新建研究方向");
    } else {
      await apiUpdateProject(projectDialog.id, {
        name,
        subject: projectDialog.subject,
        description: projectDialog.description || null,
        color: projectDialog.color,
      });
      ElMessage.success("已保存");
    }
    projectDialog.visible = false;
    await loadProjects();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败");
  } finally {
    projectDialog.saving = false;
  }
}

async function removeProject(project: ResearchProject): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除「${project.name}」后，其中 ${project.document_count} 篇文献会退回「未分类」，文献本身不会删除。`,
      "删除研究方向",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return; // 用户取消
  }
  try {
    const moved = await apiDeleteProject(project.id);
    if (query.project_id === project.id) {
      query.project_id = "";
      await load();
    }
    await loadProjects();
    ElMessage.success(`已删除，${moved} 篇文献退回未分类`);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

const importDialog = reactive<{
  visible: boolean;
  sourceType: DocumentSource;
  value: string;
  manualTitle: string;
  manualAuthors: string;
  manualYear: string;
  manualVenue: string;
  manualDoi: string;
  visibility: DocumentVisibility;
  tags: string[];
  /** 导入后归属的方向：空串 = 未分类 */
  projectId: string;
}>({
  visible: false,
  sourceType: "doi",
  value: "",
  manualTitle: "",
  manualAuthors: "",
  manualYear: "",
  manualVenue: "",
  manualDoi: "",
  visibility: "private",
  tags: [],
  projectId: "",
});

const resultDialog = reactive<{ visible: boolean; result: ImportResult | null }>({
  visible: false,
  result: null,
});

const editDialog = reactive<{ visible: boolean; target: DocumentItem | null }>({
  visible: false,
  target: null,
});

const editForm = reactive<{
  title: string;
  abstract: string;
  tags: string[];
  visibility: DocumentVisibility;
}>({ title: "", abstract: "", tags: [], visibility: "private" });

const sourceOptions: { label: string; value: DocumentSource }[] = [
  { label: "DOI（官方 Crossref 接口）", value: "doi" },
  { label: "链接（仅解析，不抓取页面）", value: "link" },
  { label: "BibTeX 文本", value: "bibtex" },
  { label: "手工录入", value: "manual" },
];

const visibilityOptions: { label: string; value: DocumentVisibility }[] = [
  { label: "仅自己", value: "private" },
  { label: "团队可见", value: "team" },
  { label: "公开", value: "public" },
];

const requestGuard = useRequestGuard();

async function load(): Promise<void> {
  const token = requestGuard.next();
  loading.value = true;
  loadError.value = "";
  try {
    const page = await apiListDocuments({
      q: query.q,
      tag: query.tag,
      starred: query.starred,
      // 空串 = 全部；"none" = 未分类（后端按字面量识别）
      project_id: query.project_id || undefined,
      page: query.page,
      page_size: query.page_size,
    });
    // 筛选/翻页连点时，先发的慢请求可能后到；只认最后一次发起的响应
    if (!requestGuard.isCurrent(token)) {
      return;
    }
    rows.value = page.items;
    total.value = page.total;
  } catch (error) {
    if (!requestGuard.isCurrent(token)) {
      return;
    }
    // 列表加载失败用页面内常驻 alert，不用 toast ——
    // toast 两秒消失，用户回来只看到空表，分不清"没数据"还是"接口挂了"
    loadError.value = error instanceof ApiRequestError ? error.message : "无法连接后端服务";
  } finally {
    // 过期请求不得动 loading 与入场动画，否则会提前关掉最新请求的加载态
    if (requestGuard.isCurrent(token)) {
      loading.value = false;
      await nextTick();
      rowsEnter.value = true;
      window.setTimeout(() => {
        rowsEnter.value = false;
      }, 700);
    }
  }
}

function search(): void {
  query.page = 1;
  void load();
}

function showResult(result: ImportResult): void {
  resultDialog.result = result;
  resultDialog.visible = true;
  void load();
}

function buildImportPayload() {
  const base = {
    visibility: importDialog.visibility,
    tags: importDialog.tags,
    // 空串不传：后端默认就是未分类
    project_id: importDialog.projectId || undefined,
  };
  if (importDialog.sourceType === "manual") {
    return {
      ...base,
      source_type: "manual" as const,
      items: [
        {
          title: importDialog.manualTitle.trim(),
          authors: importDialog.manualAuthors
            .split(/[,，;；]/)
            .map((item) => item.trim())
            .filter((item) => item !== ""),
          year: importDialog.manualYear ? Number(importDialog.manualYear) : null,
          venue: importDialog.manualVenue.trim() || null,
          doi: importDialog.manualDoi.trim() || null,
        },
      ],
    };
  }
  return { ...base, source_type: importDialog.sourceType, value: importDialog.value.trim() };
}

async function submitImport(): Promise<void> {
  if (importDialog.sourceType === "manual" && importDialog.manualTitle.trim() === "") {
    ElMessage.warning("手工录入必须填写标题");
    return;
  }
  if (importDialog.sourceType !== "manual" && importDialog.value.trim() === "") {
    ElMessage.warning("请填写 DOI、链接或 BibTeX 内容");
    return;
  }

  submitting.value = true;
  try {
    const result = await apiImportDocuments(buildImportPayload());
    importDialog.visible = false;
    showResult(result);
    importDialog.value = "";
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导入失败，请稍后重试");
  } finally {
    submitting.value = false;
  }
}

async function handleUpload(options: UploadRequestOptions): Promise<void> {
  const form = new FormData();
  form.append("file", options.file);
  form.append("visibility", importDialog.visibility);
  form.append("tags", importDialog.tags.join(","));
  if (importDialog.projectId) form.append("project_id", importDialog.projectId);
  try {
    const result = await apiUploadDocument(form);
    importDialog.visible = false;
    showResult(result);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "上传失败，请稍后重试");
  }
}

/** 列表「可见范围」列的展示：把「别人共享给我的」和我自己传的区分开。 */
function scopeOf(row: DocumentItem): DocumentScopeDisplay {
  return resolveDocumentScope(row, auth.user?.id);
}

async function toggleStar(row: DocumentItem): Promise<void> {
  try {
    const updated = await apiUpdateDocument(row.id, { is_starred: !row.is_starred });
    row.is_starred = updated.is_starred;
    ElMessage.success(updated.is_starred ? "已加入星标" : "已取消星标");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "操作失败");
  }
}

/**
 * 点标题打开阅读器。
 *
 * 参数名必须是 `document`——阅读器侧 `readDocumentIdFromSearch` 读的就是这个键，
 * 写成 `doc` 的话跳过去会定位不到、退回默认那篇。
 * 没有原文的文献也允许跳：阅读器里有「未上传原文」的空态和上传入口，
 * 在这里拦下来反而让人以为点不动。
 */
function openReader(row: DocumentItem): void {
  void router.push({ path: "/reader", query: { document: row.id } });
}

/** 工具条「更多」的命令分发：引文扩展 / 主题聚类 / 导出引用（含 4 种引文格式）。
 *  导出用 `export:<style>` 前缀复用原来的 exportCitations，避免再写一份分发。 */
function onMoreCommand(command: string): void {
  if (command.startsWith("export:")) {
    void exportCitations(command.slice("export:".length) as "gbt7714" | "apa" | "ieee" | "bibtex");
    return;
  }
  if (command === "dedup") {
    dedupScanVisible.value = true;
    return;
  }
  if (command === "citation") {
    void openCitationDialog();
    return;
  }
  if (command === "topic") {
    void openTopicDialog();
  }
}

/** 轴上「星标」这一项的开关：和原来的 el-checkbox 是同一件事，
 *  只是从「工具栏里的一个复选框中」变成「轴上的一行筛选」——
 *  筛选条件属于轴，动作属于面。 */
function toggleStarred(): void {
  query.starred = !query.starred;
  search();
}

/** 行内「⋯」的命令分发：只有两项，用 if 比映射表清楚 */
function onRowCommand(command: string, row: DocumentItem): void {
  if (command === "edit") {
    openEdit(row);
    return;
  }
  if (command === "remove") {
    void removeDocument(row);
  }
}

function openEdit(row: DocumentItem): void {
  editDialog.target = row;
  editForm.title = row.title;
  editForm.abstract = row.abstract ?? "";
  editForm.tags = [...row.tags];
  editForm.visibility = row.visibility;
  editDialog.visible = true;
}

async function submitEdit(): Promise<void> {
  if (editDialog.target === null) {
    return;
  }
  submitting.value = true;
  try {
    await apiUpdateDocument(editDialog.target.id, {
      title: editForm.title.trim(),
      abstract: editForm.abstract.trim() || null,
      tags: editForm.tags,
      visibility: editForm.visibility,
    });
    ElMessage.success("已保存修改");
    editDialog.visible = false;
    void load();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败");
  } finally {
    submitting.value = false;
  }
}

async function removeDocument(row: DocumentItem): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认删除《${row.title}》？该操作会同时删除原文文件。`, "删除确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteDocument(row.id);
    ElMessage.success("已删除");
    void load();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

function resetImportForm(): void {
  importDialog.sourceType = "doi";
  importDialog.value = "";
  importDialog.manualTitle = "";
  importDialog.manualAuthors = "";
  importDialog.manualYear = "";
  importDialog.manualVenue = "";
  importDialog.manualDoi = "";
  importDialog.visibility = "private";
  importDialog.projectId = query.project_id === "none" ? "" : query.project_id;
  importDialog.tags = [];
}

/* ---------------- A-2 引文滚雪球 ---------------- */

function onSelectionChange(picked: DocumentItem[]): void {
  selectedIds.value = picked.map((item) => item.id);
  selectedRows.value = [...picked];
}

/**
 * 批量改归属：把选中的文献移到某个方向（空串 = 未分类）。
 *
 * P3-⑱：结果 toast 带「撤销」。撤销的可行性来自后端新返回的 `previous` ——
 * 每篇改之前属于哪个方向。撤销时按原值分组再批量提交一次即可精确还原。
 *
 * 为什么撤销要做成**反向请求**而不是"延后提交原请求"：
 * 批量归属是幂等的、可逆的（只是改个外键），做成反向请求的好处是
 * 用户点完立刻看到结果、不必等 5 秒；而删除是硬删（连原文文件），
 * 只能靠延后提交才能撤销。
 */
async function batchSetProject(targetId: string): Promise<void> {
  if (selectedIds.value.length === 0) return;
  try {
    const result = await apiBatchSetProject(
      selectedIds.value,
      targetId === "" ? null : targetId,
    );
    const label = targetId === "" ? "未分类" : (projects.value.find((p) => p.id === targetId)?.name ?? "方向");
    await Promise.all([load(), loadProjects()]);

    if (!result.previous.length) {
      ElMessage.success(`已把 ${result.updated} 篇移到「${label}」${result.skipped ? `，${result.skipped} 篇跳过` : ""}`);
      return;
    }

    const previous = result.previous;
    undoable.run({
      key: `batch-project:${previous.map((p) => p.document_id).join(",")}`,
      message: `已把 ${result.updated} 篇移到「${label}」${result.skipped ? `，${result.skipped} 篇跳过` : ""}`,
      undoneMessage: "已撤销，文献回到原来的方向",
      onUndo: async () => {
        // 按原归属分组提交：一次接口只能设一个目标方向
        const groups = new Map<string | null, string[]>();
        for (const item of previous) {
          const arr = groups.get(item.project_id) ?? [];
          arr.push(item.document_id);
          groups.set(item.project_id, arr);
        }
        for (const [pid, ids] of groups) {
          await apiBatchSetProject(ids, pid);
        }
        await Promise.all([load(), loadProjects()]);
      },
    });
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "批量归属失败");
  }
}

async function openCitationDialog(): Promise<void> {
  if (selectedIds.value.length === 0) {
    ElMessage.warning("请先勾选至少一篇文献");
    return;
  }
  citationResult.value = null;
  citationVisible.value = true;
  await runCitationExpand();
}

async function runCitationExpand(): Promise<void> {
  citationLoading.value = true;
  try {
    citationResult.value = await apiCitationExpand({
      document_ids: selectedIds.value,
      direction: citationDirection.value,
      depth: 1,
      per_seed: 20,
    });
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "扩展失败");
    citationResult.value = null;
  } finally {
    citationLoading.value = false;
  }
}

/* ---------------- C-1 参考文献导出 ---------------- */

const CITATION_STYLES: { key: "gbt7714" | "apa" | "ieee" | "bibtex"; label: string; suffix: string }[] = [
  { key: "gbt7714", label: "GB/T 7714", suffix: "txt" },
  { key: "apa", label: "APA", suffix: "txt" },
  { key: "ieee", label: "IEEE", suffix: "txt" },
  { key: "bibtex", label: "BibTeX", suffix: "bib" },
];

async function exportCitations(style: "gbt7714" | "apa" | "ieee" | "bibtex"): Promise<void> {
  if (selectedIds.value.length === 0) {
    ElMessage.warning("请先勾选要导出的文献");
    return;
  }
  try {
    const blob = await apiExportCitations({ document_ids: selectedIds.value, style });
    const meta = CITATION_STYLES.find((item) => item.key === style);
    saveBlob(blob, `references-${style}.${meta?.suffix ?? "txt"}`);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导出失败");
  }
}

/* ---------------- A-3 主题聚类 ---------------- */

async function openTopicDialog(): Promise<void> {
  topicVisible.value = true;
  if (topicResult.value !== null) {
    return;
  }
  topicLoading.value = true;
  try {
    topicResult.value = await apiTopicClusters();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "聚类失败");
  } finally {
    topicLoading.value = false;
  }
}

async function reloadTopics(): Promise<void> {
  topicResult.value = null;
  topicLoading.value = true;
  try {
    topicResult.value = await apiTopicClusters();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "聚类失败");
  } finally {
    topicLoading.value = false;
  }
}

/* 窄屏开关：fixed="right" 的操作列会从表格总宽里再切一块贴在右边。
   桌面改完 8 列 948px，1180 宽下内容区只有 916 —— 仍然溢出，
   390 更严重（实测横向溢出 624px，中间 6 列全被操作列盖住）。
   窄屏取消固定，让表格整体横向滚动。做法与 SearchView:71-80 一致。 */
const isNarrow = ref(false);
/* 列断点改为**按表格容器的实际宽度**判定（2026-12-02）。
   加左轴后容器比窗口窄 280px，原来的 `innerWidth < 1360` 会误判：
   1440 窗口下容器只有 870，8 列合计 948 —— 最右一列被 fixed 操作列压掉。
   现在用 ResizeObserver 量容器，轴折叠/侧栏变化都能跟上。 */
const isCompact = ref(false);
const tableAreaRef = ref<HTMLElement | null>(null);
const tableAreaWidth = useElementWidth(tableAreaRef);

watch(tableAreaWidth, (w) => {
  const d = densityOf(w);
  isNarrow.value = d.narrow;
  isCompact.value = d.compact;
});

function syncNarrow(): void {
  // 只在量不到容器（例如加载中容器为 0）时兜底
  if (tableAreaWidth.value > 0) {
    return;
  }
  const d = densityOf(window.innerWidth - 300);
  isNarrow.value = d.narrow;
  isCompact.value = d.compact;
}

onMounted(() => {
  syncNarrow();
  window.addEventListener("resize", syncNarrow);
  void load();
  void loadStats();
  void loadProjects();
});

onUnmounted(() => {
  window.removeEventListener("resize", syncNarrow);
});
</script>

<template>
  <!-- 包一层：文献库的根原来是 el-card（height:100%），
       痕迹条要放在它外面，所以需要一个 flex 容器承接高度。 -->
  <div class="library-page axis-host">
    <div class="axis-page">
    <!-- 轴—面骨架（2026-12-02）。
         原来页头、研究方向条、工具栏各占一条通栏（78 + 44 + 44 = 166px），
         三条的视觉重量相同，表格反而被挤到首屏下半部分。
         现在「我在哪 / 筛什么 / 能做什么」全收进左轴，面上只剩一件事：看文献。
         这也是「不知道该点哪个」的直接解法：一屏只有一个主任务。 -->
    <aside class="axis-rail">
      <div class="axis-rail__inner">
    <!-- 页头走 Page Shell（2026-11-20 · P1-2）。
         原来这里没有任何标题，只有一段 59 字的 .page-desc 塞在首卡里。
         那 59 字的去向（信息不丢）：
           - 「支持 PDF 上传 / DOI / 链接 / BibTeX / 手工录入」→ 导入文献按钮的 title
             与空态 hint（见表格 #empty）
           - 「低置信度的自动抽取结果请人工复核」→ 导入弹窗里已有一份，
             表格里低置信度行也带「待人工复核」标签
         所以压缩掉这段不损失信息，而它原来是首屏三行工具栏之外的第二处高度浪费。 -->
    <header class="axis-head">
      <h1 class="axis-title">文献库</h1>
      <p class="axis-sub">全组文献统一管理，导入即可检索</p>
    </header>

    <!-- 我的痕迹（摘录 N 条 / 待处理 N 件）：放在轴里页头下方。
         它回答的是「我在这页留下了什么」，属于「我」的维度，与研究方向同类；
         放在面上会横贯整行、把表格往下压 36px。 -->
    <div class="axis-trace">
      <WorkTrace />
    </div>
    <!-- 研究方向切换条（2026-11-22）：独立一行，不塞进工具栏 ——
         工具栏已有搜索/学科/星标/比例条，再挤必然折行，折行就会溢出。
         点击切换，右键编辑（方向数量在十量级，不需要额外管理页）。 -->
    <!-- 这里是**筛选按钮组**，不是标签页（P3-⑲ 2026-11-26）：
         原来写 role="tablist" + 子项 role="tab"，但这一排里还塞了「＋ 新建方向」
         一个动作按钮 —— tablist 的子角色只允许 tab，axe 判 critical
         aria-required-children（"children which are not allowed: button"）。
         改成 role="group" + aria-pressed 更贴合实际语义：点一下是"按这个方向筛"，
         不是"切到另一个面板"，因此也不需要 aria-selected 与方向键那套约定。 -->
    <div v-if="projects.length || uncategorized" class="axis-group">
      <p class="axis-label">研究方向</p>
      <div class="lib-projects" role="group" aria-label="按研究方向筛选">
      <button
        type="button"
        class="lib-projects__item"
        :class="{ 'is-active': query.project_id === '' }"
        :aria-pressed="query.project_id === ''"
        @click="selectProject('')"
      >
        全部
        <span v-if="stats" class="lib-projects__count">{{ stats.total }}</span>
      </button>
      <button
        v-for="p in projects"
        :key="p.id"
        type="button"
        class="lib-projects__item"
        :class="{ 'is-active': query.project_id === p.id }"
        :aria-pressed="query.project_id === p.id"
        :title="p.can_edit ? `${p.description || p.name}（右键编辑）` : p.description || p.name"
        @click="selectProject(p.id)"
        @contextmenu.prevent="p.can_edit && openProjectDialog('edit', p)"
      >
        <!-- 方向圆点（v2 2026-12-02）
             原来写的是 :style="{ background: p.color }" —— 行内样式，
             优先级高于任何外部 CSS，导致 v2 无法统一它。
             改为把 p.color 传成 CSS 自定义属性，样式由 .lib-projects__dot 决定：
               · v2 体系下 --dot-color 被覆写成灰，视觉统一
               · 将来若要恢复每个方向独立配色，改一处 CSS 即可
             这是「数据只给值、样式归样式表」的最小改法。 -->
        <i
          class="lib-projects__dot"
          :style="{ '--dot-color': p.color }"
          aria-hidden="true"
        />
        {{ p.name }}
        <span class="lib-projects__count">{{ p.document_count }}</span>
      </button>
      <button
        v-if="uncategorized"
        type="button"
        class="lib-projects__item"
        :class="{ 'is-active': query.project_id === 'none' }"
        :aria-pressed="query.project_id === 'none'"
        title="还没归入任何方向的文献"
        @click="selectProject('none')"
      >
        未分类
        <span class="lib-projects__count">{{ uncategorized }}</span>
      </button>
        <button type="button" class="lib-projects__add" @click="openProjectDialog('create')">
          ＋ 新建方向
        </button>
      </div>
    </div>

    <!-- 存量读数：原来是一根塞在工具栏里的比例条（挤占 210px，且和按钮同高同重）。
         挪到轴上之后，它不再和任何按钮争宽度。 -->
    <div v-if="stats" class="axis-group">
      <p class="axis-label">只看</p>
      <div class="lib-projects" role="group" aria-label="快速筛选">
        <button
          type="button"
          class="lib-projects__item"
          :class="{ 'is-active': query.starred }"
          :aria-pressed="query.starred"
          @click="toggleStarred"
        >
          <span class="lib-projects__name">星标</span>
          <span class="lib-projects__count">{{ stats.starred }}</span>
        </button>
      </div>
      <p class="axis-meter">可读全文 {{ stats.with_file }} / {{ stats.total }}</p>
      <span class="axis-meter__bar" aria-hidden="true">
        <span class="axis-meter__fill" :style="{ width: `${filePercent}%` }" />
      </span>
    </div>

    <!-- 轴底只放「当前口径」这一句，不放主按钮。
         主按钮属于「面」——它作用的是面上的那批文献，
         放到轴底会让人先读左侧再折回右侧，多一次眼动。 -->
    <div class="axis-foot">
      <p v-if="stats" class="axis-foot__count">共 {{ total }} 条</p>
    </div>
      </div>
    </aside>

    <div class="axis-face">
      <!-- 面的一行：搜索 / 筛选 在左，动作在右。
           这一行是本页唯一的横贯条 —— 原来它是三条（页头 / 方向条 / 工具栏），
           三条的视觉重量一样，表格反而被挤到首屏下半部分。 -->
      <div class="face-bar">
        <el-input
          v-model="query.q"
          class="face-bar__search"
          placeholder="标题 / 摘要 / 期刊 / DOI 关键词"
          aria-label="搜索文献：可输标题、摘要、期刊或 DOI 关键词"
          clearable
          @keyup.enter="search"
        />
        <!-- 学科筛选：3 个已知学科一键切换。
             为什么不用自由输入：演示时要在两秒内切到金融，手打标签太慢且容易打错。
             filterable + allow-create 保留输入任意标签的能力，不砍原有用法。 -->
        <el-select
          v-model="query.tag"
          class="face-bar__select"
          placeholder="学科"
          aria-label="按学科或标签筛选"
          clearable
          filterable
          allow-create
          default-first-option
          @change="search"
        >
          <el-option v-for="s in SUBJECTS" :key="s" :label="s" :value="s" />
        </el-select>
        <el-button size="small" :loading="loading" @click="search">查询</el-button>

        <!-- 选中后才出现的批量动作：不占常驻宽度，也不需要解释 -->
        <template v-if="selectedIds.length > 0">
          <span class="face-bar__divider" aria-hidden="true" />
          <el-button size="small" @click="dossierVisible = true">
            导出 {{ selectedRows.length }} 篇
          </el-button>
          <!-- 合并重复：选中 ≥2 篇才出现。这是删除性操作，按钮只负责开对话框，
               真正的确认（选主记录 + 二次确认）在弹窗里做。 -->
          <el-button v-if="selectedIds.length >= 2" size="small" @click="openMerge">
            合并 {{ selectedIds.length }} 篇
          </el-button>
          <!-- 批量归属：选中文献后才出现，不做常驻控件（平时不占宽度） -->
          <el-select
            placeholder="归到…"
            size="small"
            style="width: 120px"
            @change="batchSetProject"
          >
            <el-option :label="`未分类（${selectedIds.length} 篇）`" value="" />
            <el-option
              v-for="p in projects"
              :key="p.id"
              :label="`${p.name}（${selectedIds.length} 篇）`"
              :value="p.id"
            />
          </el-select>
        </template>

        <span class="face-bar__spacer" />

        <!-- 低频操作收进「更多」：查重 / 引文扩展 / 主题聚类 / 导出引用（4 种格式）。
             原来它们是 5 个独立控件、合计约 430px，是工具栏折成三行的主因。
             功能一个没少，只是换了入口 —— 主行只留「更多」和「导入」两个。 -->
        <el-dropdown trigger="click" @command="onMoreCommand">
          <el-button size="small">更多</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="dedup">
                全库查重
              </el-dropdown-item>
              <el-dropdown-item command="citation" :disabled="selectedIds.length === 0" divided>
                引文扩展{{ selectedIds.length > 0 ? `（${selectedIds.length}）` : "" }}
              </el-dropdown-item>
              <el-dropdown-item command="topic">主题聚类</el-dropdown-item>
              <el-dropdown-item
                v-for="item in CITATION_STYLES"
                :key="item.key"
                :command="`export:${item.key}`"
                :disabled="selectedIds.length === 0"
                :divided="item.key === CITATION_STYLES[0].key"
              >
                导出引用 · {{ item.label }}
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>

        <el-button
          type="primary"
          title="支持 PDF 上传、DOI / 链接 / BibTeX 导入与手工录入；自动抽取元数据并去重"
          @click="importDialog.visible = true"
        >
          导入文献
        </el-button>
      </div>

      <!-- 面只有一个内容：这张表。骨架屏、错误提示、分页都归它。 -->
      <div class="face-body" ref="tableAreaRef">

    <!-- 骨架屏高度必须**等于加载完的表格高度**（P3-⑰ 2026-11-25 实测）。
         改前 6 行 × 34px = 206px，而实际表格是 444px（5 行 × 72 + 表头 84），
         加载完表格**上移 170px、高度暴涨 238px** —— 整页内容猛地跳一次。
         现在按真实几何对齐：表头占位 64px + 5 行 × 72px = 424px，
         与 444 差 20px 来自 ep 表格自带边框，视觉上不可辨。 -->
    <div v-if="loading && rows.length === 0" class="skeleton-block" aria-hidden="true">
      <div class="skeleton-row skeleton-row--head" />
      <div v-for="i in 5" :key="i" class="skeleton-row skeleton-row--body" />
    </div>

    <LoadErrorAlert
      v-if="loadError"
      what="文献列表"
      :message="loadError"
      hint="可以点右上角「刷新」重试；如果一直失败，确认后端服务是否在运行。搜索和筛选不影响已加载的数据。"
    />

    <el-table
      v-loading="loading"
      class="fade-in"
      :class="{ 'rows-enter': rowsEnter }"
      :data="rows"
      @selection-change="onSelectionChange"
    >
      <el-table-column type="selection" width="44" />
      <!-- 宽度 320：原来 260 下长标题要折 3 行（实测 63px），是 95px 行高的主因 -->
      <el-table-column label="标题" min-width="320">
        <template #default="{ row }">
          <div class="doc-title">
            <!-- 星标按钮只有符号，读屏读出来就是一个「☆」—— 必须给可访问名（S4-3） -->
            <el-button
              link
              type="primary"
              :aria-label="(row as DocumentItem).is_starred ? `取消星标：${(row as DocumentItem).title}` : `加入星标：${(row as DocumentItem).title}`"
              @click="toggleStar(row as DocumentItem)"
            >
              {{ (row as DocumentItem).is_starred ? "★" : "☆" }}
            </el-button>
            <button
              type="button"
              class="doc-title__link"
              :title="`打开原文阅读器：${(row as DocumentItem).title}\n录入时间：${formatDateTime((row as DocumentItem).created_at)}`"
              :aria-label="`打开原文阅读器：${(row as DocumentItem).title}`"
              @click="openReader(row as DocumentItem)"
            >
              {{ (row as DocumentItem).title }}
            </button>
            <el-tag
              v-if="((row as DocumentItem).metadata_confidence ?? 1) < 0.6"
              type="warning"
              size="small"
            >
              待人工复核
            </el-tag>
          </div>
          <div class="doc-sub">
            {{ (row as DocumentItem).authors.join("、") || "作者待补充" }}
          </div>
        </template>
      </el-table-column>
      <el-table-column align="right" label="年份" width="70">
        <template #default="{ row }">{{ (row as DocumentItem).year ?? "—" }}</template>
      </el-table-column>
      <el-table-column label="期刊/会议" min-width="114">
        <template #default="{ row }">{{ (row as DocumentItem).venue ?? "—" }}</template>
      </el-table-column>
      <el-table-column label="标签" min-width="128">
        <template #default="{ row }">
          <!-- 只平铺 1 个标签 + 「+N」。
               两轮实测：全部平铺会折 3–4 行（该 cell 94px，是 95px 行高的真正来源）；
               压到 128px 后放 2 个也放不下 —— 4 字标签约 66px，两个加「+N」要 165px，
               强塞的结果是文字被下一个标签盖住（显示成「金融经」）。
               完整标签在 :title 与编辑弹窗里都在，没丢信息。 -->
          <div
            class="doc-tags"
            :title="(row as DocumentItem).tags.join('、') || '无标签'"
          >
            <el-tag
              v-for="tag in (row as DocumentItem).tags.slice(0, 1)"
              :key="tag"
              size="small"
            >
              {{ tag }}
            </el-tag>
            <el-tag v-if="(row as DocumentItem).tags.length > 1" size="small" type="info" effect="plain">
              +{{ (row as DocumentItem).tags.length - 1 }}
            </el-tag>
            <span v-if="(row as DocumentItem).tags.length === 0">—</span>
          </div>
        </template>
      </el-table-column>
      <!-- 来源 + 可见范围：≥1360 分两列，<1360 合成一列双行。
           两列各 96/88px 再加表头内边距，1360 以下会把标题列挤到只剩十几个字，
           而它们的信息量很小（来源 4 个字、范围最多 4 个字）。
           合成后占 108px 而不是 184px，省下的宽度全给标题。 -->
      <template v-if="!isCompact">
        <el-table-column label="来源" width="96">
          <template #default="{ row }">
            {{ SOURCE_LABELS[(row as DocumentItem).source_type] }}
          </template>
        </el-table-column>
        <el-table-column label="可见范围" width="88">
          <template #default="{ row }">
            <el-tag :type="scopeOf(row as DocumentItem).tagType" size="small">
              {{ scopeOf(row as DocumentItem).label }}
            </el-tag>
          </template>
        </el-table-column>
      </template>
      <el-table-column v-else label="来源 / 范围" width="108">
        <template #default="{ row }">
          <div class="doc-src">
            <span class="doc-src__type">{{ SOURCE_LABELS[(row as DocumentItem).source_type] }}</span>
            <el-tag :type="scopeOf(row as DocumentItem).tagType" size="small">
              {{ scopeOf(row as DocumentItem).label }}
            </el-tag>
          </div>
        </template>
      </el-table-column>
      <!-- P2-11：删掉「录入时间」列。
           实测 9 列固定宽 + 弹性 min-width 合计 1170px，而表格可视宽只有 966px，
           横向溢出 204px —— 后果是「录入时间」整列在视口外，同时 fixed="right"
           的「操作」列浮在上面把「可见范围」遮成「可见范」。
           选这一列而不是别的：年份（发表年）是业务信息，录入时间只是内部元数据，
           且页面默认就按录入时间倒序。信息没丢，挪进标题的悬停提示里了。 -->
      <el-table-column label="操作" width="88" :fixed="isNarrow ? false : 'right'">
        <template #default="{ row }">
          <!-- 一页 10 行，每行原本摊着「编辑 / 删除」两个链接 —— 20 个红色文字
               把表格右侧压得很吵。收进「⋯」：编辑是低频（导入后很少改），
               删除本来就该多点一步。收藏（☆）保留在外，它是高频。 -->
          <el-dropdown trigger="click" @command="(cmd: string) => onRowCommand(cmd, row as DocumentItem)">
            <button type="button" class="row-more" aria-label="更多操作">⋯</button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="edit">编辑</el-dropdown-item>
                <el-dropdown-item command="remove" divided>删除</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
      </el-table-column>
      <template #empty>
        <!-- P1-2：页头那段 59 字里的「支持 PDF / DOI / 链接 / BibTeX / 手工录入；
             自动抽取元数据并去重」落到这里 —— 空库时正是用户最需要这段说明的时刻，
             有数据时它不占任何高度。 -->
        <EmptyState
          compact
          description="文献库暂无数据，点击「导入文献」开始"
          hint="支持 PDF 上传、DOI / 链接 / BibTeX 导入与手工录入；自动抽取元数据并去重，低置信度的结果请人工复核"
        />
      </template>
    </el-table>

    <div class="pagination">
      <el-pagination
        v-model:current-page="query.page"
        :page-size="query.page_size"
        :total="total"
        layout="total, prev, pager, next"
        background
        @current-change="load"
      />
    </div>
      </div>

    <!-- 新建 / 编辑研究方向 -->
    <el-dialog
      v-model="projectDialog.visible"
      :title="projectDialog.mode === 'create' ? '新建研究方向' : '编辑研究方向'"
      width="min(92%, 440px)"
    >
      <div class="project-form">
        <label class="project-form__label">方向名</label>
        <el-input
          v-model="projectDialog.name"
          maxlength="128"
          placeholder="如：激光增材制造缺陷控制"
          show-word-limit
        />

        <label class="project-form__label">学科</label>
        <el-select v-model="projectDialog.subject" style="width: 100%">
          <el-option label="材料" value="material" />
          <el-option label="金融" value="finance" />
          <el-option label="其他" value="other" />
        </el-select>

        <label class="project-form__label">说明（可选）</label>
        <el-input
          v-model="projectDialog.description"
          maxlength="120"
          placeholder="一句话说明这个方向研究什么，会显示在悬停提示里"
        />

        <label class="project-form__label">标识色</label>
        <div class="project-form__colors">
          <button
            v-for="c in PROJECT_COLORS"
            :key="c"
            type="button"
            class="project-form__swatch"
            :class="{ 'is-active': projectDialog.color === c }"
            :style="{ background: c }"
            :aria-label="`选择颜色 ${c}`"
            @click="projectDialog.color = c"
          />
        </div>
      </div>

      <template #footer>
        <el-button
          v-if="projectDialog.mode === 'edit' && editingProject?.can_edit"
          type="danger"
          link
          @click="removeProject(editingProject)"
        >
          删除方向
        </el-button>
        <span v-if="projectDialog.mode === 'edit' && editingProject && !editingProject.can_edit" class="lib-projects__readonly">
          这是别人的方向，只能查看
        </span>
        <el-button @click="projectDialog.visible = false">取消</el-button>
        <el-button
          v-if="projectDialog.mode === 'create' || editingProject?.can_edit"
          type="primary"
          :loading="projectDialog.saving"
          @click="saveProject"
        >
          保存
        </el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="importDialog.visible"
      title="导入文献"
      width="min(92%, 560px)"
      @closed="resetImportForm"
    >
      <el-form label-position="top">
        <el-form-item label="导入方式">
          <el-radio-group v-model="importDialog.sourceType">
            <el-radio v-for="item in sourceOptions" :key="item.value" :value="item.value">
              {{ item.label }}
            </el-radio>
          </el-radio-group>
        </el-form-item>

        <template v-if="importDialog.sourceType === 'manual'">
          <el-form-item label="标题（必填）">
            <el-input v-model="importDialog.manualTitle" placeholder="请输入文献标题" />
          </el-form-item>
          <el-form-item label="作者（逗号分隔）">
            <el-input v-model="importDialog.manualAuthors" placeholder="张三, 李四" />
          </el-form-item>
          <el-form-item label="年份">
            <el-input v-model="importDialog.manualYear" placeholder="2024" />
          </el-form-item>
          <el-form-item label="期刊 / 会议">
            <el-input v-model="importDialog.manualVenue" />
          </el-form-item>
          <el-form-item label="DOI">
            <el-input v-model="importDialog.manualDoi" placeholder="10.xxxx/xxxxx" />
          </el-form-item>
        </template>

        <el-form-item v-else label="内容">
          <el-input
            v-model="importDialog.value"
            type="textarea"
            :rows="importDialog.sourceType === 'bibtex' ? 8 : 3"
            :placeholder="
              importDialog.sourceType === 'doi'
                ? '例如 10.1016/j.addma.2024.104000'
                : importDialog.sourceType === 'link'
                  ? '例如 https://doi.org/10.1016/j.addma.2024.104000'
                  : '粘贴 BibTeX 文本，可包含多条条目'
            "
          />
        </el-form-item>

        <el-form-item label="归属方向">
          <el-select v-model="importDialog.projectId" clearable placeholder="未分类" style="width: 100%">
            <el-option label="未分类" value="" />
            <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>

        <el-form-item label="可见范围">
          <el-radio-group v-model="importDialog.visibility">
            <el-radio v-for="item in visibilityOptions" :key="item.value" :value="item.value">
              {{ item.label }}
            </el-radio>
          </el-radio-group>
        </el-form-item>

        <el-form-item label="标签">
          <el-select
            v-model="importDialog.tags"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入后回车创建标签"
            style="width: 100%"
          />
        </el-form-item>

        <el-form-item label="或直接上传文件">
          <el-upload
            :http-request="handleUpload"
            :show-file-list="false"
            :limit="1"
            accept=".pdf,.bib,.bibtex,.txt"
          >
            <el-button size="small">选择 PDF / BibTeX 文件</el-button>
          </el-upload>
          <span class="doc-sub">PDF ≤50MB，自动抽取结果置信度较低时请人工复核</span>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="importDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitImport">确认导入</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="resultDialog.visible" title="导入结果" width="min(92%, 560px)">
      <template v-if="resultDialog.result">
        <el-alert :title="resultDialog.result.message" type="info" :closable="false" />

        <template v-if="resultDialog.result.duplicates.length > 0">
          <h4>已自动跳过的重复文献</h4>
          <ul class="result-list">
            <li v-for="item in resultDialog.result.duplicates" :key="item.id">
              《{{ item.title }}》（{{ DUPLICATE_REASON_LABELS[item.reason] ?? item.reason }}）
            </li>
          </ul>
        </template>

        <template v-if="resultDialog.result.possible_duplicates.length > 0">
          <h4>疑似重复（可在列表中手动合并）</h4>
          <ul class="result-list">
            <li v-for="item in resultDialog.result.possible_duplicates" :key="item.id">
              《{{ item.title }}》
              <span v-if="!item.is_owned_by_requester">
                — 上传者：{{ item.owner_display_name ?? "其他成员" }}
              </span>
            </li>
          </ul>
        </template>
      </template>
      <template #footer>
        <el-button type="primary" @click="resultDialog.visible = false">知道了</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="editDialog.visible" title="编辑文献" width="min(92%, 520px)">
      <el-form label-position="top">
        <el-form-item label="标题">
          <el-input v-model="editForm.title" />
        </el-form-item>
        <el-form-item label="摘要">
          <el-input v-model="editForm.abstract" type="textarea" :rows="4" />
        </el-form-item>
        <el-form-item label="标签">
          <el-select
            v-model="editForm.tags"
            multiple
            filterable
            allow-create
            default-first-option
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="可见范围">
          <el-radio-group v-model="editForm.visibility">
            <el-radio v-for="item in visibilityOptions" :key="item.value" :value="item.value">
              {{ item.label }}
            </el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>

    <!-- A-2 引文滚雪球：只产出候选，勾选后仍需走导入流程 -->
    <el-dialog v-model="citationVisible" title="引文扩展（候选，不入库）" width="min(92%, 900px)">
      <div class="cite-bar">
        <el-radio-group v-model="citationDirection" size="small" @change="runCitationExpand">
          <el-radio-button value="references">看它们引用了谁</el-radio-button>
          <el-radio-button value="citations">看谁引用了它们</el-radio-button>
        </el-radio-group>
        <span class="cite-bar__hint">
          已选 {{ selectedIds.length }} 篇；候选仅供挑选，不会自动写入文献库
        </span>
      </div>

      <div v-loading="citationLoading" class="cite-body">
        <template v-if="citationResult">
          <el-alert
            v-if="citationResult.truncated"
            type="warning"
            :closable="false"
            show-icon
            title="候选已达上限，结果被截断"
            description="减少种子文献数量或调整每篇取数后再试。"
            class="cite-alert"
          />
          <EmptyState
            v-if="citationResult.candidates.length === 0"
            compact
            tone="search"
            description="没有扩展出候选文献"
            :hint="`共发起 ${citationResult.queries} 次查询，失败 ${citationResult.failed.length} 项（原因见下方）`"
          />
          <el-table v-else :data="citationResult.candidates" size="small" max-height="380">
            <el-table-column label="标题" min-width="260">
              <template #default="{ row }">
                {{ (row as CitationCandidate).title }}
                <el-tag v-if="(row as CitationCandidate).in_library" size="small" type="info">已在库</el-tag>
              </template>
            </el-table-column>
            <el-table-column align="right" label="年份" width="80">
              <template #default="{ row }">{{ (row as CitationCandidate).year ?? "—" }}</template>
            </el-table-column>
            <el-table-column align="right" label="被几个种子指向" width="130">
              <template #default="{ row }">{{ (row as CitationCandidate).seed_titles.length }}</template>
            </el-table-column>
            <el-table-column label="来源" width="150">
              <template #default="{ row }">
                <el-tag
                  v-for="s in (row as CitationCandidate).sources"
                  :key="s"
                  size="small"
                  class="cite-src"
                >
                  {{ s }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>

          <div v-if="citationResult.failed.length > 0" class="cite-failed">
            <p class="cite-failed__title">未取得结果的项（{{ citationResult.failed.length }}）</p>
            <ul>
              <li v-for="(fail, idx) in citationResult.failed" :key="idx">
                {{ fail.seed_title }} · {{ fail.source }}：{{ fail.reason }}
              </li>
            </ul>
          </div>
        </template>
      </div>

      <template #footer>
        <el-button @click="citationVisible = false">关闭</el-button>
        <el-button :loading="citationLoading" @click="runCitationExpand">重新扩展</el-button>
      </template>
    </el-dialog>

    <!-- A-3 主题聚类 -->
    <el-dialog v-model="topicVisible" title="主题聚类（按标签共现）" width="min(92%, 820px)">
      <div v-loading="topicLoading" class="topic-body">
        <template v-if="topicResult">
          <p class="topic-note">{{ topicResult.note }}</p>
          <EmptyState
            v-if="topicResult.clusters.length === 0"
            compact
            tone="chart"
            description="暂无可聚类的主题"
            hint="文献库里的标签太少，导入时补上标签后即可自动聚类"
          />
          <div v-else class="topic-grid">
            <div v-for="cluster in topicResult.clusters" :key="cluster.label" class="topic-card">
              <div class="topic-card__head">
                <span class="topic-card__label">{{ cluster.label }}</span>
                <span class="topic-card__count">{{ cluster.doc_count }} 篇</span>
              </div>
              <div class="topic-card__tags">
                <el-tag v-for="kw in cluster.keywords" :key="kw" size="small" type="info">
                  {{ kw }}
                </el-tag>
              </div>
              <p class="topic-card__meta">平均命中 {{ cluster.avg_terms }} 个标签</p>
            </div>
          </div>
        </template>
      </div>
      <template #footer>
        <el-button @click="topicVisible = false">关闭</el-button>
        <el-button :loading="topicLoading" @click="reloadTopics">重新聚类</el-button>
      </template>
    </el-dialog>
    </div>
    </div>
  </div>

    <!-- 合并重复文献（2026-11-27）：后端 merge 接口一直存在，此前只有"可手动合并"的文案 -->
    <el-dialog v-model="mergeDialog.visible" title="合并重复文献" width="min(92%, 520px)">
      <p class="merge-hint">
        选一篇作为<strong>主记录</strong>，其余会并入它并从列表删除。
        标签与摘录会合并到主记录，正文不会拼在一起。
      </p>
      <el-radio-group v-model="mergeDialog.targetId" class="merge-list">
        <el-radio
          v-for="item in mergeDialog.rows"
          :key="item.id"
          :value="item.id"
          class="merge-item"
        >
          <span class="merge-item__title">{{ item.title }}</span>
          <span class="merge-item__meta">
            {{ item.venue || "未填期刊" }}{{ item.year ? ` · ${item.year}` : "" }}
          </span>
        </el-radio>
      </el-radio-group>
      <template #footer>
        <el-button @click="mergeDialog.visible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="mergeDialog.running"
          @click="runMerge"
        >
          合并 {{ mergeDialog.rows.length - 1 }} 篇进主记录
        </el-button>
      </template>
    </el-dialog>

    <!-- 全库查重（B3）：逻辑全在组件里（2000 行的文件不再加 300 行）。
         合并成功后列表必须重查 —— 那条记录已经不存在了，留着会点进 404。 -->
    <DuplicateScanDialog v-model="dedupScanVisible" @merged="search" />

    <!-- 导出材料包（C3）：逻辑全在组件与 utils/dossier.ts 里 -->
    <DossierExportDialog v-model="dossierVisible" :documents="selectedRows" />
</template>

<style scoped>

/* ---- 存量比例条（A4）----
   塞在工具栏里，不额外占行 —— 文献库不在「允许页内滚动」的例外名单里，
   多一行就可能溢出。宽度收在 120px 以内，否则工具栏 5 个控件加它就会 flex-wrap 换行。
   P1-2：删掉 margin-left:auto —— 它把这条推到行尾，加上前面 8 个控件总宽 1100px
   超过卡内 942px，工具栏被折成三行、吃掉表格首屏近一行半。
   现在按顺序排，整条工具栏 1 行、6 个控件。 */
.lib-stat {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  white-space: nowrap;
}

.lib-stat__text {
  font-variant-numeric: tabular-nums;
}

.lib-stat__bar {
  display: inline-block;
  width: 56px;
  height: 6px;
  background: var(--scia-border);
  border-radius: 999px;
  overflow: hidden;
}

.lib-stat__fill {
  display: block;
  height: 100%;
  background: var(--scia-primary);
  border-radius: 999px;
  transition: width 0.3s var(--scia-ease);
}

.doc-title {
  display: flex;
  align-items: center;
  gap: 6px;
  /* 行高落在 64–72 区间内（实测 66）：不加这 3px 会到 59，
     比目标区间还密，没必要 —— 行数在这个区间内不会变。 */
  padding: 3px 0;
  /* 标题列主文字：标题色 + 500，与下方副标题拉开层次 */
  font-weight: 500;
  color: var(--scia-text-title, var(--scia-text-title));
  line-height: 1.5;
}

/* 标题即入口：做成按钮才能带键盘焦点与回车触发，
   外观按链接处理，不跟全身的按钮风格走。 */
.doc-title__link {
  padding: 0;
  border: none;
  background: none;
  /* 2026-12-02：`font: inherit` 会让标题继承表格的黑体，但它是全站
     读得最多的一列 —— 规格 §三 要求「被读的内容」用衬线。
     这里显式给族与字号，不继承。行高 1.4：标题常两行，
     1.5 会把行高从 82 顶到 88，一屏少一行。 */
  font-family: var(--ff-serif);
  font-size: var(--fs-body);
  line-height: 1.4;
  text-align: left;
  color: inherit;
  text-align: left;
  cursor: pointer;
  border-radius: var(--r-0, 0);
  transition: color 0.15s ease;
  /* flex 子项默认 min-width:auto，长英文标题会把列撑破，这里放开收缩 */
  min-width: 0;
  overflow-wrap: anywhere;
  /* 两行截断：原来没有 clamp，19 字的标题在 260px 列里折成 3 行（21×3 = 63px），
     把整行撑到 95px，--scia-row-h 的 56 完全失效。
     两行 = 可读性与行高的折中；再压到一行会让多数中文标题只剩 9 个字。 */
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
}

.doc-title__link:hover {
  color: var(--scia-primary, var(--scia-primary));
  text-decoration: underline;
  text-underline-offset: 2px;
}

.doc-title__link:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: 2px;
}

.doc-tags {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: nowrap;
  overflow: hidden;
}

/* 前两个标签可以收缩（超出省略），「+N」必须始终可见 ——
   全部 flex:0 0 auto 时它们会一起溢出，最后那个 +N 被 overflow:hidden 裁掉，
   结果"有 4 个标签"看起来像"有 2 个"。 */
.doc-tags :deep(.el-tag) {
  flex: 0 1 auto;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
}

.doc-tags :deep(.el-tag:last-child) {
  flex: 0 0 auto;
}

.doc-sub {
  margin-top: 3px;
  font-size: 11px;
  color: var(--scia-text-muted);
  line-height: 1.4;
}

.result-list {
  margin: 8px 0 16px;
  padding-left: 20px;
  font-size: 11.5px;
  color: var(--scia-text-body);
}


/* ---------------- A-2 / A-3 对话框 ---------------- */
.cite-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
}

.cite-bar__hint {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.cite-body {
  min-height: 120px;
}

.cite-alert {
  margin-bottom: 10px;
}

.cite-src {
  margin-right: 4px;
}

.cite-failed {
  margin-top: 14px;
  padding: 10px 12px;
  border-radius: var(--r-0, 0);
  background: var(--scia-tone-amber-bg);
  border: 1px solid var(--scia-tone-amber-border);
}

.cite-failed__title {
  margin: 0 0 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--el-color-warning);
}

.cite-failed ul {
  margin: 0;
  padding-left: 18px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-tone-amber-dark);
}

.topic-note {
  margin: 0 0 12px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.topic-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}

.topic-card {
  padding: 12px 14px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-subtle);
}

.topic-card__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.topic-card__label {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.topic-card__count {
  font-size: 11.5px;
  color: var(--scia-primary, var(--scia-primary));
  font-variant-numeric: tabular-nums;
}

.topic-card__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.topic-card__meta {
  margin: 8px 0 0;
  font-size: 11px;
  color: var(--scia-text-disabled);
}

/* ============================================================
   整页一屏（UI-03）
   原来这张卡高度跟着行数长，1280×800 下主区要滚 511px。
   改成卡片撑满主区、表格内部滚动：翻列表时上面的查询工具栏
   和导入按钮始终可见，不用滚回顶部才能换关键词。
   108px 与 IDR / 多智能体 / 检索页同口径。
   ============================================================ */
/* 行内「⋯」：24×22，比两个文字链接安静得多。
   实测：一页 10 行 × (编辑+删除) = 20 个红色/蓝色文字，把表格右侧压得很吵。 */
.row-more {
  width: 24px;
  height: 22px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--r-0, 0);
  background: none;
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1;
  color: var(--scia-text-muted);
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.row-more:hover {
  border-color: var(--scia-border);
  background: var(--scia-hover-fill);
  color: var(--scia-text-title);
}

/* ---------------- 研究方向（轴上的竖排列表） ----------------
 * 2026-12-02：从「一行 pill 横排」改成「一列文字」。
 * 横排的问题是每个方向都画一个圆角边框，6 个方向就是 6 个按钮，
 * 和工具栏的按钮抢注意力；竖排之后它们只是「目录」，读起来不费力。
 * 计数靠 margin-left:auto 顶到右侧，形成一条可扫视的数字列。 */
.lib-projects {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 0;
}

.lib-projects__item {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  height: auto;
  padding: 6px 0;
  border: 0;
  border-radius: 0;
  background: none;
  color: var(--ink-600);
  font-size: var(--fs-label);
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
  transition: color 0.12s ease;
}

.lib-projects__item:hover {
  /* 2026-12-03：原来只把文字从 ink-600 提到 ink-900，没有底色。
     左轴里 4 个项目筛选项排成一列，光靠字色变化读不出"指针在哪一行"。
     补一层底色；同时给左侧内缩，让底色比轴的边界短一点 —— 通栏的色块
     会顶到侧栏边缘，看起来像选中。 */
  border: 0;
  background: var(--hover-wash);
  color: var(--ink-900);
  box-shadow: inset 3px 0 0 var(--rule);
}

.lib-projects__item.is-active {
  border: 0;
  background: none;
  color: var(--ink-900);
  font-weight: 600;
}

/* 选中项的 hover（2026-12-03）
 *
 * `.lib-projects__item.is-active`(0,2,0) 与 `.lib-projects__item:hover`(0,2,0)
 * 同特异性，is-active 写在后面 → 悬停时外层规则完全不生效（实测无反馈）。
 * 这里给选中项单独一条：左竖标不变，只把文字再压深一点。
 *
 * 不改底色是故意的：这几项在左轴里是「筛选器」，选中态靠**左竖标 + 字重**
 * 表达，不是靠色块 —— 加底色会和上方的痕迹条、下方的文档列表抢视觉。 */
.lib-projects__item.is-active:hover {
  background: none;
  box-shadow: inset 3px 0 0 var(--ink-900);
}

.lib-projects__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex: 0 0 auto;
}

/* 名称占满剩余宽度：不加这条，计数会紧贴在文字右侧（"星标 0" 读成一个词），
   加上之后计数被 margin-left:auto 顶到最右，形成可扫视的数字列。 */
.lib-projects__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 名称占满剩余宽度：不加这条，计数会紧贴在文字右侧（"星标 0" 读成一个词），
   加上之后计数被 margin-left:auto 顶到最右，形成可扫视的数字列。 */
.lib-projects__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lib-projects__count {
  margin-left: auto;
  flex: 0 0 auto;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
  font-weight: 400;
}

/* 别人的方向：弹窗里给一句「只能查看」，替代原有的删除/保存按钮 */
.lib-projects__readonly {
  margin-right: auto;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.lib-projects__item.is-active .lib-projects__count {
  color: var(--ink-400);
}

.lib-projects__add {
  height: auto;
  margin-top: 2px;
  padding: 6px 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--ink-400);
  font-size: var(--fs-micro);
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
}

.lib-projects__add:hover {
  border: 0;
  color: var(--ink-900);
}

/* ---------------- 方向表单 ---------------- */
.project-form {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.project-form__label {
  margin-top: 8px;
  font-size: 11.5px;
  color: var(--scia-text-secondary);
}

.project-form__colors {
  display: flex;
  gap: 8px;
  padding: 2px 0;
}

.project-form__swatch {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  border: 2px solid transparent;
  cursor: pointer;
  transition: transform 0.15s;
}

.project-form__swatch.is-active {
  border-color: var(--scia-text-title);
  transform: scale(1.1);
}

.library-page {
  /* 布局归 .axis-page（全局骨架，axis.css）：这里只留宽度上限与行高变量。
     原来这里是 flex column + height:100%，会盖掉骨架的 grid ——
     scoped 选择器带 [data-v-xxx]，特异性比 .axis-page 高，必须删掉。 */
  max-width: 1440px;
  margin-inline: auto;
}

/* 页头下边距走 Page Shell 的标准 32px，**不给这页开 16px 特例**（2026-11-20 裁决）。
   实测代价：首屏完整行 5 → 4（表格区 353.6 → 326.2px）。
   接受这个代价的理由是规则的价值在于「不需要每页重新论证」——这一页破例，
   工作台（hero 77px）、论文（稿面）、IDR（stats-strip）、问答（全高两栏）的行高
   都比这里大，六页下来就是六套间距，正是上一轮刚批评过的问题。

   真正的杠杆不在这里：**表格行高 95px 对列表页本身就偏大**（标题 + 作者挤成两行撑出来的）。
   若把「标题占主行 + 作者收到副标题位」压到 64px 行，首屏能从 4 行回到 6 行 ——
   压行高是"去冗余"，压页头间距是"少呼吸"，前者划算得多。
   已记为 P2 表密度优化项（要改表格模板，且需确认不丢作者信息）。 */

/* 表格吃掉剩余高度，行多时在表格内滚动，不把面顶长。
   原来的宿主是 el-card（.library-card），card 去掉后挂到 .face-body。 */
.face-body :deep(.el-table) {
  flex: 1 1 auto;
  min-height: 0;
}

/* 窄屏：单列下内容本来就该比视口高，取消固定高度让页面自然滚动 */
@media (max-width: 1180px) {
  .face-body :deep(.el-table) {
    flex: none;
  }
}

/* ---- P1-⑪ 行高锁死 + 来源/范围双行 ----
 *
 * 原来行高实测三档 46 / 68 / 104：标题 1 行、2 行、3 行各撑一档，
 * 滚起来像手风琴。锁死的做法是**按列宽断点钉死行高**，不按标题行数 ——
 * 按行数会在 1280/1440 出两套不同高度，翻页时整张表跳动。
 *
 * 72 / 56 与列宽断点绑定：窄屏藏了两列后标题能占更宽、只排 1 行就够；
 * 宽屏标题列反而被其余列挤窄，需要 2 行。
 */
.library-page {
  --page-row-h: 72px;
}

@media (max-width: 1359px) {
  .library-page {
    --page-row-h: 56px;
  }
}

/* 压到 td 上，不是 tr：table 布局里 tr 的 height 只是"建议值"，
   内容撑多高就是多高（实测 56 / 67 两档并存）。td 的 height 是最小值，
   加上下面 .cell 的 max-height 才真正把每行钉成同一个高度。 */
.library-page :deep(.el-table td.el-table__cell) {
  height: var(--page-row-h);
}

.library-page :deep(.el-table .cell) {
  max-height: var(--page-row-h);
  overflow: hidden;
}

/* 标题最多两行（窄屏一行），超出省略。line-clamp 必须配 min-width:0 ——
   flex 子项默认 min-width:auto，不加的话这条永远不生效。 */
.library-page .doc-title {
  align-items: flex-start;
  min-width: 0;
}

.doc-title__link {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-width: 0;
}

@media (max-width: 1359px) {
  .doc-title__link {
    -webkit-line-clamp: 1;
    line-clamp: 1;
  }
}

/* 来源 / 范围合列：上下双行，加起来不超过 40px */
.doc-src {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  line-height: 1.4;
}

.doc-src__type {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}


/* ---- 合并重复文献对话框（2026-11-27） ---- */
.merge-hint {
  margin: 0 0 var(--scia-space-3);
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.merge-list {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
  width: 100%;
}

/* EP 的 el-radio 默认是 inline，长标题会溢出；这里改成块级两行 */
.merge-list .el-radio {
  display: flex;
  align-items: flex-start;
  height: auto;
  margin-right: 0;
  padding: 8px 10px;
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius-tag);
}

.merge-list .el-radio.is-checked {
  border-color: var(--scia-primary);
  background: var(--scia-primary-soft);
}

.merge-item__title {
  display: block;
  line-height: 1.5;
  white-space: normal;
  word-break: break-word;
}

.merge-item__meta {
  display: block;
  font-size: 11px;
  color: var(--scia-text-muted);
}
</style>
