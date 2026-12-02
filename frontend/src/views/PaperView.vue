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
  apiGeneratePaperAll,
  apiGeneratePaperSection,
  apiGetPaper,
  apiGetSectionKinds,
  apiGetPaperExportAvailability,
  apiListPapers,
  apiListPaperSections,
  apiRemoveCitation,
  apiRenumberCitations,
  apiSavePaperSection,
  apiUpdatePaper,
} from "@/api/papers";
import { apiListDocuments } from "@/api/library";
import EmptyState from "@/components/EmptyState.vue";
import FlowNext from "@/components/FlowNext.vue";
import PaperDraftList from "@/components/PaperDraftList.vue";
import PaperPreview from "@/components/PaperPreview.vue";
import { useRewrite } from "@/composables/useRewrite";
import { useSnapshot } from "@/composables/useSnapshot";
import { useUndoable } from "@/composables/useUndoable";
import WorkTrace from "@/components/WorkTrace.vue";
import type { DocumentItem } from "@/types/api";
import type {
  CitationPoolItem,
  MaterialLevel,
  PaperDraft,
  PaperExportAvailability,
  PaperSection,
  SectionKind,
  SectionKindMeta,
} from "@/types/research";
import { reasonLabel } from "@/utils/paperSnapshot";
import { insertAtSelection, summarizeRenumber } from "@/utils/citation";
import { messageOf } from "@/utils/paperError";
import { describeDelta } from "@/utils/rewrite";

/** P3-⑱：删草稿是不可逆操作（硬删正文分块），撤销靠「延后 5 秒才发请求」实现 */
const undoable = useUndoable();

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

/* ---------------- 一键生成多章（2026-11-27 补的前端入口） ----------------
 *
 * 后端 `/papers/{id}/generate-all` 早就有了（含"单章失败不中断其余"的语义），
 * 前端封装 `apiGeneratePaperAll` 也一直存在 —— 只是**没有 UI**，
 * 相当于这个能力对用户不存在。这次补上。
 *
 * ## 为什么默认不选「全部」，而是让用户勾
 *
 * 生成是覆盖动作。一篇已经写了 4 章的论文，点一下"生成 6 章"
 * 会把手写的 4 章一起冲掉（快照能救，但那是恢复不是不丢）。
 * 所以默认只勾**还没内容的章**，有内容的让用户自己决定要不要覆盖。
 *
 * ## 为什么必须先查 section-kinds，不在前端写死 6 章
 *
 * 章节顺序由后端 `GENERATABLE_ORDER` 决定。前端再抄一份，
 * 后端调整顺序或增删章节时，这个按钮就会静默少生成一章 —— 而且不报错。
 */
const generatableKinds = ref<SectionKindMeta[]>([]);

/**
 * 可生成的章是否都已有内容。
 *
 * 这个 computed 只为一句话服务：全部都满的时候，默认勾选列表是空的，
 * footer 会显示「生成 0 章」—— 用户点进来看到这个会以为功能坏了。
 * 所以要说清"都已有内容，请勾选要覆盖的章"，而不是让他自己猜。
 */
const allGeneratableFilled = computed<boolean>(() => {
  const kinds = generatableKinds.value.map((item) => item.value);
  if (kinds.length === 0) return false;
  return kinds.every((kind) => {
    const section = sections.value.find((item) => item.section_kind === kind);
    return section !== undefined && section.content.trim() !== "";
  });
});
const batchDialog = reactive({
  visible: false,
  selected: [] as SectionKind[],
  instruction: "",
  running: false,
});

async function ensureKindMeta(): Promise<void> {
  if (generatableKinds.value.length > 0) return;
  try {
    const meta = await apiGetSectionKinds();
    generatableKinds.value = meta.generatable;
  } catch {
    // 拿不到就退回"当前草稿里除参考文献外的章" —— 至少能工作，不会静默空列表
    generatableKinds.value = sections.value
      .filter((item) => item.section_kind !== "references")
      .map((item) => ({ value: item.section_kind as SectionKind, label: item.title }));
  }
}

/** 打开批量生成对话框，默认只勾还没内容的章 */
async function openBatchGenerate(): Promise<void> {
  if (!current.value) return;
  if (editorDirty.value) {
    ElMessage.warning("当前章节有未保存的修改，请先保存或撤销，再批量生成");
    return;
  }
  await ensureKindMeta();
  const emptyKinds = sections.value
    .filter((item) => item.content.trim() === "" && item.section_kind !== "references")
    .map((item) => item.section_kind as SectionKind);
  batchDialog.selected = emptyKinds;
  batchDialog.instruction = "";
  batchDialog.visible = true;
}

async function runBatchGenerate(): Promise<void> {
  const draft = current.value;
  if (!draft) return;
  if (batchDialog.selected.length === 0) {
    ElMessage.warning("至少勾选一章");
    return;
  }
  const names = batchDialog.selected
    .map((kind) => generatableKinds.value.find((m) => m.value === kind)?.label ?? kind)
    .join("、");
  try {
    await ElMessageBox.confirm(
      `将依次生成 ${batchDialog.selected.length} 章：${names}。` +
        "已有内容的章会被覆盖（生成前会自动存一版快照，可回滚）。",
      "批量生成",
      { type: "warning", confirmButtonText: "开始生成", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }

  // 每章都拍快照：批量覆盖是"一次丢 6 版"的场景，只拍一张不够回滚
  takeSnapshot("generate");
  batchDialog.running = true;
  try {
    const result = await apiGeneratePaperAll(draft.id, {
      include_sections: batchDialog.selected,
      instruction: batchDialog.instruction.trim() || null,
    });
    // 成功后重新拉全文：批量生成会改动多章，逐个拼返回值容易漏字段
    const fresh = await apiGetPaper(draft.id);
    current.value = fresh;
    // 注意 `apiListPaperSections` 返回的是**裸数组**，不是 {items: []}
    sections.value = await apiListPaperSections(draft.id);
    // `activeSection` 是 computed（由 activeSectionId 派生），不能赋值；
    // 章节 id 不变，只需把编辑框内容同步成新正文，并清掉脏标记。
    const stillThere = sections.value.find((item) => item.id === activeSectionId.value);
    if (stillThere) {
      editorContent.value = stillThere.content;
      editorDirty.value = false;
    }
    batchDialog.visible = false;

    if (result.failed.length > 0) {
      const failNames = result.failed
        .map((f) => generatableKinds.value.find((m) => m.value === f.section_kind)?.label ?? f.section_kind)
        .join("、");
      ElMessage.warning(
        `已生成 ${result.generated.length} 章；${result.failed.length} 章失败（${failNames}），` +
          "失败章节的内容未被改动",
      );
    } else {
      ElMessage.success(`已生成 ${result.generated.length} 章，请逐章核对素材提示`);
    }
  } catch (error) {
    ElMessage.error(messageOf(error, "批量生成失败"));
  } finally {
    batchDialog.running = false;
  }
}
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
/* 段级快照（2026-11-22 抽到 `composables/useSnapshot.ts`）。
   载入只改编辑器不写服务端，载入前先拍一张 —— 与「改写」同一套约定。 */
const {
  snapshots,
  historyOpen,
  snapshotPick,
  refreshSnapshots,
  takeSnapshot,
  openHistory,
  restoreSnapshot,
  dropSnapshot,
  historyDelta,
  snapshotTime,
} = useSnapshot({
  activeSection,
  editorContent,
  editorDirty,
});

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

/** 引用池默认收起（2026-12-02）。
 *  它恒占 300px，而正文才是这一页的主体；30 条逐行摊开等于把编辑区赶到下半屏。
 *  打开过的用户下次切章仍保持展开 —— 这是「一次选择，全局生效」的习惯，
 *  不是每章各记一份。 */
const citationOpen = ref(false);

/* ---------------- 选中段落改写（C03） ---------------- */

/**
 * 四种改写模式。与后端 `RewriteMode` 一一对应，顺序即按钮顺序。
 *
 * 为什么四个都要：验收标准明写「四种模式都能用」。它们的提示词在后端
 * 各不相同（`services/paper.py` 的 `_REWRITE_MODES`），不是同一个功能换标签。
 */
/* 改写选中段落（2026-11-22 抽到 `composables/useRewrite.ts`）。
   采纳时只用 rewriteAnchor 校验锚点、绝不按当前选区写入 —— 详见该模块注释。 */
const {
  REWRITE_MODES,
  rewriteVisible,
  rewriteLoading,
  rewriteMode,
  rewriteInstruction,
  rewriteAnchor,
  rewriteResult,
  hasSelection,
  selectedCharCount,
  openRewrite,
  runRewrite,
  adoptRewrite,
  closeRewrite,
} = useRewrite({
  editorContent,
  savedSelection,
  activeSection,
  isReferencesSection,
  draftId: computed(() => current.value?.id ?? null),
  onApplied: onRewriteApplied,
});

/** 改写采纳后：标脏（内容与已存版本不同）+ 聚焦回编辑框并定位光标。
    放在父组件是因为它依赖 ElInput 实例（见 useRewrite 注释）。 */
function onRewriteApplied(caret: number): void {
  onEditorInput();
  void nextTick().then(() => {
    const el = getTextarea();
    if (el !== null) {
      el.focus();
      el.setSelectionRange(caret, caret);
      savedSelection.value = { start: caret, end: caret, valid: true };
    }
  });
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


/**
 * 拉取草稿列表。
 *
 * `autoSelect`：列表回来时若还没有选中任何一篇，自动打开第一篇。
 * 用在这个场景：首次进入页面（否则右栏一片空白，用户以为没内容）、
 * 删掉当前打开的那篇之后（否则右栏也空，但列表里还有别的）。
 *
 * **不用在「新建之后」**——那里紧接着会 `openDraft(新 id)`，
 * 自动选中只会多打一次详情请求并闪一下旧稿。
 *
 * 自动选中放在 `finally` 之后：列表 loading 先结束、骨架屏先退场，
 * 再串行加载详情。否则 `listLoading` 会被详情请求一起拖住。
 */
async function loadDrafts(options: { autoSelect?: boolean } = {}): Promise<void> {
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

  if (options.autoSelect && current.value === null && drafts.value.length > 0) {
    await openDraft(drafts.value[0].id);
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

/**
 * 删除论文草稿。
 *
 * P3-⑱：原来的确认框换成「5 秒撤销 toast」。
 *
 * 为什么必须延后提交而不是先删再恢复：`apiDeletePaper` 是**硬删除**，
 * 正文分块一并消失，后端没有恢复接口。所以撤销的唯一实现方式是
 * **还没发请求**，撤销 = 取消定时器。
 *
 * 为什么可以去掉确认框：确认框拦的是"手滑"，撤销 toast 拦的是同一个东西，
 * 而且少一次点击。代价是 5 秒内关掉浏览器会丢这次删除 ——
 * `useUndoable` 在 `pagehide` 时会补发，属 best-effort。
 */
function removeDraft(draft: PaperDraft): void {
  const isCurrent = current.value?.id === draft.id;
  undoable.hold({
    key: `draft:${draft.id}`,
    message: `已删除《${draft.title}》`,
    undoneMessage: "已撤销，草稿还在",
    commit: async () => {
      await apiDeletePaper(draft.id);
      // 删的是当前打开的那篇：把编辑器一起清掉，避免继续显示已删内容
      if (isCurrent) {
        current.value = null;
        sections.value = [];
        activeSectionId.value = "";
        editorContent.value = "";
      }
      await loadDrafts({ autoSelect: true });
    },
    onCommitError: (error) => ElMessage.error(messageOf(error, "删除失败")),
  });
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

onMounted(() => loadDrafts({ autoSelect: true }));
</script>

<template>
  <div class="paper-page axis-host">
    <div class="axis-page">

    <!-- 轴—面（2026-12-02）。
         原来是「页头 + 左草稿卡 + 章节树 + 编辑区 + 引用池」，四条竖线并存：
         草稿卡有边框、章节树有右边线、编辑区有外框、引用池又是一个框。
         现在轴承担「在哪一篇 / 在哪一章」，面只承担「写」。
         章节树从编辑区左侧搬进轴里 —— 它本质是目录，不是内容。 -->
    <aside class="axis-rail">
      <div class="axis-rail__inner">
        <header class="axis-head">
          <h1 class="axis-title">论文撰写</h1>
          <p class="axis-sub">逐章生成、逐段修改，引用可回溯</p>
        </header>

        <!-- 我的痕迹：轴里页头下方（2026-12-02）。
             原先整条在页头**上方**，第一眼是「0 条摘录」而不是「论文撰写」。
             它带 sections，导师意见能锚定到具体章节。 -->
        <div class="axis-trace">
          <WorkTrace :sections="sectionOptions" />
        </div>

        <div class="axis-group paper-axis-group">
          <PaperDraftList
            :drafts="drafts"
            :loading="listLoading"
            :list-total="listTotal"
            :current-id="current?.id ?? null"
            :status-labels="STATUS_LABELS"
            @create="createVisible = true"
            @open="openDraft"
            @remove="removeDraft"
          />
        </div>
        <!-- 章节目录：原来在编辑区左侧占 168px，把正文压到 526px。
             搬进轴之后正文多出 168px，且「第几章」和「哪一篇」在同一列，
             不用在屏幕上横着找两次。 -->
        <div v-if="sections.length > 0" class="axis-group axis-group--outline">
          <p class="axis-label">章节</p>
          <nav class="section-outline" aria-label="章节列表">
            <button
              v-for="section in sections"
              :key="section.id"
              type="button"
              class="section-outline__item"
              :class="{
                'is-active': section.id === activeSectionId,
                'is-empty': sectionCharCount(section) === 0,
              }"
              @click="selectSection(section.id)"
            >
              <span class="section-outline__title">{{ section.title }}</span>
              <span class="section-outline__count">
                {{ sectionCharCount(section) > 0 ? sectionCharCount(section) : "—" }}
              </span>
            </button>
          </nav>
        </div>
      </div>
    </aside>

    <div class="axis-face">
    <!-- 右：编辑区 -->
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
             论文标题已在轴的 h1 里，这里不再重复渲染 ——
             一页两个 h1 既违反「全页唯一 H1」，也是同一句话出现两遍。 -->
        <header class="paper-head face-bar">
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
          <!-- 章节树已搬到轴上（.section-outline）。这里只留编辑区。
               搬走的理由：它是目录，不是内容；留在正文左边会把 526px 的编辑区
               再压掉 168px，而它自己 90% 的时间只是被看一眼。 -->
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
                  content="一次生成多章；默认只勾还没有内容的章"
                  placement="top"
                >
                  <el-button
                    size="small"
                    :disabled="!current || generating || batchDialog.running"
                    @click="openBatchGenerate"
                  >
                    批量生成
                  </el-button>
                </el-tooltip>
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

            <!-- 引用池：参考文献章的唯一数据来源。
                 2026-12-02：从「30 条逐行摊开」改成「默认收起一行」。
                 原来它恒占 300px 左右，把真正要写的正文挤到屏幕下半部分 ——
                 一屏里最该被看的是正文，引用池只是它的附属数据。
                 需要看/改的时候点开，收起时仍报条数，信息不丢。 -->
            <div
              v-if="citationPool.length > 0 || !isReferencesSection"
              class="citation-panel"
              :class="{ 'is-open': citationOpen }"
            >
              <div class="citation-panel__head">
                <button
                  type="button"
                  class="citation-panel__toggle"
                  :aria-expanded="citationOpen"
                  aria-controls="citation-pool-body"
                  @click="citationOpen = !citationOpen"
                >
                  <span class="citation-panel__caret" aria-hidden="true">
                    {{ citationOpen ? "▾" : "▸" }}
                  </span>
                  引用池
                  <span class="citation-panel__count">{{ citationPool.length }}</span>
                </button>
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

              <div v-show="citationOpen" id="citation-pool-body">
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
              :aria-label="`${activeSection?.title ?? '本章'}正文编辑器`"
              @input="onEditorInput"
              @blur="onEditorBlur"
              @select="onEditorSelect"
            />
          </div>
        </div>
      </div>
    </section>
    </div>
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

    <!-- 批量生成（2026-11-27）：后端 generate-all 一直存在，只是此前没有 UI -->
    <el-dialog v-model="batchDialog.visible" title="批量生成章节" width="min(92%, 480px)">
      <p class="batch-hint">
        按顺序生成选中的章。单章失败不会中断其余章节，失败章的内容保持原样。
      </p>
      <p v-if="allGeneratableFilled" class="batch-hint batch-hint--warn">
        这 {{ generatableKinds.length }} 章都已有内容，默认不勾选。
        请勾选要覆盖的章 —— 生成前会自动存一版快照，可回滚。
      </p>
      <el-checkbox-group v-model="batchDialog.selected" class="batch-kinds">
        <el-checkbox
          v-for="item in generatableKinds"
          :key="item.value"
          :value="item.value"
        >
          {{ item.label }}
        </el-checkbox>
      </el-checkbox-group>
      <el-input
        v-model="batchDialog.instruction"
        type="textarea"
        :rows="2"
        placeholder="可选：给所有章一个统一要求（如「面向本科读者，少用术语」）"
        aria-label="批量生成的统一要求（可选）"
      />
      <template #footer>
        <el-button @click="batchDialog.visible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="batchDialog.running"
          :disabled="batchDialog.selected.length === 0"
          @click="runBatchGenerate"
        >
          {{ batchDialog.running ? "生成中…" : `生成 ${batchDialog.selected.length} 章` }}
        </el-button>
      </template>
    </el-dialog>
</template>

<style scoped src="./paper-view.css"></style>

