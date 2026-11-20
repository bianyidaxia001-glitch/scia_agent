<script setup lang="ts">
/**
 * 论文撰写与修改（菜单 #9）。
 *
 * 布局：左侧草稿列表 + 右侧章节树与编辑区。
 *
 * 三个必须做对的点：
 * 1. **生成提示要显示**：`notice` 说明这一章依据什么素材写成。现有文献库只有摘要级信息，
 *    不显示提示会让人以为模型读到了全文 —— 答辩被追问「数据哪来的」会当场穿帮。
 * 2. **保存带版本号**：`expected_revision` 不匹配时后端返回 409，
 *    提示用户刷新，避免两个标签页互相覆盖。
 * 3. **生成是慢操作**：单章生成走 5 分钟超时，期间按钮置灰并显示进度，不能让人以为卡死。
 */
import { ElInput, ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onMounted, reactive, ref } from "vue";

import {
  apiAddCitation,
  apiCreatePaper,
  apiDeletePaper,
  apiExportPaperWord,
  apiGeneratePaperSection,
  apiGetPaper,
  apiGetPaperExportAvailability,
  apiListPapers,
  apiListPaperSections,
  apiRemoveCitation,
  apiRenumberCitations,
  apiRewriteSelection,
  apiSavePaperSection,
  apiUpdatePaper,
} from "@/api/papers";
import { ApiRequestError } from "@/api/http";
import { apiListDocuments } from "@/api/library";
import EmptyState from "@/components/EmptyState.vue";
import FlowNext from "@/components/FlowNext.vue";
import PaperPreview from "@/components/PaperPreview.vue";
import WorkTrace from "@/components/WorkTrace.vue";
import type { DocumentItem } from "@/types/api";
import type {
  CitationPoolItem,
  MaterialLevel,
  PaperDraft,
  PaperExportAvailability,
  PaperRewriteResult,
  PaperSection,
  RewriteMode,
  SectionKind,
} from "@/types/research";
import { formatDateTime } from "@/utils/format";
import {
  charsDelta,
  listSnapshots,
  pushSnapshot,
  reasonLabel,
  removeSnapshot,
  type SectionSnapshot,
} from "@/utils/paperSnapshot";
import { insertAtSelection, summarizeRenumber } from "@/utils/citation";
import {
  MAX_REWRITE_CHARS,
  describeDelta,
  isMidWordSelection,
  readSelection,
  replaceAnchor,
  type RewriteAnchor,
} from "@/utils/rewrite";

/** 素材层次的显示文案。生成后显示在章节上方，提醒作者核实。 */
const MATERIAL_LABELS: Record<MaterialLevel, string> = {
  abstract_only: "素材：文献摘要级",
  no_material: "素材：无（模型推演）",
  user_provided: "素材：作者提供",
};

const MATERIAL_TONES: Record<MaterialLevel, string> = {
  abstract_only: "warn",
  no_material: "danger",
  user_provided: "ok",
};

/* ---------------- 章节来源标记（线 B P1）----------------
 *
 * 「被问这哪来的，答得出」是这个功能的唯一目的。
 *
 * 原来素材提示只在生成后出现一次（lastNotice），切走再切回就淡了。
 * 现在并成标题旁一个**常驻徽章**：任何时候看这一章，都能直接说出
 * 它是模型基于什么素材生成的，还是自己写的。
 *
 * 判断依据就是后端已有 `generation_meta.material_level`，不新增字段、
 * 不新增存储 —— 缺的是"把它常驻显示"这一步。
 */
interface SectionOrigin {
  label: string;
  tone: "ok" | "warn" | "danger" | "own";
  tip: string;
}

/**
 * 传给 WorkTrace 的章节列表（缩成 id + title）。
 * 有它，导师意见才能锚定到具体某一章。
 */
const sectionOptions = computed<{ id: string; title: string }[]>(() =>
  sections.value.map((sec) => ({ id: sec.id, title: sec.title })),
);

const sectionOrigin = computed<SectionOrigin | null>(() => {
  const sec = activeSection.value;
  if (sec === null) {
    return null;
  }
  const meta = sec.generation_meta as
    | { notice?: string; material_level?: MaterialLevel }
    | undefined;

  if (meta?.material_level !== undefined) {
    return {
      label: MATERIAL_LABELS[meta.material_level],
      tone: MATERIAL_TONES[meta.material_level] as SectionOrigin["tone"],
      tip: meta.notice ?? "这一章由模型基于素材生成，关键论断请核实",
    };
  }
  return {
    label: "自己写",
    tone: "own",
    tip: "这一章没有生成留痕，是你自己写的",
  };
});

const STATUS_LABELS: Record<string, string> = {
  drafting: "撰写中",
  review: "内部审阅",
  submitted: "已投稿",
  archived: "已归档",
};

/* ---------------- 草稿列表 ---------------- */
const drafts = ref<PaperDraft[]>([]);
const listLoading = ref(false);
const listTotal = ref(0);

/* ---------------- 当前草稿与章节 ---------------- */
const current = ref<PaperDraft | null>(null);
const sections = ref<PaperSection[]>([]);
const activeSectionId = ref<string>("");
const detailLoading = ref(false);

const activeSection = computed(() =>
  sections.value.find((s) => s.id === activeSectionId.value) ?? null,
);

/** 编辑区草稿内容。与 activeSection.content 分开，避免输入时就污染原数据。 */
const editorContent = ref("");
const editorDirty = ref(false);

const generating = ref(false);
const saving = ref(false);

/* ---------------- 段级快照（P1 补齐）----------------
 *
 * 「看不出这段改了三遍、也看不出是生成还是自写」是方案里的原话问题。
 * 来源标记解决了「哪来的」，快照解决「改了几遍、退不退得回去」。
 *
 * ## 什么时机拍
 *
 * 只在**会覆盖正文**的两个动作之前拍：保存、生成。不拍「打开/切换」——
 * 那会产生一堆内容相同的记录，把真正的那两版挤掉。
 *
 * ## 为什么恢复也要先拍
 *
 * 恢复本身也是一次覆盖。不拍的话，「恢复错了」就再也回不来 ——
 * 那这个功能就从"保险"变成了"新的风险"。
 */
const snapshots = ref<SectionSnapshot[]>([]);
const historyOpen = ref(false);
const snapshotPick = ref<SectionSnapshot | null>(null);

function refreshSnapshots(): void {
  const id = activeSection.value?.id ?? "";
  snapshots.value = id === "" ? [] : listSnapshots(id);
  snapshotPick.value = snapshots.value[0] ?? null;
}

/** 拍一张再继续 —— 调用处紧跟真正的写操作 */
function takeSnapshot(reason: "save" | "generate" | "restore"): void {
  const section = activeSection.value;
  if (!section) return;
  snapshots.value = pushSnapshot(section.id, {
    content: section.content,
    reason,
    revision: section.revision,
  });
  snapshotPick.value = snapshots.value[0] ?? null;
}

function openHistory(): void {
  refreshSnapshots();
  snapshotPick.value = snapshots.value[0] ?? null;
  historyOpen.value = true;
}

/** 载入某一版到编辑区：只改编辑器，不写服务端 —— 与「改写选中」的约定一致 */
function restoreSnapshot(): void {
  const snap = snapshotPick.value;
  if (snap === null) return;
  // 先把当前内容拍下来，否则「恢复错了」无法回退
  takeSnapshot("restore");
  editorContent.value = snap.content;
  editorDirty.value = true;
  historyOpen.value = false;
  ElMessage.success("已载入这一版，点「保存」后才会写入");
}

function dropSnapshot(): void {
  const snap = snapshotPick.value;
  const section = activeSection.value;
  if (snap === null || !section) return;
  snapshots.value = removeSnapshot(section.id, snap.id);
  snapshotPick.value = snapshots.value[0] ?? null;
}

/** 对比框里那行「1200 → 900 字」 */
const historyDelta = computed<string>(() =>
  snapshotPick.value === null ? "" : charsDelta(snapshotPick.value.content, editorContent.value),
);

/** 快照时间显示成「11-17 15:20」 */
function snapshotTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (n: number): string => String(n).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}`;
}

/** 最近一次生成的提示，显示在编辑区上方 */
const lastNotice = ref("");
const lastMaterialLevel = ref<MaterialLevel | null>(null);

/* ---------------- 新建对话框 ---------------- */
const createVisible = ref(false);
const createForm = reactive({ title: "", target_venue: "" });
const creating = ref(false);

/** 整篇预览。数据直接复用 sections（打开论文时已全量加载），零请求。 */
const previewVisible = ref(false);

/* ---------------- 引用池（C04） ---------------- */
const editorInputRef = ref<InstanceType<typeof ElInput> | null>(null);
/**
 * 记住 textarea 的光标位置。
 *
 * `valid` 是必需的：初始 `{0, 0}` 与「用户把光标放在第 0 个字符」无法区分，
 * 不加标记就会把「想插在开头」误判成「没有选区 → 追加到末尾」。
 */
const savedSelection = ref<{ start: number; end: number; valid: boolean }>({
  start: 0,
  end: 0,
  valid: false,
});
const citationBusy = ref(false);

const isReferencesSection = computed(
  () => activeSection.value?.section_kind === "references",
);
const citationPool = computed<CitationPoolItem[]>(() => current.value?.citation_pool ?? []);

/* ---------------- 选中段落改写（C03） ---------------- */

/**
 * 四种改写模式。与后端 `RewriteMode` 一一对应，顺序即按钮顺序。
 *
 * 为什么四个都要：验收标准明写「四种模式都能用」。它们的提示词在后端
 * 各不相同（`services/paper.py` 的 `_REWRITE_MODES`），不是同一个功能换标签。
 */
const REWRITE_MODES: Array<{ value: RewriteMode; label: string; hint: string }> = [
  { value: "polish", label: "润色", hint: "保持原意，只改表达：修病句、理语序、统一术语" },
  { value: "shorten", label: "缩写", hint: "压掉冗余，保留全部信息点，约缩到 60%" },
  { value: "expand", label: "扩写", hint: "补足因果与过渡，约扩到 1.5 倍；不新增事实" },
  { value: "academic", label: "换学术语气", hint: "去口语、少主观判断、适度名词化" },
];

const rewriteVisible = ref(false);
const rewriteLoading = ref(false);
const rewriteMode = ref<RewriteMode>("polish");
const rewriteInstruction = ref("");
/** 发请求那一刻锁定的原文与选区：结果回来后要用当时的选区替换，而不是现在的。 */
const rewriteAnchor = ref<RewriteAnchor | null>(null);
const rewriteResult = ref<PaperRewriteResult | null>(null);

/** 当前选区是否有内容可选（决定「改写选中段落」按钮是否可点）。 */
const hasSelection = computed(() => readSelection(editorContent.value, savedSelection.value).length > 0);
const selectedCharCount = computed(
  () => readSelection(editorContent.value, savedSelection.value).length,
);

/** 打开改写面板。必须先有选区 —— 空选区调用后端只会拿到 REWRITE_EMPTY_TEXT。 */
function openRewrite(): void {
  if (!activeSection.value) {
    ElMessage.warning("请先选择章节");
    return;
  }
  if (isReferencesSection.value) {
    ElMessage.info("参考文献章由引用池自动渲染，不能改写");
    return;
  }
  const text = readSelection(editorContent.value, savedSelection.value);
  if (!text.trim()) {
    ElMessage.warning("请先在正文里选中要改写的一段");
    return;
  }
  if (text.length > MAX_REWRITE_CHARS) {
    // 与后端 max_length 对齐，提前拦掉，省一次必然失败的请求
    ElMessage.warning(
      `选中的内容有 ${text.length} 字，超过单次改写上限 ${MAX_REWRITE_CHARS} 字，请分段处理`,
    );
    return;
  }
  const sel = savedSelection.value;
  rewriteAnchor.value = { text, start: sel.start, end: sel.end };
  rewriteResult.value = null;
  rewriteInstruction.value = "";
  rewriteMode.value = "polish";
  rewriteVisible.value = true;

  // 选区切在词中间时提醒一句，但不拦 —— 实测会出现「孔隙较多。多的，说明…」
  // 这种断句，用户第一反应会以为是 bug。
  if (isMidWordSelection(editorContent.value, { start: sel.start, end: sel.end })) {
    ElMessage.warning("选区似乎切在句中，替换后前后可能接不上；建议对齐到句号或逗号");
  }

  void runRewrite();
}

/** 用当前 `rewriteAnchor` 里的原文去请求一版改写。 */
async function runRewrite(): Promise<void> {
  const anchor = rewriteAnchor.value;
  if (!anchor || !current.value) return;
  rewriteLoading.value = true;
  try {
    // 章节开头一段作为语气参照，帮模型判断这段该用什么调子。
    // 传 200 字而不是整章：给全文模型会倾向重写整章。
    const head = editorContent.value.slice(0, 200);
    rewriteResult.value = await apiRewriteSelection(current.value.id, {
      text: anchor.text,
      mode: rewriteMode.value,
      instruction: rewriteInstruction.value.trim() || null,
      context: head && head !== anchor.text ? head : null,
    });
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "改写失败");
    rewriteResult.value = null;
  } finally {
    rewriteLoading.value = false;
  }
}

/**
 * 采纳：把改写结果替换回**当初选中的那一段**。
 *
 * 只在编辑框里改，不自动保存 —— 用户还要能撤销、能继续改别处。保存走既有的
 * 「保存」按钮（带 expected_revision 乐观锁）。
 *
 * 必须用 `rewriteAnchor` 而不是当前 `savedSelection`：等结果的这几秒里用户
 * 可能点了别处，焦点一变选区就重置了。`replaceAnchor` 会先校验锚点处的文字
 * 是否还是当初那段，不是就拒绝（`stale`），绝不写到错的位置。
 */
async function adoptRewrite(): Promise<void> {
  const anchor = rewriteAnchor.value;
  const result = rewriteResult.value;
  if (!anchor || !result) return;

  const outcome = replaceAnchor(editorContent.value, anchor, result.rewritten);
  if (outcome.stale) {
    ElMessage.warning("正文在这期间被改动过，改写结果没有采纳。请重新选中那段再改。");
    return;
  }

  editorContent.value = outcome.content;
  onEditorInput();
  rewriteVisible.value = false;

  await nextTick();
  const el = getTextarea();
  if (el) {
    el.focus();
    el.setSelectionRange(outcome.caret, outcome.caret);
    savedSelection.value = { start: outcome.caret, end: outcome.caret, valid: true };
  }
  ElMessage.success("已替换到正文，记得点「保存」写入");
}

function closeRewrite(): void {
  rewriteVisible.value = false;
  rewriteResult.value = null;
  rewriteAnchor.value = null;
}


/* ---------------- 添加引用：从文献库挑 ---------------- */
const citationPickVisible = ref(false);
const pickKeyword = ref("");
const pickLoading = ref(false);
const pickItems = ref<DocumentItem[]>([]);
/** 已在引用池里的 document_id，列表里要置灰避免重复点。 */
const pickedIds = computed(() => new Set(citationPool.value.map((item) => item.document_id)));

async function searchPickable(): Promise<void> {
  pickLoading.value = true;
  try {
    const page = await apiListDocuments({ q: pickKeyword.value.trim(), page: 1, page_size: 20 });
    pickItems.value = page.items;
  } catch (error) {
    ElMessage.error(messageOf(error, "加载文献列表失败"));
  } finally {
    pickLoading.value = false;
  }
}

function openCitationPicker(): void {
  citationPickVisible.value = true;
  pickKeyword.value = "";
  void searchPickable();
}

async function addCitation(item: DocumentItem): Promise<void> {
  const draft = current.value;
  if (!draft) return;
  citationBusy.value = true;
  try {
    const result = await apiAddCitation(draft.id, item.id);
    await refreshAfterCitation(result.draft);
    ElMessage.success("已加入引用池，参考文献章已更新");
  } catch (error) {
    ElMessage.error(messageOf(error, "添加引用失败"));
  } finally {
    citationBusy.value = false;
  }
}

/* ---------------- 导出 Word（C05） ---------------- */
const exportAvailability = ref<PaperExportAvailability | null>(null);
const exporting = ref(false);

function getTextarea(): HTMLTextAreaElement | null {
  // ElInput 的根是 <div class="el-textarea">，真正的输入框在里面。
  // 每次现取而不是缓存：v-if / v-else 切换会让 textarea 重建，缓存会指向旧实例。
  const root = editorInputRef.value?.$el as HTMLElement | undefined;
  return root?.querySelector<HTMLTextAreaElement>("textarea") ?? null;
}

function onEditorBlur(): void {
  const el = getTextarea();
  if (el) savedSelection.value = { start: el.selectionStart, end: el.selectionEnd, valid: true };
}

function onEditorSelect(): void {
  // 拖选、点击、键盘移动都会触发 select，实时记录比只在 blur 记更准
  const el = getTextarea();
  if (el) savedSelection.value = { start: el.selectionStart, end: el.selectionEnd, valid: true };
}

async function insertCitation(index: number): Promise<void> {
  if (!activeSection.value) {
    ElMessage.warning("请先选择要插入引用的章节");
    return;
  }
  if (isReferencesSection.value) {
    ElMessage.info("参考文献章由引用池自动生成，无需手动插入");
    return;
  }

  const token = `[${index}]`;
  const base = editorContent.value;
  const { text, caret } = savedSelection.value.valid
    ? insertAtSelection(base, savedSelection.value.start, savedSelection.value.end, token)
    : // 没有有效光标时追加到末尾，不把 [n] 硬塞到第 0 个字符
      { text: base + token, caret: base.length + token.length };

  editorContent.value = text;
  onEditorInput();

  // 必须等 nextTick：v-model 的更新是异步的，同步 setSelectionRange 时
  // textarea 还是旧文本，caret 超出 length 会被截断到末尾
  await nextTick();
  const el = getTextarea();
  if (el) {
    el.focus(); // focus 必须在 setSelectionRange 之前，否则焦点会重置光标
    el.setSelectionRange(caret, caret);
    savedSelection.value = { start: caret, end: caret, valid: true };
  }
}

/** 引用池操作会同时改正文与参考文献章，必须整篇重载，不能只换一章。 */
async function refreshAfterCitation(draft: PaperDraft): Promise<void> {
  current.value = draft;
  const list = await apiListPaperSections(draft.id);
  sections.value = list;
  const stillThere = list.find((s) => s.id === activeSectionId.value);
  if (!stillThere) {
    activeSectionId.value = list[0]?.id ?? "";
    syncEditor();
    return;
  }
  if (!editorDirty.value) {
    syncEditor();
  } else {
    // 保护用户输入优先：重编号会改正文，直接覆盖编辑器会丢掉刚手打的内容
    ElMessage.warning("当前章节有未保存的修改，重编号结果未同步到编辑器，请保存后刷新查看");
  }
}

async function removeCitation(item: CitationPoolItem): Promise<void> {
  const draft = current.value;
  if (!draft) return;
  try {
    await ElMessageBox.confirm(
      "移除后参考文献章会重新生成，正文里原有的引用标记不会自动删除。确定移除？",
      "移除引用",
      { type: "warning", confirmButtonText: "移除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }

  citationBusy.value = true;
  try {
    const result = await apiRemoveCitation(draft.id, item.document_id);
    await refreshAfterCitation(result.draft);
    if (result.warnings.length > 0) {
      ElMessage.warning(result.warnings.join("；"));
    } else {
      ElMessage.success("已移除");
    }
  } catch (error) {
    ElMessage.error(messageOf(error, "移除引用失败"));
  } finally {
    citationBusy.value = false;
  }
}

async function renumber(): Promise<void> {
  const draft = current.value;
  if (!draft) return;
  citationBusy.value = true;
  try {
    const result = await apiRenumberCitations(draft.id);
    await refreshAfterCitation(result.draft);
    ElMessage.warning(summarizeRenumber(result));
  } catch (error) {
    ElMessage.error(messageOf(error, "重排失败"));
  } finally {
    citationBusy.value = false;
  }
}

async function exportWord(): Promise<void> {
  const draft = current.value;
  if (!draft) return;
  if (!exportAvailability.value?.available) {
    ElMessage.warning(
      exportAvailability.value?.reason || "Word 导出不可用，请先在服务器安装 python-docx",
    );
    return;
  }
  exporting.value = true;
  try {
    await apiExportPaperWord(draft.id);
    ElMessage.success("已开始下载");
  } catch (error) {
    ElMessage.error(messageOf(error, "导出失败"));
  } finally {
    exporting.value = false;
  }
}

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.code === "SECTION_REVISION_CONFLICT") {
      return "这一章已被修改（可能开了两个页面），请刷新后再保存";
    }
    if (error.code === "LLM_NOT_CONFIGURED") {
      return "尚未配置大模型，请在 backend/.env 中填写 LLM_BASE_URL 与 LLM_MODEL";
    }
    // 兜底：前端已经不渲染参考文献章的 textarea 了，但别人漏改时给句人话
    if (error.code === "SECTION_READONLY") {
      return "参考文献由引用池自动生成，不能直接编辑";
    }
    if (error.code === "DOCX_NOT_INSTALLED") {
      return "服务器未安装 python-docx，无法导出 Word";
    }
    if (error.code === "PAPER_EMPTY") {
      return "这篇论文还没有正文内容，导出会产生空文件，因此已取消";
    }
    return error.message || fallback;
  }
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}

async function loadDrafts(): Promise<void> {
  listLoading.value = true;
  try {
    const page = await apiListPapers({ page: 1, page_size: 50 });
    drafts.value = page.items;
    listTotal.value = page.total;
  } catch (error) {
    ElMessage.error(messageOf(error, "加载论文列表失败"));
  } finally {
    listLoading.value = false;
  }
}

async function openDraft(id: string): Promise<void> {
  if (editorDirty.value) {
    try {
      await ElMessageBox.confirm(
        "当前章节有未保存的修改，切换草稿会丢失。确定继续吗？",
        "未保存的修改",
        { type: "warning", confirmButtonText: "继续", cancelButtonText: "留在这" },
      );
    } catch {
      return;
    }
  }
  detailLoading.value = true;
  try {
    const [draft, list, availability] = await Promise.all([
      apiGetPaper(id),
      apiListPaperSections(id),
      // 自检失败不该挡住正文查看，兜底成 null（按钮置灰）
      apiGetPaperExportAvailability(id).catch(() => null),
    ]);
    current.value = draft;
    sections.value = list;
    exportAvailability.value = availability;
    // 默认选第一个非空章节，全空则选第一章
    const firstFilled = list.find((s) => s.content.trim().length > 0) ?? list[0];
    activeSectionId.value = firstFilled?.id ?? "";
    syncEditor();
  } catch (error) {
    ElMessage.error(messageOf(error, "加载论文详情失败"));
  } finally {
    detailLoading.value = false;
  }
}

function syncEditor(): void {
  editorContent.value = activeSection.value?.content ?? "";
  editorDirty.value = false;
  lastNotice.value = "";
  lastMaterialLevel.value = null;
  // 切章后旧光标位置对新章没有意义，必须清掉，否则会把 [n] 插到错误的位置
  savedSelection.value = { start: 0, end: 0, valid: false };
  refreshSnapshots();
}

function selectSection(id: string): void {
  if (id === activeSectionId.value) return;
  if (editorDirty.value) {
    ElMessage.warning("当前章节有未保存的修改，先保存再切换");
    return;
  }
  activeSectionId.value = id;
  syncEditor();
  // 有生成留痕的章节，重新进入时把提示带出来
  const meta = activeSection.value?.generation_meta as
    | { notice?: string; material_level?: MaterialLevel }
    | undefined;
  if (meta?.notice) {
    lastNotice.value = meta.notice;
    lastMaterialLevel.value = meta.material_level ?? null;
  }
}

function onEditorInput(): void {
  if (activeSection.value && editorContent.value !== activeSection.value.content) {
    editorDirty.value = true;
  }
}

async function saveSection(): Promise<void> {
  const section = activeSection.value;
  if (!section) return;
  saving.value = true;
  try {
    // 覆盖前留底：`section.content` 是服务端那一版，下面的请求会把它换掉
    if (editorContent.value !== section.content) takeSnapshot("save");
    const updated = await apiSavePaperSection(section.id, {
      content: editorContent.value,
      expected_revision: section.revision,
    });
    // 就地更新，避免整篇重载
    const index = sections.value.findIndex((s) => s.id === updated.id);
    if (index >= 0) sections.value[index] = updated;
    editorDirty.value = false;
    ElMessage.success(`已保存（第 ${updated.revision} 版）`);
  } catch (error) {
    ElMessage.error(messageOf(error, "保存失败"));
  } finally {
    saving.value = false;
  }
}

async function generateCurrent(): Promise<void> {
  const draft = current.value;
  const section = activeSection.value;
  if (!draft || !section) return;
  if (section.section_kind === "references") {
    ElMessage.info("参考文献由引用池生成，不支持自动撰写");
    return;
  }
  if (editorDirty.value) {
    ElMessage.warning("当前章节有未保存的修改，生成会覆盖它。请先保存或撤销修改");
    return;
  }
  // 生成一定会覆盖正文，先留底 —— 这是「改了三遍，第一版更好」唯一的退路
  takeSnapshot("generate");
  generating.value = true;
  try {
    const result = await apiGeneratePaperSection(draft.id, {
      section_kind: section.section_kind as SectionKind,
    });
    const index = sections.value.findIndex((s) => s.id === result.section.id);
    if (index >= 0) sections.value[index] = result.section;
    editorContent.value = result.section.content;
    editorDirty.value = false;
    lastNotice.value = result.notice;
    lastMaterialLevel.value = result.material_level;
    ElMessage.success("已生成，请核对内容与素材提示");
  } catch (error) {
    ElMessage.error(messageOf(error, "生成失败"));
  } finally {
    generating.value = false;
  }
}

async function saveMeta(patch: {
  title?: string;
  status?: string;
  target_venue?: string | null;
}): Promise<void> {
  const draft = current.value;
  if (!draft) return;
  try {
    const updated = await apiUpdatePaper(draft.id, patch as never);
    current.value = updated;
    const index = drafts.value.findIndex((d) => d.id === updated.id);
    if (index >= 0) drafts.value[index] = updated;
    ElMessage.success("已更新");
  } catch (error) {
    ElMessage.error(messageOf(error, "更新失败"));
  }
}

async function createDraft(): Promise<void> {
  if (!createForm.title.trim()) {
    ElMessage.warning("请填写论文标题");
    return;
  }
  creating.value = true;
  try {
    const draft = await apiCreatePaper({
      title: createForm.title.trim(),
      target_venue: createForm.target_venue.trim() || null,
    });
    createVisible.value = false;
    createForm.title = "";
    createForm.target_venue = "";
    await loadDrafts();
    await openDraft(draft.id);
    ElMessage.success("已创建，章节框架已预置");
  } catch (error) {
    ElMessage.error(messageOf(error, "创建失败"));
  } finally {
    creating.value = false;
  }
}

async function removeDraft(draft: PaperDraft): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除《${draft.title}》吗？正文内容会一并删除，无法恢复。`,
      "删除论文",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await apiDeletePaper(draft.id);
    if (current.value?.id === draft.id) {
      current.value = null;
      sections.value = [];
      activeSectionId.value = "";
      editorContent.value = "";
    }
    await loadDrafts();
    ElMessage.success("已删除");
  } catch (error) {
    ElMessage.error(messageOf(error, "删除失败"));
  }
}

function sectionCharCount(section: PaperSection): number {
  return section.content?.length ?? 0;
}

/**
 * 全文正文字数，**不含参考文献**。
 *
 * 口径必须和后端 `paper.total_chars` 一致：参考文献由引用池自动生成、
 * 不是作者写的，算进去会让「正文 53 字」在左侧卡片显示 53、在顶部显示 747，
 * 同一页两个数字互相矛盾，答辩时被追问会很尴尬。
 */
const totalChars = computed(() =>
  sections.value
    .filter((s) => s.section_kind !== "references")
    .reduce((sum, s) => sum + sectionCharCount(s), 0),
);

onMounted(loadDrafts);
</script>

<template>
  <div class="paper-page">
    <!-- 我的痕迹：论文页额外传 sections，这样导师意见能锚定到具体章节 -->
    <WorkTrace :sections="sectionOptions" />

    <!-- 页面级页头（P1-4）。这里用 `.page-head--compact` 承载**论文标题**，不是页面名：
         compact 档的 h1 = 20px，正好是"比 24 低一档但仍是标题"的位置，零特例。
         页面名「论文撰写与修改」由侧栏与顶栏面包屑承担，不再进页头。
         三个必须注意的点：
           ① 必须包 `.page-head__text` —— `.page-head` 是 flex + space-between，
              直接放三个子元素会横排成一行；__text 还带 min-width:0，长标题靠它收缩。
           ② `current?.title ?? "论文"` —— 原 h1 在 v-else-if="current" 分支内，
              提到页面级后无草稿时 current 为 null，不兜底就会渲染出一个 20px 空白块。
           ③ h1 单行省略（见 scoped 里的 .paper-page > .page-head h1），
              40 字以上的标题折行会把编辑区再推下 25px。 -->
    <header class="page-head page-head--compact">
      <div class="page-head__text">
        <p class="page-eyebrow">产出</p>
        <h1 :title="current?.title">{{ current?.title ?? "论文" }}</h1>
        <p class="page-sub">逐章生成、逐段修改，引用可回溯</p>
      </div>
    </header>

    <!-- 双栏区单独包一层：根容器要腾出高度放底部的「下一步」条，
         不包的话 FlowNext 会被塞进 flex 行里当成第三列 -->
    <div class="paper-cols">
    <!-- 左：草稿列表 -->
    <aside class="paper-side">
      <header class="paper-side__head">
        <h2>论文草稿</h2>
        <!-- P1-4 · 规则 5：页面级主按钮只留一个（章节「生成这一章」）。
             新建是低频入口，降为默认按钮仍然可见，只是不再抢主色。 -->
        <el-button size="small" @click="createVisible = true">
          新建
        </el-button>
      </header>

      <div v-loading="listLoading" class="paper-side__list">
        <EmptyState
          v-if="!listLoading && drafts.length === 0"
          description="还没有论文草稿"
          hint="点右上角「新建」，系统会自动预置摘要/引言/方法/结果/讨论/结论各章，并附一个由引用池生成的参考文献章"
          tone="document"
          compact
        />
        <button
          v-for="draft in drafts"
          :key="draft.id"
          type="button"
          class="draft-card"
          :class="{ 'draft-card--active': current?.id === draft.id }"
          @click="openDraft(draft.id)"
        >
          <div class="draft-card__title">{{ draft.title }}</div>
          <div class="draft-card__meta">
            <span class="draft-card__status">{{ STATUS_LABELS[draft.status] ?? draft.status }}</span>
            <span v-if="draft.target_venue" class="draft-card__venue">{{ draft.target_venue }}</span>
          </div>
          <div class="draft-card__foot">
            <span>{{ draft.total_chars }} 字</span>
            <span>{{ formatDateTime(draft.updated_at) }}</span>
            <el-button
              link
              type="danger"
              size="small"
              @click.stop="removeDraft(draft)"
            >
              删除
            </el-button>
          </div>
        </button>
      </div>

      <footer v-if="listTotal > 0" class="paper-side__foot">
        共 {{ listTotal }} 篇
      </footer>
    </aside>

    <!-- 右：章节树 + 编辑区 -->
    <section class="paper-main">
      <EmptyState
        v-if="!current && !detailLoading"
        description="从左侧选一篇论文，或新建一篇"
        hint="新建后可以先逐章生成，再逐段修改。生成内容会标注素材依据，请据此核对。"
        tone="document"
      />

      <div v-else-if="current" v-loading="detailLoading" class="paper-body">
        <!-- 顶部元信息 -->
        <!-- ⚠️ 这是**编辑器内的稿件元信息头**，不是页面级页头（两者名字只差一个字母）。
             论文标题已在页面级 .page-head h1 里，这里不再重复渲染 h1 ——
             一页两个 h1 既违反「全页唯一 H1」，也是同一句话出现两遍。 -->
        <header class="paper-head">
          <div class="paper-head__main">
            <div class="paper-head__meta">
              <el-tag size="small" type="info">
                {{ STATUS_LABELS[current.status] ?? current.status }}
              </el-tag>
              <span v-if="current.target_venue" class="paper-head__venue">
                目标：{{ current.target_venue }}
              </span>
              <span class="paper-head__chars">全文 {{ totalChars }} 字</span>
            </div>
          </div>
          <div class="paper-head__actions">
            <el-button size="small" @click="previewVisible = true">整篇预览</el-button>
            <el-button
              size="small"
              :loading="exporting"
              :disabled="!exportAvailability?.available"
              :title="exportAvailability?.available ? '' : (exportAvailability?.reason ?? '正在检查导出环境…')"
              @click="exportWord"
            >
              导出 Word
            </el-button>
            <el-dropdown trigger="click" @command="(cmd: string) => saveMeta({ status: cmd })">
              <el-button size="small">改状态 ▾</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item
                    v-for="(label, key) in STATUS_LABELS"
                    :key="key"
                    :command="key"
                  >
                    {{ label }}
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </header>

        <!-- 导出不可用：必须说明原因，不能只置灰 -->
        <div v-if="exportAvailability && !exportAvailability.available" class="warn-banner">
          <span class="warn-banner__icon">!</span>
          <div class="warn-banner__text">
            <strong>Word 导出当前不可用</strong>
            <p>{{ exportAvailability.reason }}</p>
          </div>
        </div>

        <div class="paper-columns">
          <!-- 章节树 -->
          <nav class="section-tree" aria-label="章节列表">
            <button
              v-for="section in sections"
              :key="section.id"
              type="button"
              class="section-item"
              :class="{
                'section-item--active': section.id === activeSectionId,
                'section-item--empty': sectionCharCount(section) === 0,
              }"
              @click="selectSection(section.id)"
            >
              <span class="section-item__title">{{ section.title }}</span>
              <span class="section-item__count">
                {{ sectionCharCount(section) > 0 ? `${sectionCharCount(section)} 字` : "未填写" }}
              </span>
            </button>
          </nav>

          <!-- 编辑区 -->
          <div class="section-editor">
            <div class="section-editor__toolbar">
              <div class="section-editor__title">
                {{ activeSection?.title ?? "选择一章" }}
                <span v-if="activeSection" class="section-editor__rev">
                  第 {{ activeSection.revision }} 版
                </span>
                <!-- 来源标记：常驻，不是生成后的临时提示。
                     被问「这段哪来的」时，看一眼就答得出。 -->
                <span
                  v-if="sectionOrigin"
                  class="section-origin"
                  :class="`section-origin--${sectionOrigin.tone}`"
                  :title="sectionOrigin.tip"
                >
                  {{ sectionOrigin.label }}
                </span>
              </div>
              <div class="section-editor__actions">
                <el-tooltip
                  :content="
                    hasSelection
                      ? `改写选中的 ${selectedCharCount} 字`
                      : '先在正文里选中要改写的一段'
                  "
                  placement="top"
                >
                  <el-button
                    size="small"
                    :disabled="!hasSelection || isReferencesSection"
                    @click="openRewrite"
                  >
                    改写选中
                  </el-button>
                </el-tooltip>
                <!-- P1-4：论文页的日常动作是"继续写/生成下一章"，所以主按钮放在这里。
                     原来这里是默认按钮、而「保存」是 primary —— 保存是状态确认，
                     而且没改动时恒为「已保存/禁用」，squint 测试抓不到它。 -->
                <el-button
                  size="small"
                  type="primary"
                  :loading="generating"
                  :disabled="!activeSection || activeSection.section_kind === 'references'"
                  @click="generateCurrent"
                >
                  {{ generating ? "生成中…" : "生成这一章" }}
                </el-button>
                <el-tooltip
                  content="看这一章改过哪几版，可并排对比、可载回"
                  placement="top"
                >
                  <el-button
                    size="small"
                    :disabled="snapshots.length === 0"
                    @click="openHistory"
                  >
                    历史{{ snapshots.length > 0 ? ` ${snapshots.length}` : "" }}
                  </el-button>
                </el-tooltip>
                <el-button
                  size="small"
                  v-if="!isReferencesSection"
                  :loading="saving"
                  :disabled="!editorDirty"
                  @click="saveSection"
                >
                  {{ editorDirty ? "保存" : "已保存" }}
                </el-button>
              </div>
            </div>

            <!-- 参考文献章是只读的：不是把 textarea 禁用，而是根本不渲染它 -->
            <div v-if="isReferencesSection" class="section-editor__readonly">
              参考文献由「引用池」自动生成并编号，不能直接编辑。请用下方面板添加 / 移除文献。
            </div>

            <!-- 生成提示：必须显示，说明内容依据 -->
            <div
              v-if="lastNotice"
              class="gen-notice"
              :class="`gen-notice--${MATERIAL_TONES[lastMaterialLevel ?? 'abstract_only']}`"
            >
              <span v-if="lastMaterialLevel" class="gen-notice__badge">
                {{ MATERIAL_LABELS[lastMaterialLevel] }}
              </span>
              <span class="gen-notice__text">{{ lastNotice }}</span>
            </div>

            <!-- 引用池：参考文献章的唯一数据来源 -->
            <div v-if="citationPool.length > 0 || !isReferencesSection" class="citation-panel">
              <div class="citation-panel__head">
                <span class="citation-panel__title">引用池（{{ citationPool.length }} 条）</span>
                <div class="citation-panel__ops">
                  <el-button
                    v-if="!isReferencesSection"
                    link
                    type="primary"
                    size="small"
                    :disabled="citationBusy"
                    @click="openCitationPicker"
                  >
                    添加引用
                  </el-button>
                  <el-button
                    link
                    size="small"
                    :disabled="citationPool.length === 0 || citationBusy"
                    @click="renumber"
                  >
                    重排编号
                  </el-button>
                </div>
              </div>

              <p v-if="citationPool.length === 0" class="citation-panel__empty">
                还没有引用。添加后参考文献章会自动生成，点「添加引用」可从文献库挑选。
              </p>
              <ul v-else class="citation-list">
                <li
                  v-for="(item, index) in citationPool"
                  :key="item.document_id"
                  class="citation-item"
                >
                  <span class="citation-item__index">[{{ index + 1 }}]</span>
                  <span class="citation-item__text">{{ item.formatted }}</span>
                  <span class="citation-item__ops">
                    <el-button
                      v-if="!isReferencesSection"
                      link
                      type="primary"
                      size="small"
                      @click="insertCitation(index + 1)"
                    >
                      插入到光标处
                    </el-button>
                    <el-button
                      link
                      type="danger"
                      size="small"
                      :disabled="citationBusy"
                      @click="removeCitation(item)"
                    >
                      移除
                    </el-button>
                  </span>
                </li>
              </ul>
            </div>

            <!-- 参考文献章：只读展示，不渲染 textarea（用户拿不到可编辑入口） -->
            <div v-if="isReferencesSection" class="references-body">
              <p v-if="!activeSection?.content" class="references-body__empty">
                引用池为空。在「引用池」中添加文献后，此处会自动生成参考文献列表。
              </p>
              <pre v-else class="references-body__text">{{ activeSection.content }}</pre>
            </div>
            <el-input
              v-else
              ref="editorInputRef"
              v-model="editorContent"
              type="textarea"
              class="section-editor__input"
              :autosize="{ minRows: 16, maxRows: 40 }"
              placeholder="这一章还没有内容。可以点「生成这一章」得到初稿，也可以直接手写。"
              @input="onEditorInput"
              @blur="onEditorBlur"
              @select="onEditorSelect"
            />
          </div>
        </div>
      </div>
    </section>
    </div>

    <!-- 主流程第 7 步：论文写完去投稿。带上当前草稿标题，投稿页能对上号 -->
    <FlowNext
      step="投稿监测"
      :hint="
        current
          ? `把「${current.title.slice(0, 22)}」带到投稿页登记`
          : '先在左侧选或新建一篇论文，也可以直接去投稿页手动登记'
      "
      to="/submissions"
    />

    <!-- 段级快照：并排看两版，不逐字 diff（方案明确不做全文 diff 引擎） -->
    <el-dialog v-model="historyOpen" title="段级快照" width="880px">
      <p class="snap-hint">
        只留最近 3 版，在「保存」和「生成」之前各留一张底。并排看过、自己判断该退哪一版，
        系统不做逐字比对。
      </p>

      <div class="snap-body">
        <ol class="snap-list">
          <li v-for="snap in snapshots" :key="snap.id">
            <button
              type="button"
              class="snap-item"
              :class="{ 'snap-item--on': snapshotPick?.id === snap.id }"
              @click="snapshotPick = snap"
            >
              <span class="snap-item__time">{{ snapshotTime(snap.at) }}</span>
              <span class="snap-item__meta">
                {{ reasonLabel(snap.reason) }} · 第 {{ snap.revision }} 版 · {{ snap.chars }} 字
              </span>
            </button>
          </li>
        </ol>

        <div class="snap-compare">
          <div class="snap-pane">
            <div class="snap-pane__head">当前编辑区</div>
            <pre class="snap-pane__body">{{ editorContent || "（空）" }}</pre>
          </div>
          <div class="snap-pane">
            <div class="snap-pane__head">选中的快照</div>
            <pre class="snap-pane__body">{{ snapshotPick?.content || "（左侧选一版）" }}</pre>
          </div>
        </div>
      </div>

      <p v-if="historyDelta !== ''" class="snap-delta">{{ historyDelta }}</p>

      <template #footer>
        <el-button size="small" :disabled="snapshotPick === null" @click="dropSnapshot">
          删掉这一版
        </el-button>
        <el-button size="small" @click="historyOpen = false">关闭</el-button>
        <el-button
          size="small"
          type="primary"
          :disabled="snapshotPick === null"
          @click="restoreSnapshot"
        >
          载入这一版
        </el-button>
      </template>
    </el-dialog>

    <!-- 新建对话框 -->
    <el-dialog v-model="createVisible" title="新建论文" width="480px">
      <el-form label-width="88px">
        <el-form-item label="标题" required>
          <el-input
            v-model="createForm.title"
            placeholder="例：激光选区熔化工艺参数对孔隙率的影响"
            maxlength="500"
            show-word-limit
          />
        </el-form-item>
        <el-form-item label="目标期刊">
          <el-input
            v-model="createForm.target_venue"
            placeholder="可留空，之后在投稿台账里填"
            maxlength="300"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createDraft">
          创建
        </el-button>
      </template>
    </el-dialog>
    <!-- 添加引用：从文献库里挑 -->
    <el-dialog v-model="citationPickVisible" title="从文献库添加引用" width="640px">
      <div class="pick-bar">
        <el-input
          v-model="pickKeyword"
          placeholder="按标题 / 作者 / 关键词搜索"
          clearable
          @keyup.enter="searchPickable"
        />
        <el-button :loading="pickLoading" @click="searchPickable">搜索</el-button>
      </div>
      <p class="pick-hint">
        只列出你有权访问的文献。已在引用池中的会标注「已添加」。
      </p>
      <div v-loading="pickLoading" class="pick-list">
        <p v-if="!pickLoading && pickItems.length === 0" class="pick-empty">
          没有匹配的文献。先去「文献库」导入，或换个关键词。
        </p>
        <div v-for="item in pickItems" :key="item.id" class="pick-item">
          <div class="pick-item__main">
            <div class="pick-item__title">{{ item.title }}</div>
            <div class="pick-item__meta">
              <span v-if="item.authors">{{ item.authors }}</span>
              <span v-if="item.year">{{ item.year }}</span>
              <span v-if="item.venue">{{ item.venue }}</span>
            </div>
          </div>
          <el-button
            link
            type="primary"
            size="small"
            :disabled="pickedIds.has(item.id) || citationBusy"
            @click="addCitation(item)"
          >
            {{ pickedIds.has(item.id) ? "已添加" : "添加" }}
          </el-button>
        </div>
      </div>
      <template #footer>
        <el-button @click="citationPickVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- C03 改写面板：左右对照，采纳与否都不动正文 -->
    <el-dialog
      v-model="rewriteVisible"
      title="改写选中段落"
      width="min(94%, 900px)"
      :close-on-click-modal="false"
      @close="closeRewrite"
    >
      <div class="rewrite-modal">
        <!-- 模式切换：四个模式提示词各不相同，这里把差异写出来，别让人以为是同一件事 -->
        <div class="rewrite-modes">
          <el-radio-group v-model="rewriteMode" size="small" :disabled="rewriteLoading" @change="runRewrite">
            <el-radio-button v-for="m in REWRITE_MODES" :key="m.value" :value="m.value">
              {{ m.label }}
            </el-radio-button>
          </el-radio-group>
          <span class="rewrite-modes__hint">
            {{ REWRITE_MODES.find((m) => m.value === rewriteMode)?.hint }}
          </span>
        </div>

        <div class="rewrite-extra">
          <el-input
            v-model="rewriteInstruction"
            size="small"
            maxlength="500"
            placeholder="额外要求（可选），如：保留 [3] 这类引用标记"
            :disabled="rewriteLoading"
            @keyup.enter="runRewrite"
          />
          <el-button size="small" :loading="rewriteLoading" @click="runRewrite">重新改写</el-button>
        </div>

        <div class="rewrite-panes" v-loading="rewriteLoading">
          <section class="rewrite-pane">
            <header class="rewrite-pane__head">
              原文
              <span class="rewrite-pane__count">{{ rewriteAnchor?.text.length ?? 0 }} 字</span>
            </header>
            <pre class="rewrite-pane__body">{{ rewriteAnchor?.text }}</pre>
          </section>

          <section class="rewrite-pane rewrite-pane--out">
            <header class="rewrite-pane__head">
              改写结果
              <span class="rewrite-pane__count" v-if="rewriteResult">
                {{ rewriteResult.rewritten.length }} 字
                <em
                  v-if="rewriteAnchor"
                  :class="describeDelta(rewriteAnchor.text.length, rewriteResult.rewritten.length).direction"
                >
                  {{ describeDelta(rewriteAnchor.text.length, rewriteResult.rewritten.length).text }}
                </em>
              </span>
            </header>
            <pre v-if="rewriteResult" class="rewrite-pane__body">{{ rewriteResult.rewritten }}</pre>
            <div v-else class="rewrite-pane__empty">还没有结果</div>
          </section>
        </div>

        <!-- 如实说明：字数变化 / 模型自称加料。改写最容易被当成「安全操作」，
             实际上它同样可能悄悄改动结论的确定性程度。 -->
        <div v-if="rewriteResult?.notice" class="rewrite-notice" :class="{ 'is-warn': rewriteResult.added_content }">
          {{ rewriteResult.notice }}
        </div>
      </div>

      <template #footer>
        <span class="rewrite-footer">
          <span class="rewrite-footer__tip">
            采纳只改编辑框，不会自动保存 —— 还可以接着改、或点「保存」才写入
          </span>
          <el-button size="small" @click="closeRewrite">放弃</el-button>
          <el-button
            size="small"
            type="primary"
            :disabled="!rewriteResult"
            @click="adoptRewrite"
          >
            采纳替换
          </el-button>
        </span>
      </template>
    </el-dialog>

    <!-- 整篇预览：复用已加载的 sections，零请求 -->
    <PaperPreview v-model="previewVisible" :draft="current" :sections="sections" />
  </div>
</template>

<style scoped>

/* ---- 章节来源标记（线 B P1）----
   四种色调对应素材等级：ok=作者提供、warn=摘要级、danger=无素材推演、own=自己写。
   颜色不做唯一信息载体 —— 文字本身就说清了（「素材：无（模型推演）」）。
   色盲用户读字即可，颜色只是加速识别。 */
.section-origin {
  margin-left: 8px;
  padding: 1px 6px;
  font-size: 11px;
  font-weight: 500;
  border-radius: 4px;
  cursor: help;
  white-space: nowrap;
}

.section-origin--ok {
  color: #15803d;
  background: rgba(22, 163, 74, 0.1);
}

.section-origin--warn {
  color: #b45309;
  background: rgba(217, 119, 6, 0.12);
}

.section-origin--danger {
  color: #b91c1c;
  background: rgba(220, 38, 38, 0.1);
}

.section-origin--own {
  color: var(--scia-text-muted);
  background: var(--scia-hover-fill);
}

.paper-page {
  display: flex;
  flex-direction: column;
  /* P1-4 收尾：gap 用 16（--scia-space-4），不是 32。
     这页页头是 .page-head--compact，而紧凑档自身的定义就是「与下一区块 16px」；
     归零它、改用容器 gap 32，等于只紧凑了字号行高、间距又回到标准档，名不副实。
     规则 2 补充：标准档 32 / 紧凑档 16。 */
  gap: var(--scia-space-4);
  height: 100%;
  min-height: 0;
  /* P1-4：原来这里是无来源的 880px（全站其它页 1440、Page Shell 1480），
     1280 下主区可用 1016，这页只占 880 → 右侧空 136px，编辑器只剩 390px。
     放开到 --scia-content-max（1480）后 1280 下直接用满 1016。
     仍保留居中：宽屏（>1480）时内容需要居中而不是贴左。 */
  max-width: var(--scia-content-max);
  margin-inline: auto;
}

.paper-page > .page-head {
  margin-bottom: 0;
}

/* 论文标题常 20–40 字；20px 在窄一点的宽度下会折两行，把编辑区再往下推 25px。
   单行省略，完整标题走 h1 的 title 属性（悬停可见）。
   **只在本地加**：等第三个文档型页面也需要时再上提到全局 .page-head--compact。 */
.paper-page > .page-head h1 {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 双栏区：占满剩余高度，自己内部滚动 */
.paper-cols {
  display: flex;
  gap: 16px;
  flex: 1 1 auto;
  min-height: 0;
}

/* ---- 左侧草稿列表 ---- */
.paper-side {
  width: 264px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: var(--scia-surface, #ffffff);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 10px;
  overflow: hidden;
}

.paper-side__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border-bottom: 1px solid var(--scia-border, var(--scia-border));
}

/* P1-4：左栏标题与页面 H1 竞争层级。提到区块标题档（16/600，与 .card-title 同档），
   **不跟 h1 的 20px** —— 它下面还有六个 13–14px 的章节标题，20 会把层级压扁。 */
.paper-side__head h2 {
  margin: 0;
  font-size: var(--scia-fs-lg);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.paper-side__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px;
}

.paper-side__foot {
  padding: 8px 14px;
  border-top: 1px solid var(--scia-border, var(--scia-border));
  font-size: 12px;
  color: var(--scia-text-disabled, var(--scia-text-muted));
}

/* 密度：纵向接 --scia-list-pad-card（10/7/4），横向 12px 固定。
   压缩比 13.0%（89.7 → 78px）：左栏 7 张草稿卡切到管理端能多放一张。
   靠 padding + 内容撑高，**勿写死 height** —— 写死的话接 token 时要重排一次。
   fallback 写 10px（= guide 档 = 现值），任何一处漏定义都退化成"和现在一样"，
   而不是整条 padding 声明失效、取初始值 0。 */
.draft-card {
  display: block;
  width: 100%;
  text-align: left;
  padding: var(--scia-list-pad-card, 10px) 12px;
  margin-bottom: 6px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  cursor: pointer;
  transition: background-color 160ms ease, border-color 160ms ease;
  font-family: inherit;
}

.draft-card:hover {
  background: var(--scia-surface-sunken);
}

.draft-card--active {
  background: var(--scia-selected-bg);
  border-color: var(--scia-primary, var(--scia-primary));
}

.draft-card__title {
  font-size: 13px;
  font-weight: 500;
  color: var(--scia-text-title, var(--scia-text-title));
  line-height: 1.45;
  margin-bottom: 6px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.draft-card__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  /* §13.7：小字行高 1.6 → 1.45（8.8 行距差不会让卡片变矮，
     但状态与期刊两行贴得更紧，不再像两段独立文字）。 */
  line-height: 1.45;
  color: var(--scia-text-secondary, var(--scia-text-body));
  margin-bottom: 6px;
}

.draft-card__status {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--scia-hover-fill);
  flex-shrink: 0;
}

.draft-card__venue {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.draft-card__foot {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--scia-text-disabled, var(--scia-text-muted));
}

.draft-card__foot :deep(.el-button) {
  margin-left: auto;
}

/* ---- 右侧主体 ---- */
.paper-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: var(--scia-surface, #ffffff);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 10px;
  overflow: hidden;
}

.paper-body {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.paper-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--scia-border, var(--scia-border));
}

.paper-head__meta {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: var(--scia-text-secondary, var(--scia-text-body));
  flex-wrap: wrap;
}

.paper-columns {
  flex: 1;
  min-height: 0;
  display: flex;
}

/* 宽度 168px，是三栏宽度链的一环（实测两端都对上）：
     编辑器 = 页宽 − 264(.paper-side) − 16(gap) − 2(边框) − 168(本章节树)
              − 32(编辑器内边距) − 8(滚动条)
     1016 − …= 526、880 − …= 390，与实测一致。
   改这里任意一项都要按同一条链重算，别凭感觉。 */
.section-tree {
  width: 168px;
  flex-shrink: 0;
  border-right: 1px solid var(--scia-border, var(--scia-border));
  overflow-y: auto;
  padding: 8px;
}

/* 密度：纵向接 --scia-list-pad-row（8/5/2），横向 10px 固定。
   压缩比 21.3%，是密度那批里的高收益项之一。
   仍靠内容撑高，**不要写死 height** —— 写死的话接 token 时要重排一次。 */
.section-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  text-align: left;
  padding: var(--scia-list-pad-row, 8px) 10px;
  margin-bottom: 4px;
  border: none;
  border-radius: 6px;
  background: transparent;
  cursor: pointer;
  font-family: inherit;
  transition: background-color 160ms ease;
}

.section-item:hover {
  background: var(--scia-surface-sunken);
}

.section-item--active {
  background: var(--scia-selected-bg);
}

.section-item__title {
  font-size: 13px;
  color: var(--scia-text-title, var(--scia-text-title));
  font-weight: 500;
}

.section-item--empty .section-item__title {
  color: var(--scia-text-secondary, var(--scia-text-body));
  font-weight: 400;
}

.section-item__count {
  font-size: 11px;
  color: var(--scia-text-disabled, var(--scia-text-muted));
}

/* 短章节不滚动时编辑器 534px、长章节滚动时 526px —— 切换章节正文宽度会跳 8px、
   文字重排一次。scrollbar-gutter 预留槽位后恒定（Chrome 94+ / Safari 18+）。 */
.section-editor {
  scrollbar-gutter: stable;
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 12px 16px 16px;
  overflow-y: auto;
}

.section-editor__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.section-editor__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.section-editor__rev {
  margin-left: 8px;
  font-size: 11px;
  font-weight: 400;
  color: var(--scia-text-disabled, var(--scia-text-muted));
}

.section-editor__actions {
  display: flex;
  gap: 8px;
}

/* ---- 生成提示 ---- */
.gen-notice {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 12px;
  margin-bottom: 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
}

.gen-notice--warn {
  background: #fff7e8;
  border: 1px solid #ffd591;
  color: #ad6800;
}

.gen-notice--danger {
  background: #fff1f0;
  border: 1px solid #ffccc7;
  color: #a8071a;
}

.gen-notice--ok {
  background: #f6ffed;
  border: 1px solid #b7eb8f;
  color: #237804;
}

.gen-notice__badge {
  flex-shrink: 0;
  font-weight: 600;
}

.gen-notice__text {
  flex: 1;
}

.section-editor__input :deep(textarea) {
  font-family: "Songti SC", "SimSun", serif;
  font-size: 14px;
  line-height: 1.9;
}

/* ---------------- 顶部操作区与导出警告（C05） ---------------- */
.paper-head__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.warn-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 14px;
  margin: 0 18px 10px;
  border-radius: 6px;
  background: #fff7e8;
  border: 1px solid #ffd591;
  font-size: 12px;
  line-height: 1.6;
  color: #ad6800;
}

.warn-banner__icon {
  flex-shrink: 0;
  width: 16px;
  height: 16px;
  margin-top: 1px;
  border-radius: 50%;
  background: #fa8c16;
  color: #fff;
  font-weight: 700;
  font-size: 11px;
  line-height: 16px;
  text-align: center;
}

.warn-banner__text strong {
  font-weight: 600;
}

.warn-banner__text p {
  margin: 2px 0 0;
}

/* ---------------- 引用池（C04） ---------------- */
.citation-panel {
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 6px;
  padding: 8px 12px;
  margin-bottom: 10px;
  background: #fafbfc;
}

.citation-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.citation-panel__title {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.citation-panel__ops {
  display: flex;
  align-items: center;
  gap: 4px;
}

.citation-panel__empty {
  margin: 6px 0 2px;
  font-size: 12px;
  color: var(--scia-text-secondary, var(--scia-text-body));
  line-height: 1.6;
}

.citation-list {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  /* 原先 168px 只够 2 条半，3 条就出内滚动条，视觉上像被截断。
     放宽到 260px：常见 3-5 条文献可完整显示，再多才滚动。 */
  max-height: 260px;
  overflow-y: auto;
}

.citation-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 5px 0;
  font-size: 12px;
  line-height: 1.6;
  border-top: 1px solid #eef0f3;
}

.citation-item:first-child {
  border-top: none;
}

.citation-item__index {
  flex-shrink: 0;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
  font-variant-numeric: tabular-nums;
}

.citation-item__text {
  flex: 1;
  min-width: 0;
  color: var(--scia-text-secondary, var(--scia-text-body));
  word-break: break-word;
}

.citation-item__ops {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 2px;
}

.section-editor__readonly {
  padding: 8px 12px;
  margin-bottom: 10px;
  border-radius: 6px;
  background: var(--scia-hover-fill);
  border: 1px dashed var(--scia-text-disabled);
  font-size: 12px;
  line-height: 1.6;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.references-body {
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 6px;
  background: #fafbfc;
  padding: 12px 14px;
  min-height: 160px;
  overflow-y: auto;
}

.references-body__empty {
  margin: 0;
  font-size: 13px;
  color: var(--scia-text-secondary, var(--scia-text-body));
  line-height: 1.8;
}

.references-body__text {
  margin: 0;
  font-family: "Songti SC", "SimSun", serif;
  font-size: 13px;
  line-height: 1.9;
  color: var(--scia-text-title, var(--scia-text-title));
  white-space: pre-wrap;
  word-break: break-word;
}

/* ---------------- 添加引用对话框 ---------------- */
.pick-bar {
  display: flex;
  gap: 8px;
}

.pick-hint {
  margin: 8px 0;
  font-size: 12px;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.pick-list {
  max-height: 360px;
  overflow-y: auto;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 6px;
  min-height: 120px;
}

.pick-empty {
  margin: 0;
  padding: 24px 16px;
  text-align: center;
  font-size: 12px;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

/* 密度：纵向接 --scia-list-pad-card（10/7/4），横向 12px 固定。
   ⚠️ 它渲染在「从文献库添加引用」弹窗里，而 el-dialog 会 teleport 到 body、
   落在 .layout 之外继承不到 [data-density] —— 所以 fallback 不是可选项：
   `var(--scia-list-pad-card, 10px)` 里的 10px 是弹层场景的唯一兜底
   （:root 那份同值，两道保险）。缺了它整条 padding 声明失效、取初始值 0，
   20 条引用会挤在一起，而且**只在点开弹窗时复现**。 */
.pick-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: var(--scia-list-pad-card, 10px) 12px;
  border-bottom: 1px solid #eef0f3;
}

.pick-item:last-child {
  border-bottom: none;
}

.pick-item__main {
  flex: 1;
  min-width: 0;
}

.pick-item__title {
  font-size: 13px;
  color: var(--scia-text-title, var(--scia-text-title));
  line-height: 1.5;
  word-break: break-word;
}

.pick-item__meta {
  display: flex;
  gap: 10px;
  margin-top: 3px;
  font-size: 12px;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

@media (max-width: 900px) {
  .paper-page {
    flex-direction: column;
  }

  /* 补漏：这个断点原来改了 .paper-page 和 .paper-columns，却漏了中间这层
     .paper-cols —— 它仍是横排 flex，左栏 264px 定宽不收缩，390 宽下把
     中栏压成 2px（实测），空态内容溢出 33px 被切在屏幕外。 */
  .paper-cols {
    flex-direction: column;
    overflow-y: auto;
  }

  .paper-side {
    width: 100%;
    max-height: 220px;
  }

  .paper-columns {
    flex-direction: column;
  }

  .section-tree {
    width: 100%;
    max-height: 140px;
    border-right: none;
    border-bottom: 1px solid var(--scia-border, var(--scia-border));
    display: flex;
    gap: 4px;
    overflow-x: auto;
    overflow-y: hidden;
  }

  .section-item {
    width: auto;
    min-width: 110px;
    margin-bottom: 0;
  }
}

/* ---------------- C03 改写面板 ---------------- */
.rewrite-modal {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.rewrite-modes {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.rewrite-modes__hint {
  font-size: 12px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.rewrite-extra {
  display: flex;
  gap: 8px;
  align-items: center;
}

.rewrite-panes {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  min-height: 220px;
}

@media (max-width: 720px) {
  .rewrite-panes {
    grid-template-columns: 1fr;
  }
}

.rewrite-pane {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 6px;
  overflow: hidden;
  background: var(--scia-surface-sunken, #fff);
}

.rewrite-pane--out {
  border-color: var(--scia-brand, #2f6fed);
}

.rewrite-pane__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 7px 10px;
  background: var(--scia-bg-subtle, #f7f9fc);
  border-bottom: 1px solid var(--scia-border, var(--scia-border));
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.rewrite-pane__count {
  font-weight: 400;
  font-size: 11.5px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

.rewrite-pane__count em {
  font-style: normal;
  margin-left: 4px;
}
.rewrite-pane__count em.up {
  color: #2f6fed;
}
.rewrite-pane__count em.down {
  color: #d4493d;
}
.rewrite-pane__count em.same {
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.rewrite-pane__body {
  flex: 1;
  margin: 0;
  padding: 10px;
  max-height: 340px;
  overflow: auto;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.75;
  color: var(--scia-text-primary, var(--scia-text-title));
  white-space: pre-wrap;
  word-break: break-word;
}

.rewrite-pane__empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 160px;
  font-size: 12.5px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.rewrite-notice {
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--scia-bg-subtle, #f7f9fc);
  border-left: 3px solid var(--scia-brand, #2f6fed);
  font-size: 12px;
  line-height: 1.65;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.rewrite-notice.is-warn {
  border-left-color: #e6a23c;
  background: #fdf6ec;
  color: #8a5a00;
}

.rewrite-footer {
  display: flex;
  align-items: center;
  gap: 8px;
}

.rewrite-footer__tip {
  margin-right: auto;
  font-size: 11.5px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

/* ---- 段级快照 ----
 * 880px 里左侧 200px 放版本列表、右侧并排两栏。不用表格：
 * 版本只有 3 条，表格线反而显得像"管理后台"。
 */
.snap-hint {
  margin: 0 0 12px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.snap-body {
  display: flex;
  gap: 14px;
  align-items: stretch;
}

.snap-list {
  flex: 0 0 200px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.snap-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  margin-bottom: 6px;
  padding: 8px 10px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius, 6px);
  background: #fafbfc;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.snap-item:hover {
  border-color: #bfd4f7;
}

.snap-item--on {
  border-color: var(--scia-primary, var(--scia-primary));
  background: #f4f8ff;
}

.snap-item__time {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.snap-item__meta {
  font-size: 11px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.snap-compare {
  flex: 1;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  min-width: 0;
}

.snap-pane {
  display: flex;
  flex-direction: column;
  min-width: 0;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius, 6px);
  overflow: hidden;
}

.snap-pane__head {
  padding: 5px 9px;
  border-bottom: 1px solid var(--scia-border, var(--scia-border));
  background: var(--scia-surface-sunken);
  font-size: 11.5px;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.snap-pane__body {
  flex: 1;
  height: 300px;
  margin: 0;
  padding: 9px 10px;
  overflow: auto;
  font-family: inherit;
  font-size: 12.5px;
  line-height: 1.8;
  color: var(--scia-text-body, var(--scia-text-title));
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--scia-surface);
}

.snap-delta {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--scia-text-secondary, var(--scia-text-body));
}
</style>
