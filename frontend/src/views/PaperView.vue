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
import { ref, computed, nextTick, onBeforeUnmount, onMounted, reactive, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import {
  apiAddCitation,
  apiAuditCitations,
  apiCreatePaper,
  apiDeletePaper,
  apiExportPaperWord,
  apiGeneratePaperSection,
  apiGetCitationStyles,
  apiGetPaper,
  apiGetPaperStats,
  apiGetSectionKinds,
  apiGetPaperExportAvailability,
  apiListPaperTemplates,
  apiListPapers,
  apiListPaperSections,
  apiReformatCitations,
  apiRemoveCitation,
  apiReorderPaperSections,
  apiRenumberCitations,
  apiSetPaperSectionComplete,
  apiSavePaperSection,
  apiUpdatePaper,
  findTemplate,
  type PaperStats,
} from "@/api/papers";
import { apiListDocuments } from "@/api/library";
import { projectParams } from "@/api/projectScope";
import { useProjectStore } from "@/stores/project";
import EmptyState from "@/components/EmptyState.vue";
import FlowNext from "@/components/FlowNext.vue";
import PaperDraftList from "@/components/PaperDraftList.vue";
import PaperPreview from "@/components/PaperPreview.vue";
import { useRewrite } from "@/composables/useRewrite";
import { useActions } from "@/composables/useCommandRegistry";
import { useUndoable } from "@/composables/useUndoable";
import { hasActiveJob, useJobCenter } from "@/composables/useJobCenter";
import WorkTrace from "@/components/WorkTrace.vue";
import type { DocumentItem } from "@/types/api";
import type {
  CitationAuditResult,
  CitationPoolItem,
  CitationStyleOption,
  MaterialLevel,
  PaperDraft,
  PaperExportAvailability,
  PaperSection,
  PaperTemplate,
  PaperTemplatePage,
  SectionKind,
  SectionKindMeta,
} from "@/types/research";
import { buildSectionInstruction, pickSectionByKind } from "@/utils/paperQuery";
import { summarizeRenumber } from "@/utils/citation";
import { collectMarkOrder, needsRenumber } from "@/utils/citationNumber";
import { messageOf } from "@/utils/paperError";
import { AUTO_SAVE_DELAY_MS, isStillDirty, saveStateText, type SaveState } from "@/utils/saveState";
import {
  BLOCK_OPTIONS,
  citationOptionLabel,
  EMPTY_FORMAT_STATE,
  isBlockActive,
  type EditorFormatState,
} from "@/utils/editorFormat";
import {
  clampFindCurrent,
  findCountLabel,
  stepFindCurrent,
} from "@/utils/editorFind";
import {
  buildSectionStat,
  EMPTY_SECTION_STAT,
  SECTION_STATUS_LABELS,
  type SectionStat,
} from "@/utils/sectionStats";
import { insertIndexFromPointer, moveSection } from "@/utils/sectionOrder";
import { formatDateTime } from "@/utils/format";
import { targetProgress, withThousands } from "@/utils/paperTarget";
import { useHotkey } from "@/composables/useHotkeys";
import { describeDelta } from "@/utils/rewrite";
import PageShell from "@/components/PageShell.vue";
import PaperSectionHistory from "@/components/PaperSectionHistory.vue";
import MaterialBasis from "@/components/MaterialBasis.vue";
import PaperSplitPreview from "@/components/PaperSplitPreview.vue";
import PaperTemplatePicker from "@/components/PaperTemplatePicker.vue";
import RichTextEditor from "@/components/RichTextEditor.vue";
import FigureLibraryPicker from "@/components/figure/FigureLibraryPicker.vue";
import { apiFetchFigureBlob, type LibraryFigure } from "@/api/figures";
import {
  countSectionCaptions,
  renumberDocumentCaptions,
  renumberSectionCaptions,
} from "@/utils/figureCaption";
import { downscaleForInline } from "@/utils/imageInline";
import {
  applyXrefNumbers,
  buildXrefNumbers,
  listXrefTargets,
  renumberAllXrefs,
  type XrefTarget,
} from "@/utils/xref";
import { XREF_LABELS } from "@/extensions/XrefMark";
import {
  ensureMathReady,
  mathReady,
  normalizeLatexInput,
  previewMathHtml,
} from "@/utils/paperMath";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "paper.create",
    title: "新建论文草稿",
    group: "论文",
    keywords: ["新建", "写作", "create"],
    hint: "预置摘要到结论各章，可逐章生成",
    run: createDraft,
  },
  {
    id: "paper.load",
    title: "刷新论文列表",
    group: "论文",
    keywords: ["刷新"],
    run: loadDrafts,
  },
]);


// 顶栏切换课题（B2-11）：论文列表跟着重拉
const projectStore = useProjectStore();
watch(
  () => [projectStore.mode, projectStore.current?.id],
  () => {
    void loadDrafts();
  },
);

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

/**
 * 草稿列表的加载失败（B2-17）。
 *
 * 原来只在 catch 里 toast —— 左栏会显示成「没有论文草稿」的空态，
 * 用户会以为草稿全丢了，而实际是接口挂了。改成常驻 Alert + 重试。
 */
const listLoadError = ref("");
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

/**
 * 单章生成提示（B4-25）。
 *
 * 从实验页带过来的「取材于实验记录《…》：致密度 99.2%；孔隙率 0.8%」落在
 * 这里，作为 `generateCurrent` 的 `instruction` 传给后端。
 *
 * ## 为什么做成可编辑的输入行而不是只显示一段文字
 *
 * 那段提示是**模型输入**，不是说明文字。用户看着不顺（比如只想让它写其中
 * 一个指标）就得能改 —— 不能改的话他只能生成完再手删，多一轮生成。
 *
 * ## 为什么不用 `batchDialog.instruction`
 *
 * 那个是「批量生成」用的，一次给六章。单章生成混用它会让「批量设置」
 * 在下次打开时莫名其妙带着上一次的单章提示。
 */
const sectionInstruction = ref("");

/** 清掉生成提示（界面上那条提示行的「不用了」按钮）。 */
function clearSectionInstruction(): void {
  sectionInstruction.value = "";
}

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

const jobCenter = useJobCenter();
const route = useRoute();
const router = useRouter();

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
  if (hasActiveJob()) {
    ElMessage.warning("已有任务在进行，等它结束再发起 —— 同时跑两个会让两边都变慢");
    return;
  }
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
        "已有内容的章会被覆盖（生成前会自动存一版快照，可回滚）。" +
        "提交后可以关掉这个页面，进度在右下角。",
      "批量生成",
      { type: "warning", confirmButtonText: "开始生成", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }

  // 每章都拍快照：批量覆盖是"一次丢 6 版"的场景，只拍一张不够回滚
  batchDialog.running = true;
  try {
    // 注册完成回调：任务可能在本页卸载后才跑完，所以回调要能独立工作
    // （只依赖 draft.id 与自己重新拉数据，不读被卸载组件的状态）
    jobCenter.setOnDone(async (job) => {
      void loadDrafts({ autoSelect: false });
      if (job.kind !== "paper_batch") return;
      const draftId = job.result_ref || draft.id;
      // 无论成功 / 取消，正文都可能已经变了（取消也会保留已生成的章），
      // 所以只要还在看这篇，就重新拉一次
      if (current.value?.id === draftId) {
        await reloadSections(draftId);
      }
      if (job.status === "succeeded") {
        const meta = job.result_meta as
          | { generated?: number; failed?: { section_kind: string; reason: string }[] }
          | null;
        const failed = meta?.failed ?? [];
        if (failed.length > 0) {
          const failNames = failed
            .map((f) => generatableKinds.value.find((m) => m.value === f.section_kind)?.label ?? f.section_kind)
            .join("、");
          ElMessage.warning(
            `已生成 ${meta?.generated ?? 0} 章；${failed.length} 章失败（${failNames}），` +
              "失败章节的内容未被改动",
          );
        } else {
          ElMessage.success(`已生成 ${meta?.generated ?? 0} 章，请逐章核对素材提示`);
        }
      } else if (job.status === "cancelled") {
        ElMessage.info("已取消。已生成的那几章已保存，未生成的保持原样");
      }
    });

    await jobCenter.startPaperBatch({
      draftId: draft.id,
      include_sections: batchDialog.selected,
      instruction: batchDialog.instruction.trim() || null,
    });
    batchDialog.visible = false;
    ElMessage.info("已提交，正在后台逐章生成。右下角可看进度");
  } catch (error) {
    ElMessage.error(messageOf(error, "批量生成失败"));
  } finally {
    batchDialog.running = false;
  }
}

/**
 * 重新拉某一篇的章节并同步编辑框。
 *
 * 抽出来是因为有两个调用点（任务完成 / 从浮窗跳回来），而且它们都要处理
 * 同一批细节：`activeSection` 是 computed 不能赋值、章节 id 不变只换正文、
 * 脏标记要清掉。写两遍必然有一处漏 `editorDirty`。
 */
async function reloadSections(draftId: string): Promise<void> {
  try {
    const [fresh, list] = await Promise.all([
      apiGetPaper(draftId),
      apiListPaperSections(draftId),
    ]);
    current.value = fresh;
    sections.value = list;
    const stillThere = list.find((item) => item.id === activeSectionId.value);
    if (stillThere) {
      editorContent.value = stillThere.content;
      editorDirty.value = false;
    } else {
      const first = list.find((s) => s.content.trim().length > 0) ?? list[0];
      activeSectionId.value = first?.id ?? "";
      syncEditor();
    }
  } catch (error) {
    // 拉不到不算致命：浮窗里结果还在，用户可以手动刷新
    ElMessage.error(messageOf(error, "刷新章节失败，请手动刷新页面"));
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
/* 章节版本历史（B4-8，2026-12-06 从「本机 3 条快照」迁到服务端）。
 *
 * ## 为什么换掉原来那套
 *
 * 原来存 localStorage、每章 3 条、只能并排看不能 diff，而且**只在本机** ——
 * 换台电脑、清缓存、换浏览器就全没了。而用户最想要的两个场景
 * （「退回到刚才那版」「导师问我这段改了什么」）都要求它活得比缓存久。
 *
 * 现在：服务端 `paper_section_versions`、每章 20 条、逐字 diff、真回滚。
 * 两套并存会让「历史」按钮上的数字对不上（3 vs 12），所以旧的那套整个退场。
 */
const historyOpen = ref(false);

/** 最近一次生成的提示，显示在编辑区上方 */
const lastNotice = ref("");
const lastMaterialLevel = ref<MaterialLevel | null>(null);

/* ---------------- 新建对话框 ---------------- */
const createVisible = ref(false);
const createForm = reactive({ title: "", target_venue: "" });
const creating = ref(false);

/** 整篇预览。数据直接复用 sections（打开论文时已全量加载），零请求。 */
const previewVisible = ref(false);

/* ---------------- 预览分屏（B4-10） ---------------- */
/**
 * 分屏是否打开。
 *
 * 默认关：论文页的主任务是「写」，不是「看」。常开会让版心从 830px 掉到
 * 一半，每行字数少一半 —— 而多数时候用户不需要边写边看版式。
 */
const splitOpen = ref(false);

/* ---------------- 版式模板（B4-9） ---------------- */
const templateOpen = ref(false);
const templateSaving = ref(false);
/**
 * 当前模板的中文名。
 *
 * ## 为什么按 key 现查而不是存一份 `currentTemplateLabel` 到 state
 *
 * 模板列表是异步来的。存 state 的话，列表还没到时会显示空字符串，
 * 按钮变成「版式：」—— 看起来像坏了。用 computed 的话它自己跟着列表更新。
 *
 * ## 为什么找不到时显示 key 本身
 *
 * 老草稿的 `template_key` 可能是已下线的值（将来删模板时）。显示原始 key
 * 虽然不好看，但比显示「未知」有用 —— 至少能搜到它是哪来的。
 */
const templateList = ref<PaperTemplatePage | null>(null);

/**
 * 分屏预览要用的模板对象。
 *
 * 与按钮上的名字同源（都来自 `templateList` + `current.template_key`），
 * 所以切换模板后预览立刻换版式，不需要重新打开分屏。
 * 列表还没到时给 null —— 组件有兜底样式，能读但不保证与模板一致。
 */
const splitTemplate = computed<PaperTemplate | null>(() =>
  findTemplate(templateList.value, current.value?.template_key ?? ""),
);
const currentTemplateLabel = computed<string>(() => {
  const key = current.value?.template_key ?? "";
  const hit = findTemplate(templateList.value, key);
  if (hit !== null) return hit.label;
  return key === "" ? "默认" : key;
});

/** 拉模板列表（只用于显示当前名字；对话框自己也会拉，api 层有缓存）。 */
async function loadTemplates(): Promise<void> {
  try {
    templateList.value = await apiListPaperTemplates();
  } catch {
    // 拿不到不阻断：按钮上退化成显示 key，导出仍按后端参数走
    templateList.value = null;
  }
}

/**
 * 切换模板。
 *
 * ## 为什么失败也要重新拉列表
 *
 * 不需要 —— 但**成功后必须把服务端返回的草稿写回 `current`**：
 * 模板名在按钮上显示，不回写就会一直显示旧名字，用户以为没切成功。
 */
async function pickTemplate(key: string): Promise<void> {
  const draft = current.value;
  if (!draft || templateSaving.value) return;
  templateSaving.value = true;
  try {
    const updated = await apiUpdatePaper(draft.id, { template_key: key });
    current.value = updated;
    const index = drafts.value.findIndex((item) => item.id === updated.id);
    if (index >= 0) drafts.value[index] = updated;
    templateOpen.value = false;
    ElMessage.success(`已切到「${findTemplate(templateList.value, key)?.label ?? key}」`);
  } catch (error) {
    // 保留对话框打开：用户能看到错误，也能直接换一个再试
    ElMessage.error(messageOf(error, "切换版式失败"));
  } finally {
    templateSaving.value = false;
  }
}

/* ---------------- 引用池（C04） ---------------- */
/**
 * 富文本编辑器句柄（B4-11）。
 *
 * ## 为什么不再有 `savedSelection`
 *
 * textarea 时代要自己记 `{start, end}`：`el-input` 每次 `v-if` 切换都会重建
 * 真实 DOM，focus 一丢选区就没了。ProseMirror 把选区存在自己的 state 里，
 * 失焦不重置 —— 所以「插入到光标处」直接问编辑器要位置即可。
 *
 * 删掉它同时消掉了三类老问题：`valid` 标记（`{0,0}` 与「没选区」分不开）、
 * 越界截断（旧位置比新文本长时被 clamp 到末尾）、focus 与 setSelectionRange
 * 的先后顺序（反了焦点一给光标就跑回开头）。
 */
const editorRef = ref<InstanceType<typeof RichTextEditor> | null>(null);
const citationBusy = ref(false);

/* ---------------- W2-1（2026-12-19）：Word 式格式条状态 ----------------
 * 格式条在顶部（`.paper-formatbar`），按钮高亮靠编辑器每次事务后发来的快照
 * （`format-state` 事件）；动作靠 `editorRef` 上 expose 的方法。
 * 编辑器那边传 `hide-toolbar` —— 不再渲染自带的格式工具条，避免同一排按钮两处。 */
const editorFmt = ref<EditorFormatState>({ ...EMPTY_FORMAT_STATE });
function onEditorFormat(state: EditorFormatState): void {
  editorFmt.value = state;
}

/* ---------------- W2-2（2026-12-20）：查找和替换（Ctrl+F / Ctrl+H） ----------------
 *
 * 查找栏在格式条下面（`.paper-findbar`），两行：查找 / 替换。
 * 高亮是编辑器里的 ProseMirror decoration（用 `findQuery` + `findCurrent` 两个 prop 传进去），
 * 命中总数由编辑器 `find-result` 事件回报；替换调编辑器 expose 的
 * `replaceCurrent` / `replaceAll`（一次文档事务 = 撤销栈里一步）。
 *
 * ## 为什么当前条数存在这里而不是编辑器里
 *
 * 「当前第几条」是 UI 状态（用户按的「下一处」）；编辑器只负责「按给定的
 * query + current 画出来」。两边各持一半，才不会有「编辑器里 3、栏上写 2」。
 *
 * ## 为什么 Ctrl+F/H 要 allowInInput
 *
 * 焦点在正文（contenteditable）里正是要按它们的时候。与 Ctrl+S 同理。
 */
const findOpen = ref(false);
const findQuery = ref("");
const findReplace = ref("");
/** 当前第几条命中（1 起；0 = 没有当前） */
const findCurrent = ref(0);
/** 命中总数（编辑器回报） */
const findTotal = ref(0);
const findInputRef = ref<HTMLInputElement | null>(null);
const replaceInputRef = ref<HTMLInputElement | null>(null);

const findCountText = computed(() =>
  findCountLabel(findQuery.value, findCurrent.value, findTotal.value),
);

/**
 * 打开查找栏。`focusReplace=true`（Ctrl+H）时焦点进替换框。
 * 当前章不可编辑（参考文献章 / 没选章）时给一句说明 —— 静默没反应最让人困惑。
 */
function openFind(focusReplace = false): void {
  if (current.value === null) return;
  if (faceTab.value !== "edit") faceTab.value = "edit";
  if (activeSection.value === null || isReferencesSection.value) {
    ElMessage.info("当前章节不可编辑（参考文献章由引用池生成），换一个正文章节再查找");
    return;
  }
  findOpen.value = true;
  void nextTick(() => {
    const el = focusReplace ? replaceInputRef.value : findInputRef.value;
    el?.focus();
    el?.select();
  });
}

function closeFind(): void {
  findOpen.value = false;
  findQuery.value = "";
  findReplace.value = "";
  findCurrent.value = 0;
  findTotal.value = 0;
}

/** 查询词变了：先清零当前条，等编辑器回报总数后由 onFindResult 摆到第 1 条 */
function onFindInput(): void {
  findCurrent.value = 0;
}

function onFindResult(total: number): void {
  findTotal.value = total;
  findCurrent.value = clampFindCurrent(findCurrent.value, total);
}

function findNext(delta: 1 | -1): void {
  if (findTotal.value === 0) return;
  findCurrent.value = stepFindCurrent(findCurrent.value, findTotal.value, delta);
}

function doReplace(): void {
  const editor = editorRef.value;
  if (editor === null) return;
  if (!editor.replaceCurrent(findReplace.value)) ElMessage.info("没有可替换的命中");
}

function doReplaceAll(): void {
  const editor = editorRef.value;
  if (editor === null) return;
  const replaced = editor.replaceAll(findReplace.value);
  if (replaced === 0) ElMessage.info("没有可替换的命中");
  else ElMessage.success(`已全部替换 ${replaced} 处（Ctrl+Z 可撤销）`);
}

/* Ctrl+F 查找 / Ctrl+H 替换：与 Word 一致。allowInInput —— 焦点在正文里按 */
useHotkey({
  combo: "Ctrl+F",
  owner: "PaperView/查找",
  allowInInput: true,
  handler: () => openFind(false),
});
useHotkey({
  combo: "Ctrl+H",
  owner: "PaperView/替换",
  allowInInput: true,
  handler: () => openFind(true),
});

const isReferencesSection = computed(
  () => activeSection.value?.section_kind === "references",
);
const citationPool = computed<CitationPoolItem[]>(() => current.value?.citation_pool ?? []);

/** 引用池默认收起（2026-12-02）。
 *  它恒占 300px，而正文才是这一页的主体；30 条逐行摊开等于把编辑区赶到下半屏。
 *  打开过的用户下次切章仍保持展开 —— 这是「一次选择，全局生效」的习惯，
 *  不是每章各记一份。 */
const citationOpen = ref(false);

/* ---------------- 引用样式（A2） ---------------- */

/**
 * 当前引用样式与可选清单。
 *
 * ## 清单为什么从后端拉
 *
 * 加一种样式要改两处：`citation_format.py` 的格式化器 + `STYLE_LABELS`。
 * 若前端再写一份数组，第三处漏改的表现是「后端支持但下拉里没有」——
 * 属于本项目反复出现的「做了但接不上」。
 *
 * ## 为什么不记住「上次选的样式」
 *
 * 样式存在**参考文献章的实际内容**里（哪条长什么样），不存偏好。
 * 记住一个 selector 的值反而危险：换稿后它显示 APA，但那份稿的参考文献
 * 其实是 GB/T 7714 —— 界面说的和实际的不一致。所以每次进页面按默认
 * `gbt7714` 显示，用户点了才变。
 */
const citationStyles = ref<CitationStyleOption[]>([]);
const citationStyle = ref("gbt7714");

async function loadCitationStyles(): Promise<void> {
  try {
    citationStyles.value = await apiGetCitationStyles();
  } catch {
    /* 拉不到就用一个最小兜底：至少让用户能点，不至于下拉是空的。
       这不算静默失败 —— 主流程（换样式）会报真错误。 */
    citationStyles.value = [{ value: "gbt7714", label: "GB/T 7714" }];
  }
}

/**
 * 换样式。
 *
 * `legacy > 0` 时必须把「有几条没变」说出来：用户以为全篇都换了，
 * 交上去才发现格式不统一，是最难查的一类问题。
 */
async function changeCitationStyle(style: string): Promise<void> {
  const draft = current.value;
  if (draft === null || citationBusy.value) return;
  const previous = citationStyle.value;
  citationStyle.value = style;
  citationBusy.value = true;
  try {
    const result = await apiReformatCitations(draft.id, style);
    await refreshAfterCitation(result.draft);
    if (result.warnings.length > 0) {
      /* 用较长的 duration：这段话说的是「有几条没换成功」，读一遍需要时间，
         2 秒会还没读完就消失。 */
      ElMessage.warning({ message: result.warnings.join(" "), duration: 8000 });
    } else if (result.updated === 0) {
      ElMessage.info(`参考文献已是 ${result.style_label} 格式`);
    } else {
      ElMessage.success(`参考文献已切换为 ${result.style_label}`);
    }
  } catch (error) {
    citationStyle.value = previous;
    ElMessage.error(messageOf(error, "切换引用样式失败"));
  } finally {
    citationBusy.value = false;
  }
}

/* ---------------- 引用体检（A4） ---------------- */

/**
 * 体检面板。
 *
 * 它把「引用不专业」变成能数出来的数字：演示库实测有 7 处悬空 + 31 条孤儿。
 * 两类都不自动修 —— 悬空该绑哪篇只有作者知道，孤儿可能是正文还没写到。
 */
const auditOpen = ref(false);
const auditLoading = ref(false);
const auditResult = ref<CitationAuditResult | null>(null);

async function openAudit(): Promise<void> {
  const draft = current.value;
  if (draft === null) return;
  auditOpen.value = true;
  auditLoading.value = true;
  auditResult.value = null;
  try {
    auditResult.value = await apiAuditCitations(draft.id);
  } catch (error) {
    ElMessage.error(messageOf(error, "引用体检失败"));
    auditOpen.value = false;
  } finally {
    auditLoading.value = false;
  }
}

/** 从体检面板跳到某处悬空引用所在的章节（用户自己判断该绑哪篇）。 */
function jumpToDangling(sectionId: string): void {
  if (!sections.value.some((s) => s.id === sectionId)) return;
  auditOpen.value = false;
  selectSection(sectionId);
}

/* ---------------- 引用卡片（A1） ---------------- */

/**
 * 点正文里的引用标记后弹出的卡片。
 *
 * ## 为什么要弹卡片，而不是「点了没反应」
 *
 * 写作时核对引用是高频动作：写到「与 Smith 等一致[3]」时想确认 [3] 到底是不是
 * Smith。以前 `[3]` 只是两个字符，点它什么也没有 —— 只能去参考文献章数第 3 条。
 *
 * ## 数据从哪来
 *
 * 只用**引用池里的快照**（`formatted` + `cite_key`），不再查文献库：
 * 引用池的 `formatted` 就是「加入时按 GB/T 7714 格式化的结果」，那正是
 * 最终会出现在参考文献章里的文字。查库反而可能拿到「已被改过的新标题」，
 * 与参考文献章不一致 —— 那种不一致比信息少更让人困惑。
 *
 * 「打开原文」需要 `document_id`，池里有，直接跳 `/reader?document=`。
 */
interface CitationCardState {
  docId: string | null;
  /** 该引用节点在文档里的位置，供「移除」用。为 null 时不提供移除。 */
  pos: number | null;
  /** 浮层锚点（相对视口）。 */
  coords: { left: number; top: number; bottom: number };
}

const citationCard = ref<CitationCardState | null>(null);

/** 卡片位置：锚在引用标记下方，靠右时向左翻转（避免被视口切掉）。 */
const citationCardStyle = computed<Record<string, string>>(() => {
  const state = citationCard.value;
  if (state === null) return { display: "none" };
  const width = 360;
  const margin = 8;
  let left = state.coords.left;
  if (left + width + margin > window.innerWidth) left = window.innerWidth - width - margin;
  if (left < margin) left = margin;
  const style: Record<string, string> = {
    left: `${Math.round(left)}px`,
    top: `${Math.round(state.coords.bottom + 6)}px`,
    width: `${width}px`,
    display: "block",
  };
  return style;
});

/** 卡片要显示的条目：池里按 docId 找。找不到说明未解析。 */
const citationCardItem = computed<CitationPoolItem | null>(() => {
  const docId = citationCard.value?.docId;
  if (!docId) return null;
  return citationPool.value.find((item) => item.document_id === docId) ?? null;
});

function onCitationClick(payload: {
  docId: string | null;
  pos: number | null;
  coords: { left: number; top: number; bottom: number };
}): void {
  citationCard.value = { docId: payload.docId, pos: payload.pos, coords: payload.coords };
}

function closeCitationCard(): void {
  citationCard.value = null;
}

/** 打开该文献的原文阅读器。 */
function openCitationSource(): void {
  const docId = citationCard.value?.docId;
  if (!docId) return;
  closeCitationCard();
  const url = router.resolve({ path: "/reader", query: { document: docId } }).href;
  window.open(url, "_blank", "noopener");
}

/**
 * 从正文里移除这一处引用（A1）。
 *
 * 只删点的那一处（按 pos），不按 docId 全删 —— 同一篇文献在正文里
 * 常被引多次，一次删光不符合直觉。
 *
 * 删完立刻落库并请求重排：否则引用池里还留着这条，编号与参考文献章
 * 会短暂不一致。
 *
 * **与「从引用池移除」不是一回事**（那个见 `removeCitation`）：
 * 池里剔除是「这篇不再作为参考文献」，正文里那几处 `[n]` 会变成
 * 悬空标记并提示用户；这里是「这一句不引了」，池不动。
 */
async function removeCitationMark(): Promise<void> {
  const state = citationCard.value;
  if (state === null || state.pos === null) return;
  const handle = editorRef.value;
  if (handle === null) return;
  const removed = handle.removeCitationAt(state.pos);
  closeCitationCard();
  if (!removed) {
    ElMessage.warning("引用已变化（正文被改动过），请重新点一次");
    return;
  }
  onEditorInput();
  await syncCitationNumbers();
}

/* ---------------- 选中段落改写（C03） ---------------- */

/**
 * 四种改写模式。与后端 `RewriteMode` 一一对应，顺序即按钮顺序。
 *
 * 为什么四个都要：验收标准明写「四种模式都能用」。它们的提示词在后端
 * 各不相同（`services/paper.py` 的 `_REWRITE_MODES`），不是同一个功能换标签。
 */
/* 改写选中段落（2026-11-22 抽到 `composables/useRewrite.ts`，2026-12-06 迁到 Tiptap）。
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
  editor: editorRef,
  activeSection,
  isReferencesSection,
  draftId: computed(() => current.value?.id ?? null),
  onApplied: onRewriteApplied,
});

/** 改写采纳后：标脏 + 把焦点还给编辑器。
    光标位置由编辑器自己维护（`replaceRange` 的 `updateSelection`），
    这里不再算下标 —— ProseMirror 的文档位置跟字符偏移不是一个东西。 */
function onRewriteApplied(): void {
  onEditorInput();
  void nextTick().then(() => {
    editorRef.value?.focusEnd();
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

/**
 * 把引用标记插到光标处（B4-12）。
 *
 * ## 和 textarea 时代的区别
 *
 * 原来是「读下标 → 字符串拼接 → 等 nextTick → setSelectionRange 还原光标」，
 * 三步都有边界坑（`{0,0}` 歧义、越界截断、focus 顺序）。
 * 现在直接把活交给编辑器：`insertText` 走 ProseMirror 的 `insertContent`，
 * 光标自动落在插入内容之后，不需要前端维护任何位置状态。
 *
 * ## 没有焦点时插到哪里
 *
 * ProseMirror 在从未聚焦过时选区在文档开头；用户点了「插入到光标处」却
 * 完全没点过编辑区，标记会跑到第一段最前面。所以先 `focusEnd()` 把光标
 * 送到文末再插 —— 这比「插到开头」符合直觉（用户在章末尾接着写）。
 *
 * ## 为什么不再有「追加到末尾」的兜底
 *
 * 那个兜底是给「没选区」用的。ProseMirror 永远有选区（最差是文档起点），
 * 兜底反而会把「想插在开头」误判成「追加到末尾」。
 */
async function insertCitation(index: number): Promise<void> {
  if (!activeSection.value) {
    ElMessage.warning("请先选择要插入引用的章节");
    return;
  }
  if (isReferencesSection.value) {
    ElMessage.info("参考文献章由引用池自动生成，无需手动插入");
    return;
  }
  const handle = editorRef.value;
  if (handle === null) {
    ElMessage.warning("编辑器还没准备好，请稍后再试");
    return;
  }

  // 用户从没点过编辑区时，ProseMirror 的选区停在文档起点 —— 直接插会把
  // `[1]` 塞到第一段最前面。这种情况先送到文末（用户在章末尾接着写的概率最高）。
  // 已经聚焦过就尊重他的光标，一个字都不动。
  if (!handle.isFocused()) handle.focusEnd();

  /* A1：插带 `data-cite-id` 的节点，不插纯文本。
     `index` 是池里的 1-based 位置 —— 编号体系没变，仍是「池索引」，
     所以后端 `renumber_citations`（扫 `[n]` 文本）一个字都不用改。
     池里取不到该项时传 null + unresolved，视觉上变黄底提示，绝不猜 docId。 */
  const item = citationPool.value[index - 1];
  handle.insertCitationRef(item?.document_id ?? null, index, item === undefined);
  onEditorInput();
  // 插入完安排一次同步（保存 → 判断是否要重排），让编号保持连续（B4-12）。
  // 延迟 600ms 合并连插：立即同步会让第一次的「整篇重载」冲掉第二次的插入
  scheduleCitationSync();
}

/**
 * 插入 / 删除引用标记之后，把编号拉回连续（B4-12）。
 *
 * ## 为什么必须「先保存当前章」再重排
 *
 * 重排是**服务端**按数据库里的正文算的。刚插进编辑器的 `[n]` 还在前端内存里，
 * 不落盘服务端就看不到它 —— 重排会按旧内容算出旧编号，然后回写，
 * 把刚插入的标记冲掉（表现是「插入引用后标记消失」）。
 *
 * ## 为什么要判断「需不需要」而不是无脑重排
 *
 * 重排会给改到的每一章 `revision + 1`，前端手里的 revision 立刻过期，
 * 用户切章再保存就 409。所以只在**真的不连续**时才付这个代价。
 *
 * 判据见 `utils/citationNumber`：首现序列是否等于 `1..N`。
 * 注意它比「集合是否连续」严格 —— `[2][1][3]` 集合没问题但顺序错了。
 *
 * ## dangling 时为什么不动
 *
 * 正文里有超出池大小的标记（手打的 `[99]`、删文献后的残标）时，
 * 重排会把残留标记也编进序列，越修越乱。这种情况下给提示让人先修。
 */
/**
 * 编号同步的串行队列。
 *
 * 场景：用户连着插了两个引用。第一个的「保存 → 重排 → 重载」还没跑完，
 * 第二个就开始了 —— 两个都对同一篇草稿发 `expected_revision` 保存，
 * 第二个必然 409；更糟的是重载会把第二个插入的标记冲掉（重载用服务端内容
 * 覆盖编辑器）。
 *
 * 排成队列后，第二个只会在第一个彻底结束（编辑器已同步）之后才开始。
 * `catch` 吞掉异常：队列不能因为某一环失败就永久卡死，否则之后所有插入都不工作。
 */
let citationSyncQueue: Promise<void> = Promise.resolve();

function queueCitationSync(): void {
  citationSyncQueue = citationSyncQueue
    .then(() => syncCitationNumbers())
    .catch(() => undefined);
}

/**
 * 插入引用后的同步要**等一等再跑**（B4-12 实测抓出来的）。
 *
 * ## 为什么不能插入即同步
 *
 * 同步最后一步是「重排 → 整篇重载」，重载会用服务端内容覆盖编辑器。用户连着
 * 插两条时：
 *
 * 1. 第一条插入 → 同步开始 → 保存 → 重排 → 重载（**覆盖编辑器**）；
 * 2. 第二条在这期间插进编辑器；
 * 3. 重载回来 → 第二条被冲掉。
 *
 * 浏览器实测就是这个结果：插两条只剩一条，且不报错。
 *
 * ## 为什么是「延迟」而不是「排队」
 *
 * 排队只保证两个同步任务不重叠，**不保证插入动作不落在别人的重载窗口里**。
 * 延迟则直接把「连插两条」合并成一次同步：600ms 内没有新的插入，
 * 才认为用户插完了，此时编辑器里两条都在，一次算对。
 *
 * 600ms 是按「点候选 → 眼睛确认 → 再打 @」的节奏定的：正常操作不会低于它，
 * 而连续两次点击的间隔通常在这个量级。
 */
const CITATION_SYNC_DELAY_MS = 600;
let citationSyncTimer: ReturnType<typeof setTimeout> | null = null;

function scheduleCitationSync(): void {
  if (citationSyncTimer !== null) clearTimeout(citationSyncTimer);
  citationSyncTimer = setTimeout(() => {
    citationSyncTimer = null;
    queueCitationSync();
  }, CITATION_SYNC_DELAY_MS);
}

async function syncCitationNumbers(): Promise<void> {
  // 有未保存改动就先落盘（用户刚打了字又插引用，那些字不能丢）
  if (editorDirty.value) {
    const saved = await saveSection({ silent: true });
    if (saved === null) return; // 保存失败，saveSection 已经提示过了
  }
  await renumberIfNeeded();
}

/**
 * 判断并执行重排。**所有自动重排都走这里**，不要在别处再写一遍判断。
 *
 * 两个调用点（插引用之后 / 用户点保存之后）的差异只在「保存前做了什么」，
 * 判断逻辑完全相同 —— 复制一份的话，早晚有一处判据不一致，
 * 表现为「插引用后编号自动对齐，但删了段落后不动」这种半好用的状态。
 */
async function renumberIfNeeded(): Promise<void> {
  const draft = current.value;
  if (!draft) return;

  const poolSize = draft.citation_pool?.length ?? 0;
  const state = collectMarkOrder(orderedBodyContents(), poolSize);

  if (state.dangling.length > 0) {
    const marks = state.dangling.map((n) => `[${n}]`).join("、");
    ElMessage.warning(
      `正文里有 ${marks} 在引用池中找不到对应文献，未自动重排。请核对这几个标记`,
    );
    return;
  }
  if (!needsRenumber(state)) return;

  citationBusy.value = true;
  try {
    const result = await apiRenumberCitations(draft.id);
    // 重排可能改了**别的章**，必须整篇重载；只换当前章会让切过去时 revision 对不上
    await reloadSections(draft.id);
    ElMessage.info(summarizeRenumber(result));
  } catch (error) {
    ElMessage.error(messageOf(error, "自动重排编号失败，请点「重排编号」手动处理"));
  } finally {
    citationBusy.value = false;
  }
}

/**
 * 用户点「保存」。
 *
 * 保存后顺带判断编号（B4-12 的「删除段落后编号重排」就落在这里）：
 * 删掉一段含 `[3]` 的字之后，正文里剩 `[1][2][4]`，保存这一刻才会被服务端看到，
 * 也才能被重排成 `[1][2][3]`。
 *
 * 不在每次 `onEditorInput` 时判断：那是打字过程中，每敲一个字都判断既浪费，
 * 而且中途的编号必然是不连续的（打 `[1` 还没收尾），会误触发。
 */
async function onSaveClick(): Promise<void> {
  const saved = await saveSection();
  if (saved === null) return;
  await renumberIfNeeded();
}

/**
 * 正文各章的当前内容，按 `order_index` 升序，**不含参考文献章**。
 *
 * 当前章取 `editorContent`（含未保存改动），其余取 `sections` 里的已存内容 ——
 * 这个口径必须与 `syncCitationNumbers` 调用的时序一致：它先保存再取，
 * 所以两边都等价于「服务端的正文」。取 `editorContent` 只是为了
 * 「保存被跳过时」也算得对。
 */
function orderedBodyContents(): string[] {
  return [...sections.value]
    .filter((s) => s.section_kind !== "references")
    .sort((a, b) => a.order_index - b.order_index)
    .map((s) => (s.id === activeSectionId.value ? editorContent.value : s.content));
}

/* ---------------- 插图（B4-16a） ---------------- */

const figurePickOpen = ref(false);
const figureInserting = ref(false);

/**
 * 本章第一张图应该拿到的图号。
 *
 * ## 为什么要数前面所有章的图
 *
 * 图号是**全篇连续**的（`图 1 … 图 12`），不是每章从 1 开始 —— 后者在中文期刊里
 * 会被要求改稿。所以要数「`order_index` 比本章小的所有章各有几张图」，再 +1。
 *
 * 用 `countSectionCaptions` 而不是数 `<img>`：一张图配一段图注，
 * 数图注等于数图，而图注的判据（紧跟图片的那一段）比裸 `<img>` 更稳
 * （用户从别处粘进来的图标、公式图片不该占图号）。
 */
const figureNumberBase = computed<number>(() => {
  const current = activeSection.value;
  if (current === null) return 1;
  let count = 0;
  for (const section of sections.value) {
    if (section.section_kind === "references") continue;
    if (section.order_index >= current.order_index) continue;
    count += countSectionCaptions(section.content);
  }
  return count + 1;
});

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(new Error("读取图片失败"));
    reader.readAsDataURL(blob);
  });
}

function openFigurePicker(): void {
  if (isReferencesSection.value) {
    ElMessage.info("参考文献章由引用池自动生成，不能插图");
    return;
  }
  figurePickOpen.value = true;
}

/**
 * 选中一张图库里的图 → 降采样 → 插入正文 → 重排本章图号。
 *
 * ## 为什么要降采样
 *
 * 正文是 DB 的 TEXT 列，而版本历史（B4-8）每一版都存完整正文。直接塞原图
 * （300KB–1.5MB）会让 20 个版本到上百 MB，一次保存的请求体也能到几 MB。
 * 编辑器里一屏只显示 700–900px，用不到 300dpi —— 原图留在图库，
 * 导出时按 `data-fig-id` 取（B4-16c）。详见 `utils/imageInline.ts`。
 *
 * ## 为什么插完要立刻重排本章
 *
 * 新图可能插在中间，它后面的图号全要 +1。不重排的话用户会看到
 * `图 1 / 图 2 / 图 2` 这种重号 —— 而"保存后才发现"就太晚了。
 * 跨章的影响（在前面章节插图会让后面章节的号过期）由「重排图号」按钮处理。
 */
async function onFigurePicked(figures: LibraryFigure[]): Promise<void> {
  const figure = figures[0];
  if (figure === undefined) return;
  const handle = editorRef.value;
  if (handle === null) return;

  figureInserting.value = true;
  try {
    const blob = await apiFetchFigureBlob(figure.id);
    /* 转成 dataURL 再降采样，**不要**用 `URL.createObjectURL`：
     * `downscaleForInline` 在「本来就不大」时**原样返回入参**，而 objectURL
     * 会在 `revoke` 之后失效 —— 存进正文的就是一个死链，表现为图裂
     * （`naturalWidth === 0`）。这个坑在验收时撞到过。 */
    const sourceUrl = await blobToDataUrl(blob);
    const inline = await downscaleForInline(sourceUrl);

    handle.insertFigure({
      src: inline.dataUrl,
      alt: figure.title,
      figureId: figure.id,
    });
    onEditorInput();

    // 立刻重排本章：insertFigure 里写的是占位 `图 1`
    const next = renumberSectionCaptions(editorContent.value, figureNumberBase.value);
    if (next.html !== editorContent.value) {
      editorContent.value = next.html;
      onEditorInput();
    }
    /* A5：本章图号变了，本章里「见图 N」的引用要跟着走。
       **必须在图号重排之后** —— 先跑引用重排的话，它建映射时读到的是旧图注，
       改出来的号会与重排后的图注错开一位（每个号看起来都合法，只有对着原文才发现）。 */
    applyXrefRenumber();
    ElMessage.success(
      inline.scaled
        ? `已插入「${figure.title}」（正文用 ${inline.width}×${inline.height}，导出时用图库原图）`
        : `已插入「${figure.title}」`,
    );
  } catch (error) {
    ElMessage.error(messageOf(error, "插入图片失败"));
  } finally {
    figureInserting.value = false;
  }
}

/**
 * 全篇重排图号。
 *
 * ## 为什么需要手动触发
 *
 * 「在前面的章节插一张图」会让后面所有章的图号过期，而那些章用户没打开过、
 * 编辑器里也没有它们的内容。自动改会**静默地提升那些章的 `revision`**，
 * 别的标签页手里的 `expected_revision` 立刻失效（表现为保存 409，
 * 而用户根本不知道自己动了什么）。
 *
 * 所以：本章的重排自动做（用户看得见），跨章的重排由这个按钮做，
 * 执行前明确告知会改几章。
 */
const renumberingFigures = ref(false);

/**
 * 「更多」菜单的命令分发（L3-5）。
 *
 * 两个命令都是"打开一个已有的流程"，不新增逻辑 ——
 * 这里只做分发，避免在模板里写内联分支（那样 CLI 会写成两个 if）。
 */
function onStructureCommand(cmd: string): void {
  if (cmd === "renumber") {
    void renumberAllFigures();
    return;
  }
  if (cmd === "template") {
    templateOpen.value = true;
  }
}

async function renumberAllFigures(): Promise<void> {
  const draft = current.value;
  if (draft === null) return;

  // 当前章用编辑器里的内容（含未保存改动），其余用已存内容
  const ordered = [...sections.value]
    .filter((section) => section.section_kind !== "references")
    .sort((a, b) => a.order_index - b.order_index)
    .map((section) => ({
      id: section.id,
      content: section.id === activeSectionId.value ? editorContent.value : section.content,
    }));

  const { changed } = renumberDocumentCaptions(ordered);

  /* A5：图号变了之后，正文里「见图 3」必须跟着走。
   *
   * 顺序不能反：`renumberAllXrefs` 内部要读图注里的号建映射，
   * 图注还没重排就去读，建出来的是旧映射 —— 引用会改成「旧号」，
   * 而图注已经变成新号，两边错开一位。**这是最难发现的一种错**：
   * 每个号看起来都是合法的，只有对着原文才发现指错了。
   *
   * 所以：把这次图号重排的结果当成输入喂给它。
   */
  const afterCaption = ordered.map((section) => ({
    id: section.id,
    content: changed.get(section.id) ?? section.content,
  }));
  const xrefResult = renumberAllXrefs(afterCaption);
  for (const [id, content] of xrefResult.changed) {
    changed.set(id, content);
  }

  // 当前章在 changed 里是正常的（编辑器内容改了），要写回编辑器而不是请求
  const currentChanged = changed.get(activeSectionId.value);
  const others = [...changed.entries()].filter(([id]) => id !== activeSectionId.value);

  if (currentChanged === undefined && others.length === 0) {
    ElMessage.info("图号已经是连续的，不用重排");
    return;
  }

  renumberingFigures.value = true;
  try {
    if (currentChanged !== undefined) {
      editorContent.value = currentChanged;
      onEditorInput();
    }
    let failed = 0;
    for (const [id, content] of others) {
      const section = sections.value.find((item) => item.id === id);
      if (section === undefined) continue;
      try {
        const updated = await apiSavePaperSection(id, {
          content,
          expected_revision: section.revision,
        });
        const index = sections.value.findIndex((item) => item.id === updated.id);
        if (index >= 0) sections.value[index] = updated;
      } catch {
        failed += 1;
      }
    }
    const parts = [`已重排图号`];
    if (currentChanged !== undefined) parts.push("本章（未保存）");
    if (others.length - failed > 0) parts.push(`另 ${others.length - failed} 章已保存`);
    if (failed > 0) parts.push(`${failed} 章保存失败（可能被别处改过，请刷新后重试）`);
    if (failed > 0) ElMessage.warning(parts.join("；"));
    else ElMessage.success(parts.join("；"));
  } finally {
    renumberingFigures.value = false;
  }
}

/* ---------------- 公式（B4-16b） ---------------- */

/* ---------------- 交叉引用（A5） ----------------
 *
 * ## 为什么是「从列表里选」而不是让用户打 `[[`
 *
 * `[[` 补全（像 `[@` 那样）在技术上可行，但它要求用户记得语法、
 * 而且在「我要引第 3 张图」这个真实意图里，用户**不知道**第 3 张图的 id
 * 是什么 —— 他只知道「那张熔池形貌的图」。所以正确入口是「列出本文的图表，
 * 让我认标题」，而不是「让你敲 id」。
 *
 * ## 为什么必须重排一次
 *
 * 插入的引用先按「当时算出来的号」写。但如果用户随后在前面插了一张图，
 * 那个号就过期了。重排由 `renumberAllXrefs` 统一做（见下方 `applyXrefRenumber`）。
 */
const xrefOpen = ref(false);
const xrefKeyword = ref("");

/** 全篇可选目标。打开浮层时算一次（图表不多，几十个，算得比读快）。 */
const xrefTargets = computed<XrefTarget[]>(() => {
  const titles = new Map(sections.value.map((s) => [s.id, s.title]));
  const ordered = [...sections.value]
    .filter((section) => section.section_kind !== "references")
    .sort((a, b) => a.order_index - b.order_index)
    .map((section) => ({
      id: section.id,
      // 本章用编辑器里的内容（含未保存改动），否则刚插的图不在列表里
      content: section.id === activeSectionId.value ? editorContent.value : section.content,
    }));
  return listXrefTargets(ordered, titles);
});

const xrefVisible = computed<XrefTarget[]>(() => {
  const needle = xrefKeyword.value.trim().toLowerCase();
  if (needle === "") return xrefTargets.value;
  return xrefTargets.value.filter(
    (target) =>
      target.label.toLowerCase().includes(needle) ||
      target.sectionTitle.toLowerCase().includes(needle),
  );
});

/** 目标在列表里的显示名：`图 3 · 熔池形貌`。未编号的标出来，不静默当成 0。 */
function xrefTargetLabel(target: XrefTarget): string {
  const prefix =
    target.number > 0
      ? target.kind === "eq"
        ? `式 (${target.number})`
        : `${XREF_LABELS[target.kind]} ${target.number}`
      : `${XREF_LABELS[target.kind]}（未编号）`;
  return `${prefix} · ${target.label}`;
}

function openXrefPicker(): void {
  if (isReferencesSection.value) {
    ElMessage.info("参考文献章由引用池自动生成，不能插交叉引用");
    return;
  }
  if (xrefTargets.value.length === 0) {
    ElMessage.info("本文还没有可引用的图、表或公式。先插图、插表或插公式再来。");
    return;
  }
  xrefKeyword.value = "";
  xrefOpen.value = true;
}

function insertXref(target: XrefTarget): void {
  const handle = editorRef.value;
  if (handle === null) {
    ElMessage.warning("编辑器还没准备好，请稍后再试");
    return;
  }
  handle.insertXref({ kind: target.kind, targetId: target.id, number: target.number });
  onEditorInput();
  xrefOpen.value = false;
  if (target.number <= 0) {
    ElMessage.warning(
      "已插入，但这个目标还没有编号（图缺图注 / 表是老内容没有 id），引用会显示成问号",
    );
  }
}

/**
 * 点正文里的一处交叉引用 → 跳到目标所在位置（A5）。
 *
 * ## 跳转分两种情况，行为不同
 *
 * - **目标在本章**：滚动到它并闪一下。用户立刻看到「图 3 长什么样」。
 * - **目标在别的章**：切过去。切完要等 DOM 渲染，用 `nextTick` 再找一次 ——
 *   不等的话 `querySelector` 拿到 null，表现是「点了没反应」。
 *
 * ## 找不到时不能静默
 *
 * 目标可能真的没了（图被删、表被删）。那时只提示「找不到」，
 * **不自动改引用文本** —— 改成一个别的号比留着问号更糟。
 */
async function jumpToXref(payload: { kind: "fig" | "tab" | "eq"; targetId: string }): Promise<void> {
  const target = xrefTargets.value.find(
    (item) => item.kind === payload.kind && item.id === payload.targetId,
  );
  if (target === undefined) {
    ElMessage.warning("这条引用指向的图表已经不在本文里了（可能被删掉了）");
    return;
  }

  if (target.sectionId !== activeSectionId.value) {
    activeSectionId.value = target.sectionId;
    // 切章是异步的（内容要重新加载进编辑器）
    await nextTick();
    await new Promise((resolve) => window.setTimeout(resolve, 260));
  }

  const root = document.querySelector(".rich-editor__surface");
  if (root === null) return;
  const selector =
    payload.kind === "fig"
      ? `img[data-fig-id="${CSS.escape(payload.targetId)}"]`
      : payload.kind === "tab"
        ? `table[data-tab-id="${CSS.escape(payload.targetId)}"]`
        : null;

  let element: Element | null = null;
  if (selector !== null) {
    element = root.querySelector(selector);
  } else {
    /* 公式没有 DOM 属性可查（正文里是 `$$…$$ {#label}` 纯文本），
       只能按「哪一段的文字里含这个 label」找。 */
    const needle = `{#${payload.targetId}}`;
    for (const paragraph of Array.from(root.querySelectorAll("p"))) {
      if ((paragraph.textContent ?? "").includes(needle)) {
        element = paragraph;
        break;
      }
    }
  }

  if (element === null) {
    ElMessage.warning("没找到目标。它可能还没渲染出来，稍等一下再点一次");
    return;
  }

  element.scrollIntoView({ block: "center", behavior: "smooth" });
  /* 闪一下：只滚动的话，用户落地后看不出「该看哪一个」——
     满屏都是图和公式。用 outline 而不是背景色：背景色会盖住正文，
     而 outline 不占布局、不挪动文字。 */
  const el = element as HTMLElement;
  el.style.outline = "2px solid var(--ink-900)";
  el.style.outlineOffset = "3px";
  window.setTimeout(() => {
    el.style.outline = "";
    el.style.outlineOffset = "";
  }, 1400);
}

/**
 * 跑一次交叉引用重排。
 *
 * ## 建映射要看全篇，写回只写当前章
 *
 * 两件事必须分开，否则其中一件一定是错的：
 *
 * - **只看本章**建映射 → 本章若不是第 1 章，图号会是「本章第 1 张图」而不是
 *   「全文第 5 张图」，公式号同理（公式号跨章连续）。引用会指到错的号。
 * - **写回所有章** → 用户没打开过的章 `revision` 静默提升，别的标签页手里的
 *   `expected_revision` 立刻过期（保存 409，而用户不知道自己动了什么）。
 *
 * 所以：全篇内容建映射（当前章用编辑器里的最新内容），只改当前章。
 */
function applyXrefRenumber(): void {
  const sectionId = activeSectionId.value;
  if (sectionId === null || isReferencesSection.value) return;
  const ordered = [...sections.value]
    .filter((section) => section.section_kind !== "references")
    .sort((a, b) => a.order_index - b.order_index)
    .map((section) => ({
      id: section.id,
      content: section.id === sectionId ? editorContent.value : section.content,
    }));
  const numbers = buildXrefNumbers(ordered);
  const result = applyXrefNumbers(editorContent.value, numbers);
  if (result.changed > 0) {
    editorContent.value = result.html;
    onEditorInput();
  }
}


const mathOpen = ref(false);
const mathSource = ref("");
const mathDisplay = ref(false);
const mathInserting = ref(false);

const mathPreviewHtml = computed(() => {
  // 读 `mathReady`：KaTeX 是动态加载的，加载完这里自动重算
  void mathReady.value;
  return previewMathHtml(mathSource.value, mathDisplay.value);
});

/** 公式语法是不是错的（KaTeX 会输出 `.katex-error`）。 */
const mathHasError = computed(() => mathPreviewHtml.value.includes("katex-error"));

function openMathDialog(): void {
  if (isReferencesSection.value) {
    ElMessage.info("参考文献章由引用池自动生成，不能插公式");
    return;
  }
  mathSource.value = "";
  mathDisplay.value = false;
  mathOpen.value = true;
  // 打开才加载（约 280KB）。不 await：预览区会在加载完后自己出现
  void ensureMathReady();
}

/**
 * 插入公式。
 *
 * 插入的是**源码**（`$…$` 或 `$$…$$`），渲染发生在预览与导出时 ——
 * 这样正文里存的始终是可编辑、可搜索、diff 友好的文本，
 * 而不是一堆 KaTeX 的 span（那种东西版本历史里根本看不懂改了什么）。
 */
function confirmMath(): void {
  const body = normalizeLatexInput(mathSource.value);
  if (body === "") {
    ElMessage.warning("先写点公式内容");
    return;
  }
  const handle = editorRef.value;
  if (handle === null) {
    ElMessage.warning("编辑器还没准备好，请稍后再试");
    return;
  }
  mathInserting.value = true;
  try {
    handle.insertMath(body, mathDisplay.value);
    onEditorInput();
    mathOpen.value = false;
    ElMessage.success(
      mathDisplay.value
        ? "已插入独立公式（编号在预览里按顺序生成）"
        : "已插入行内公式",
    );
  } finally {
    mathInserting.value = false;
  }
}

/* ---------------- `@` 插入引用（B4-12） ---------------- */

/**
 * 一条候选：可能已在引用池里（有号），也可能是文献库里的新文献（没号）。
 *
 * 两类合成一个列表，是为了让用户「打 @ 就能找到任何一篇」——
 * 分成两个框会变成「先想它在不在池里」，那是系统的实现细节，不是用户的心智。
 */
interface MentionCandidate {
  documentId: string;
  /** 一句话识别：「张三. 题名. 2020」 */
  label: string;
  /** 池内序号（1-based）；`null` = 还没进池，选中后要先加 */
  index: number | null;
}

const mentionOpen = ref(false);
/** 触发串的起点（`[@` 的 `[` 或裸 `@`）。只用于判断会话是否还活着。 */
const mentionStart = ref<number | null>(null);
const mentionCoords = ref<{ left: number; top: number; bottom: number } | null>(null);
const mentionKeyword = ref("");
const mentionActive = ref(0);
const mentionDocs = ref<DocumentItem[]>([]);
const mentionLoading = ref(false);
const mentionBusy = ref(false);

/** 池内匹配（本地过滤，不发请求）。 */
const mentionPoolHits = computed<MentionCandidate[]>(() => {
  const keyword = mentionKeyword.value.trim().toLowerCase();
  return citationPool.value
    .map((item, idx) => ({
      documentId: item.document_id,
      label: item.formatted,
      index: idx + 1,
    }))
    .filter((item) => keyword === "" || item.label.toLowerCase().includes(keyword));
});

/**
 * 文献库结果里**去掉已在池中的**，否则同一篇会以「有号 / 无号」出现两次。
 *
 * 用 `documentId` 比对而不是标题：同名不同篇的文献很常见（预印本与正刊）。
 */
const mentionDocHits = computed<MentionCandidate[]>(() => {
  const inPool = new Set(citationPool.value.map((item) => item.document_id));
  return mentionDocs.value
    .filter((doc) => !inPool.has(doc.id))
    .map((doc) => ({
      documentId: doc.id,
      label: [doc.authors, doc.title, doc.year]
        .filter((part) => part !== null && part !== undefined && String(part).trim() !== "")
        .join(". "),
      index: null,
    }));
});

/** 合并后的候选：池内优先（那是作者已经在引的），文献库在后。 */
const mentionCandidates = computed<MentionCandidate[]>(() => [
  ...mentionPoolHits.value,
  ...mentionDocHits.value,
]);

/**
 * 浮层位置。
 *
 * `coordsAtPos` 给的是**视口坐标**，所以浮层必须 `position: fixed`。
 * 空间不够时往上翻：底部只剩不到 280px 就把浮层的底边贴在 `@` 上沿 —
 * 否则在页面下半部分打字时浮层会被视口裁掉一半（看起来像「弹窗坏了」）。
 */
const mentionStyle = computed(() => {
  const coords = mentionCoords.value;
  if (coords === null) return { display: "none" };
  const HEIGHT = 300;
  const WIDTH = 460;
  const flipUp = coords.bottom + HEIGHT > window.innerHeight && coords.top > HEIGHT;
  const left = Math.min(Math.max(8, coords.left), Math.max(8, window.innerWidth - WIDTH - 8));
  return {
    left: `${left}px`,
    top: flipUp ? "auto" : `${coords.bottom + 6}px`,
    bottom: flipUp ? `${window.innerHeight - coords.top + 6}px` : "auto",
    width: `${WIDTH}px`,
  };
});

let mentionTimer: ReturnType<typeof setTimeout> | null = null;

/** 搜文献库。防抖 280ms —— 每敲一个字都发请求会让列表在打字时来回跳。 */
function scheduleMentionSearch(): void {
  if (mentionTimer !== null) clearTimeout(mentionTimer);
  mentionTimer = setTimeout(() => {
    void searchMentionDocs();
  }, 280);
}

async function searchMentionDocs(): Promise<void> {
  const keyword = mentionKeyword.value.trim();
  mentionLoading.value = true;
  try {
    const page = await apiListDocuments({ q: keyword, page: 1, page_size: 8 });
    mentionDocs.value = page.items;
  } catch {
    // 搜不到不算错：池内那部分仍然可用，静默降级
    mentionDocs.value = [];
  } finally {
    mentionLoading.value = false;
  }
}

function onMention(payload: {
  start: number;
  coords: { left: number; top: number; bottom: number };
}): void {
  if (isReferencesSection.value) return;
  mentionStart.value = payload.start;
  mentionCoords.value = payload.coords;
  mentionKeyword.value = "";
  mentionActive.value = 0;
  mentionDocs.value = [];
  mentionOpen.value = true;
  /* **不再把焦点搬进浮层的输入框**（A3）。
     ## 为什么这是关键改动
     搬焦点意味着「离开正文」：浮层里打的字不进文档，用户看不到正文里
     自己到底在找什么，而且打完还得点回正文继续写。
     现在关键词就是正文里 `[@` 后面的那几字，焦点一直没动过 ——
     打完直接回车。
     ## 为什么这也解决了中文输入
     关键词是**真的写进文档**的，拼音组合出来的汉字由 ProseMirror 正常收下。
     若改成在 `handleTextInput` 里拦按键拼关键词，IME 组合期间那个钩子
     根本不触发，中文一个字都进不来（本项目的文献标题全是中文）。
     候选立刻按空关键词展示一遍（池内全量），用户不等搜索就能↑↓选。 */
  void searchMentionDocs();
}

/** 会话期间关键词变化（关键词来自正文，不是来自某个输入框）。 */
function onMentionQuery(payload: { keyword: string }): void {
  if (!mentionOpen.value) return;
  mentionKeyword.value = payload.keyword;
  mentionActive.value = 0;
  scheduleMentionSearch();
}

/** ↑↓ 从编辑器层透传过来（焦点在正文里，不是浮层里）。 */
function onMentionMove(payload: { delta: 1 | -1 }): void {
  if (!mentionOpen.value) return;
  const total = mentionCandidates.value.length;
  if (total === 0) return;
  mentionActive.value = (mentionActive.value + payload.delta + total) % total;
}

/** 回车从编辑器层透传过来。 */
function onMentionConfirm(): void {
  if (!mentionOpen.value) return;
  const picked = mentionCandidates.value[mentionActive.value];
  if (picked !== undefined) void pickMention(picked);
}

/** 会话被编辑器结束（Esc / 光标移出 / 关键词越界）。 */
function onMentionClose(): void {
  mentionOpen.value = false;
  mentionStart.value = null;
  mentionCoords.value = null;
  mentionKeyword.value = "";
  mentionDocs.value = [];
  if (mentionTimer !== null) {
    clearTimeout(mentionTimer);
    mentionTimer = null;
  }
}

/**
 * 取消这次插入（点浮层外面 / 点「取消」）。
 *
 * **删触发串与关键词的活交给编辑器**：只有它知道会话的真实范围
 * （`[@` 是两个字符，裸 `@` 是一个，而且用户已经打进去几个字的长度也归它算）。
 * 父组件拿 `start` 去算的话，两处各算一遍迟早不一致 ——
 * 不一致的表现是「取消之后正文里还剩半个 `[@增材`」。
 */
function closeMention(): void {
  editorRef.value?.cancelMention();
  onEditorInput();
}

/**
 * 选中一篇。
 *
 * ## 顺序不能反：先换标记，再算编号
 *
 * `replaceMention` 把 `@` 换成 `[n]` 之后，正文里才有这个标记；
 * 先算编号会漏掉它。所以「加入池 → 拿到号 → 换标记 → 再自动对齐编号」。
 *
 * ## 为什么不在池里的要「先加池再插」
 *
 * 标记 `[n]` 的 `n` 是**池内序号**。文献不在池里就没有号可插。
 * 加池会同时重渲染参考文献章，这也是必须的（否则正文引了一篇、
 * 文末却没有它）。
 */
async function pickMention(item: MentionCandidate): Promise<void> {
  const draft = current.value;
  const handle = editorRef.value;
  if (draft === null || handle === null || !mentionOpen.value) {
    closeMention();
    return;
  }
  /* 浮层先关（它锚在触发串的坐标上，那段文字马上要被替换掉，留着会悬空） */
  mentionOpen.value = false;
  mentionCoords.value = null;
  mentionKeyword.value = "";

  mentionBusy.value = true;
  try {
    let number = item.index;
    if (number === null) {
      const result = await apiAddCitation(draft.id, item.documentId);
      current.value = result.draft;
      number = result.draft.citation_pool?.length ?? null;
      if (number === null) throw new Error("加入引用池后没有拿到编号");
      // 只换 sections，**不动编辑器内容** —— 编辑器里刚插的标记还没保存，
      // 走 `syncEditor` 会把它冲掉（那正是「插入引用后标记消失」的成因）
      sections.value = await apiListPaperSections(draft.id);
    }
    /* ## A3 这里修掉一个真缺陷
       原先调的是 `replaceMention(pos, "[n]")` —— 插进去的是**纯文本** `[3]`，
       没有 `data-cite-id`。也就是说 `@` 这条最常用的入口一直在绕过 A1：
       插出来的引用点不开、换样式不重排、体检也统计不到（它只数 mark）。
       现在改走 `insertCitationAtMention`，插的是真正的 citationRef 节点，
       同时把 `[@关键词` 那一段一起替换掉。 */
    handle.insertCitationAtMention(item.documentId, number, false);
    onEditorInput();
    scheduleCitationSync();
  } catch (error) {
    /* 失败也要把 `[@关键词` 清掉：留着是一段没人看得懂的残留。
       传 `null` + 0 会被渲染成 `[?]`，那不是我们想要的 ——
       所以失败时单独调 cancel。 */
    handle.cancelMention();
    onEditorInput();
    ElMessage.error(messageOf(error, "插入引用失败"));
  } finally {
    mentionBusy.value = false;
    mentionStart.value = null;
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
    const math = await apiExportPaperWord(draft.id);
    if (math.total === 0) {
      ElMessage.success("已开始下载");
    } else if (math.png + math.text === 0) {
      ElMessage.success(`已开始下载（${math.omml} 个公式可在 Word 里编辑）`);
    } else {
      // 有降级就要说清是哪一种：只写「部分公式降级」用户不知道要不要处理
      const parts = [`${math.omml} 个可编辑`];
      if (math.png > 0) parts.push(`${math.png} 个成了图片（改不了）`);
      if (math.text > 0) parts.push(`${math.text} 个只保留了源码`);
      ElMessage.warning(`已开始下载，但公式有降级：${parts.join("，")}`);
    }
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
  listLoadError.value = "";
  try {
    const page = await apiListPapers({ page: 1, page_size: 50, ...projectParams() });
    drafts.value = page.items;
    listTotal.value = page.total;
  } catch (error) {
    // 行内常驻，不只 toast（B2-17）
    listLoadError.value = messageOf(error, "加载论文列表失败");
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
    // W2-1 顺手修的既有 bug（2026-12-19）：`onMounted` 里的 loadStats 跑在
    // openFromQuery 选好草稿之前（那时 current 还是 null，早退）。所以「今日 +N /
    // 连续 N 天」原来一直没显示、状态栏也是空的。选好草稿后补一次。
    void loadStats();
    // 模板列表只影响按钮上的「版式：xxx」，晚一拍拉也行 —— 与正文并行发出去
    void loadTemplates();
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

/**
 * 回滚成功后的收尾（B4-8）。
 *
 * ## 为什么必须同步编辑区
 *
 * 回滚是**服务端**改了内容，而编辑器里是前端 state（`editorContent`）。
 * 只更新 `sections` 而不动编辑器的话，屏幕上的字还是旧的，用户会以为
 * 「回滚没生效」，再点一次保存 —— 于是刚回滚掉的新内容又被写回去了。
 *
 * ## 为什么不走 `syncEditor()`
 *
 * `syncEditor` 会清 `lastNotice` / `lastMaterialLevel` / 光标位置 ——
 * 那些是给「切章」用的。回滚是同一章内部的内容替换，生成提示（比如
 * 「素材：文献摘要级」）仍然成立，清了反而丢信息。
 */
function onSectionRestored(updated: PaperSection): void {
  const index = sections.value.findIndex((item) => item.id === updated.id);
  if (index >= 0) sections.value[index] = updated;
  else sections.value.push(updated);
  // 编辑器立刻换成回滚后的正文，并清掉「有未保存改动」——
  // 服务端已是这一版，编辑器与它一致
  editorContent.value = updated.content;
  editorDirty.value = false;
}

function syncEditor(): void {
  editorContent.value = activeSection.value?.content ?? "";
  editorDirty.value = false;
  lastNotice.value = "";
  lastMaterialLevel.value = null;
  // 切章后旧光标位置对新章没有意义。B4-11 之后光标由编辑器自己管：
  // `setContent` 会把选区重置到文档开头，不需要前端再清一份状态
}

/**
 * 切章（B1 之后**先保存再切**）。
 *
 * ## 为什么不再「拒绝切章」
 *
 * 原先 dirty 时直接 `ElMessage.warning` 并 return。那是「不丢数据」但很烦人：
 * 用户写了一句话想看一眼上一章，必须先点保存、再切、再切回来 ——
 * 而自动保存的存在意义正是让他不必想这件事。
 *
 * 现在：切之前把当前章存掉（静默），存失败就不切。
 * **失败不切**是关键 —— 存不进去说明有问题（409 或断网），
 * 这时切走会让那部分内容被 `syncEditor` 覆盖掉，是真的丢数据。
 *
 * 用 `async` 但模板里的事件不 await：切章是本地状态变更，
 * 用户不该等网络。保存成功的路径上，`activeSectionId` 会在 await 之后才改，
 * 所以视觉上几乎无感（本地接口 <50ms）。
 */
async function selectSection(id: string): Promise<void> {
  if (id === activeSectionId.value) return;
  clearAutoSaveTimer();
  if (editorDirty.value) {
    const saved = await saveNow({ reason: "before-leave" });
    if (saved === null) {
      ElMessage.warning("当前章节保存失败，已留在本章。修好后可再切，或按 Ctrl+S 重试");
      return;
    }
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
    scheduleAutoSave();
  }
}

/* ---------------- 自动保存（B1） ----------------
 *
 * ## 为什么必须有
 *
 * 原先只有手动「保存」按钮，且 `selectSection` 在 dirty 时**直接拒绝切章**
 * （「当前章节有未保存的修改，先保存再切换」）。两条加起来 = 写两千字
 * 忘了点保存，切章被拦，一旦误关页面就全没。
 *
 * ## 三个必须做对的地方
 *
 * ### 1. 防抖而非每次按键都发
 *
 * 论文正文一次输入会触发几十次 `onUpdate`。每次发请求既拖慢输入
 * （后端要拍版本快照），也会让 `revision` 涨得飞快 —— 那会让
 * 「历史版本」里全是「只差一个字」的噪声。
 *
 * 800ms：比常规防抖（300ms）长，因为这里的目标不是「看起来实时」，
 * 而是「停手时已经存了」。中途的每一次中间态都存下来毫无价值。
 *
 * ### 2. 串行队列，不能并发
 *
 * 保存带 `expected_revision`（乐观锁）。两次并发请求会拿同一个 revision，
 * 后到的那次必然 409 `SECTION_REVISION_CONFLICT` —— 而它其实什么都没冲突，
 * 只是自己的两次保存撞在了一起。用队列串起来即可。
 *
 * ### 3. 保存成功时**必须比对内容**
 *
 * 这是最容易写错的一处。`saveSection` 发出时用的是当时的 `editorContent`，
 * 但等它返回的几百毫秒里用户还在打字。若直接 `editorDirty = false`，
 * 「保存中打的那几个字」就被标成已保存 —— 用户切走后那几个字没了，
 * 而界面上写着「已保存」。所以只在「内容没再变过」时才清脏标记。
 */

const saveState = ref<SaveState>("idle");
/** 最近一次保存成功的时间（HH:MM）。`null` 表示本次会话还没保存过。 */
const lastSavedAt = ref<string | null>(null);
/** 上次自动保存失败的原因。界面显示它，并且**不自动重试**（见下）。 */
const saveError = ref<string | null>(null);

let autoSaveTimer: ReturnType<typeof setTimeout> | null = null;
/** 保存队列：把并发请求串起来，避免自己撞自己的乐观锁。 */
let saveQueue: Promise<unknown> = Promise.resolve();

function clearAutoSaveTimer(): void {
  if (autoSaveTimer !== null) {
    clearTimeout(autoSaveTimer);
    autoSaveTimer = null;
  }
}

/** 安排一次延迟保存。重复调用只保留最后一次（防抖）。 */
function scheduleAutoSave(): void {
  saveState.value = "dirty";
  saveError.value = null;
  clearAutoSaveTimer();
  autoSaveTimer = setTimeout(() => {
    autoSaveTimer = null;
    void runAutoSave();
  }, AUTO_SAVE_DELAY_MS);
}

/**
 * 执行一次自动保存。
 *
 * **失败不自动重试**。理由：失败通常是 409（另一个页面改了同一章）
 * 或网络断开。前者重试永远失败（revision 已经不对），后者重试会把
 * 浏览器变成重试机器。两种情况都需要人看一眼 —— 所以状态条变红并说明原因，
 * 用户点「重试」或刷新。
 */
async function runAutoSave(): Promise<void> {
  if (!editorDirty.value) return;
  if (activeSection.value === null) return;
  if (isReferencesSection.value) return;
  if (saveState.value === "saving") {
    /* 已经在存了。等它结束后若还脏，队列里的下一次会自动接着存 ——
       这里只需要重新排一次防抖，不必插队。 */
    scheduleAutoSave();
    return;
  }
  await saveNow({ reason: "auto" });
}

/**
 * 立即保存（自动 / 手动 / Ctrl+S / 切章前 / 离页前都走这里）。
 *
 * `reason` 决定要不要弹提示：
 * - `auto`：静默，只更新状态条
 * - `manual`：成功弹 toast（用户点了按钮，需要确认）
 * - `shortcut`：成功弹 toast —— 用户按了 Ctrl+S 必须得到反馈，否则会重复按
 * - `before-leave`：静默（切章时弹「已保存」会打断动作）
 */
async function saveNow(options: {
  reason: "auto" | "manual" | "shortcut" | "before-leave";
}): Promise<PaperSection | null> {
  const section = activeSection.value;
  if (section === null) return null;
  if (isReferencesSection.value) return section;
  if (saving.value) {
    /* 正在保存：把这次请求排到队尾，等前一次完成后再判断还脏不脏。
       返回 `section`（未更新的版本）—— 调用方要的是「保存这件事被安排了」，
       不是「拿到了最新 revision」。 */
    saveQueue = saveQueue.then(async () => {
      if (editorDirty.value) await saveNow({ reason: options.reason });
    });
    return section;
  }

  // 快照：保存期间用户可能继续输入，成功后再比对一次
  const sentContent = editorContent.value;
  const sentRevision = section.revision;

  saving.value = true;
  saveState.value = "saving";
  saveError.value = null;
  try {
    const updated = await apiSavePaperSection(section.id, {
      content: sentContent,
      expected_revision: sentRevision,
    });
    const index = sections.value.findIndex((s) => s.id === updated.id);
    if (index >= 0) sections.value[index] = updated;

    /* **只在内容没再变过时清脏标记**（见本段开头第 3 点）。
       若用户在保存期间又打了字，保持 dirty 并重新排一次自动保存。 */
    if (!isStillDirty(editorContent.value, sentContent)) {
      editorDirty.value = false;
      saveState.value = "saved";
    } else {
      saveState.value = "dirty";
      scheduleAutoSave();
    }
    lastSavedAt.value = new Date().toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
    });

    if (options.reason === "manual" || options.reason === "shortcut") {
      ElMessage.success(`已保存（第 ${updated.revision} 版）`);
    }
    /* 保存产生一条版本快照，统计会变（B5）。
       自动保存不刷 —— 用户打字期间不需要看着「今日 +N」每 800ms 跳一次。 */
    if (options.reason === "manual" || options.reason === "shortcut") {
      void loadStats();
    }
    return updated;
  } catch (error) {
    saveState.value = "error";
    saveError.value = messageOf(error, "保存失败");
    /* 手动保存失败必须提示；自动保存失败只用状态条显示 ——
       否则用户写一段话会被弹三四次错误，那种体验比丢字还糟。 */
    if (options.reason === "manual" || options.reason === "shortcut") {
      ElMessage.error(saveError.value);
    }
    return null;
  } finally {
    saving.value = false;
  }
}

/** 状态条文案（纯函数在 `utils/saveState`，便于单测）。 */
const saveStateLabel = computed<string>(() =>
  saveStateText(saveState.value, lastSavedAt.value, isReferencesSection.value),
);

/**
 * 保存当前章（薄包装，B1 之后所有保存都走 `saveNow`）。
 *
 * 保留这个函数是因为两处调用点（`syncCitationNumbers` 与 `onSaveClick`）
 * 的语义是「确保内容已经落盘」，而不是「执行一次保存动作」——
 * 用 `saveNow` 的 reason 区分弹不弹提示。
 *
 * `silent` 用于「程序内部顺带保存」的场景（插引用后为了重排而落盘）——
 * 那种保存不是用户点的，弹「已保存（第 N 版）」会让他以为自己的操作被吞了。
 */
async function saveSection(options: { silent?: boolean } = {}): Promise<PaperSection | null> {
  if (activeSection.value === null) return null;
  return saveNow({ reason: options.silent === true ? "before-leave" : "manual" });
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
  // 生成会覆盖正文；后端在覆盖前拍一版（B4-8），前端不再自己存
  generating.value = true;
  try {
    const result = await apiGeneratePaperSection(draft.id, {
      section_kind: section.section_kind as SectionKind,
      // 单章生成提示（B4-25）：从实验页带过来的取材说明。为空就传 null，
      // 后端按「无额外要求」处理 —— 传空串会变成一条空的 instruction
      instruction: sectionInstruction.value.trim() || null,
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
  target_words?: number | null;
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

/* ---------------- 目标字数 + 写作统计（B4 / B5） ----------------
 *
 * ## 为什么统计不随每次输入重拉
 *
 * 它聚合的是**版本历史**，而一次保存才产生一条版本。打字过程中拉取
 * 只会拿到不变的数据、白白打接口。所以：进页面拉一次，保存成功后刷新一次。
 */
const stats = ref<PaperStats | null>(null);
const statsLoading = ref(false);
const targetDialogOpen = ref(false);
const targetDraft = ref<string>("");

/** 目标进度。没设目标时是 null —— 那时不渲染进度条。 */
const targetInfo = computed(() =>
  targetProgress(totalChars.value, current.value?.target_words ?? null),
);

async function loadStats(): Promise<void> {
  const draft = current.value;
  if (draft === null) {
    stats.value = null;
    return;
  }
  statsLoading.value = true;
  try {
    stats.value = await apiGetPaperStats(draft.id);
  } catch {
    /* 统计失败不该影响写作。静默把卡片隐藏 —— 弹一条「统计加载失败」
       只会打断正在写字的人，而他本来也没在看统计。 */
    stats.value = null;
  } finally {
    statsLoading.value = false;
  }
}

function openTargetDialog(): void {
  targetDraft.value = String(current.value?.target_words ?? "");
  targetDialogOpen.value = true;
}

/**
 * 保存目标。
 *
 * 空输入 = 取消目标（传 `null`）。**不能传 0** ——
 * 后端会 422，而「目标 0 字」在界面上是恒满的进度条，没有意义。
 */
async function saveTargetWords(): Promise<void> {
  const raw = targetDraft.value.trim();
  const value = raw === "" ? null : Number(raw);
  if (value !== null && (!Number.isFinite(value) || value <= 0)) {
    ElMessage.warning("目标字数要是正整数；想取消目标就清空输入框");
    return;
  }
  await saveMeta({ target_words: value });
  targetDialogOpen.value = false;
}

/* ---------------- 大纲统计 + 拖拽重排（B2 / B3） ----------------
 *
 * ## 字数口径改了
 *
 * 原来是 `content.length` —— 富文本里 `<p></p>` 是 7 个字符、零个字，
 * 空章节显示成「7 字」，而顶部的「全文 N 字」与后端 `total_chars`
 * （纯文本口径）对不上。后端 `plain_chars()` 的注释写着
 * 「所有『多少字』的口径都走这里」，前端这里之前是个例外。
 *
 * ## 为什么集中算一次
 *
 * `htmlToPlain` 走 DOMParser，是这里唯一的性能开销。章节列表每个条目
 * 要读两次字数（`is-empty` 判定 + 显示），大纲表格还要读字数与引用数。
 * 分散算等于同一段 HTML 被解析 3–4 遍。
 */
const sectionStats = computed<Map<string, SectionStat>>(() => {
  const map = new Map<string, SectionStat>();
  for (const section of sections.value) {
    map.set(section.id, buildSectionStat(section.content, section.is_complete));
  }
  return map;
});

/** 拿不到统计时按空章节处理，不让模板里出现 undefined。 */
function sectionStat(section: PaperSection): SectionStat {
  return sectionStats.value.get(section.id) ?? EMPTY_SECTION_STAT;
}

function sectionCharCount(section: PaperSection): number {
  return sectionStat(section).chars;
}

/** 参考文献章：固定在末尾、不可拖、不可标完成。 */
const referencesSection = computed<PaperSection | null>(
  () => sections.value.find((s) => s.section_kind === "references") ?? null,
);

const faceTab = ref<"edit" | "outline">("edit");

const dragFromIndex = ref<number | null>(null);
/** 插入位（0..n）。null = 当前没有可落下的位置。 */
const dragInsertAt = ref<number | null>(null);
const reordering = ref(false);
/* 拖完会补发一次 click（浏览器行为），不抑制的话会顺带切章并触发一次保存。
   用一个短命的标记吞掉那一次。 */
let suppressClickUntil = 0;

function onSectionDragStart(event: DragEvent, index: number): void {
  const section = sections.value[index];
  if (section === undefined || section.section_kind === "references") {
    event.preventDefault();
    return;
  }
  dragFromIndex.value = index;
  dragInsertAt.value = null;
  if (event.dataTransfer !== null) {
    event.dataTransfer.effectAllowed = "move";
    /* Firefox 不调 setData 就不会真正开始拖拽（表现为「按住不动」）。
       值本身用不到，但必须写。 */
    event.dataTransfer.setData("text/plain", section.id);
  }
}

function onSectionDragOver(event: DragEvent, index: number): void {
  if (dragFromIndex.value === null) return;
  event.preventDefault();
  if (event.dataTransfer !== null) event.dataTransfer.dropEffect = "move";
  const row = event.currentTarget as HTMLElement | null;
  if (row === null) return;
  const rect = row.getBoundingClientRect();
  dragInsertAt.value = insertIndexFromPointer(
    index,
    event.clientY,
    rect.top,
    rect.height,
  );
}

function clearDragState(): void {
  dragFromIndex.value = null;
  dragInsertAt.value = null;
}

function onSectionDragEnd(): void {
  suppressClickUntil = Date.now() + 250;
  clearDragState();
}

function onSectionDragLeave(event: DragEvent): void {
  /* 只在离开整个列表时清指示线。逐行 leave 会闪 —— 行与行之间移动时
     目标行先 leave 再 enter，指示线会跳一下。 */
  const next = event.relatedTarget as Node | null;
  const list = event.currentTarget as HTMLElement | null;
  if (list !== null && next !== null && list.contains(next)) return;
  dragInsertAt.value = null;
}

async function onSectionDrop(event: DragEvent): Promise<void> {
  event.preventDefault();
  const from = dragFromIndex.value;
  const insertAt = dragInsertAt.value;
  suppressClickUntil = Date.now() + 250;
  clearDragState();
  if (from === null || insertAt === null) return;
  await applySectionOrder(from, insertAt);
}

/**
 * 提交新顺序。
 *
 * 乐观更新：先按新顺序重排本地数组（指示线落下就立刻看到结果），
 * 请求失败再整体回弹。**回弹用的是同一个数组引用 `before`**，
 * 不重新拉接口 —— 拖拽失败的常见原因是网络断了，那时候拉接口也会失败。
 */
async function applySectionOrder(fromIndex: number, insertAt: number): Promise<void> {
  if (reordering.value || current.value === null) return;

  const outcome = moveSection(
    sections.value.map((s) => s.id),
    fromIndex,
    insertAt,
    referencesSection.value?.id ?? null,
  );
  if (!outcome.changed) return;

  const before = sections.value;
  const byId = new Map(before.map((s) => [s.id, s]));
  sections.value = outcome.ids.map((id, index) => {
    const section = byId.get(id);
    // 理论上不会缺（outcome 的 id 全来自 before），兜底保持类型安全
    return section === undefined ? before[index] : { ...section, order_index: index };
  });

  reordering.value = true;
  try {
    await apiReorderPaperSections(current.value.id, outcome.ids);
  } catch (error) {
    sections.value = before;
    /* 必须**同时**说清两件事：顺序没存上、已经退回去了。
       只说「网络异常，请稍后重试」的话，用户会以为刚才那次拖动还在排队，
       接着手动再拖一遍 —— 而实际上下一次会从旧顺序重新算起。 */
    const reason = messageOf(error, "");
    ElMessage.error(
      reason === ""
        ? "顺序没保存成功，已恢复原顺序"
        : `顺序没保存成功，已恢复原顺序（${reason}）`,
    );
  } finally {
    reordering.value = false;
  }
}

/** 大纲里点一行：回到正文页签并选中那一章。 */
function openSectionFromOutline(sectionId: string): void {
  faceTab.value = "edit";
  selectSection(sectionId);
}

/**
 * 轴里点章节。
 *
 * 拖拽结束浏览器会补发一次 click，不吞掉的话会顺带切章 ——
 * 而 `selectSection` 在 dirty 时会先保存再切，等于「拖了一下顺序
 * 顺手把正文也存了一版」，版本历史里会多出一条没人要求的记录。
 */
function onOutlineItemClick(sectionId: string): void {
  if (Date.now() < suppressClickUntil) return;
  selectSection(sectionId);
}

const outlineSummary = computed(() => {
  let chars = 0;
  let cites = 0;
  let done = 0;
  let counted = 0;
  for (const section of sections.value) {
    if (section.section_kind === "references") continue;
    const stat = sectionStat(section);
    chars += stat.chars;
    cites += stat.cites;
    if (stat.status === "complete") done += 1;
    counted += 1;
  }
  return { chars, cites, done, counted };
});

/** 本稿是否存在「纯文本引用」（A1 之前的稿）。只用于显示一句说明。 */
const hasLegacyCitations = computed(() =>
  sections.value.some((s) => sectionStat(s).legacyCitations),
);

/**
 * 标记 / 取消「已定稿」。
 *
 * 乐观更新 + 失败回弹。这里不用 `applySectionOrder` 那种整数组替换，
 * 因为只涉及一章 —— 整数组替换会让其它章的引用身份变化，
 * 编辑区正开着的那章会闪一下。
 */
const completingId = ref<string | null>(null);

async function toggleSectionComplete(section: PaperSection): Promise<void> {
  if (completingId.value !== null) return;
  const next = !section.is_complete;
  completingId.value = section.id;
  const index = sections.value.findIndex((s) => s.id === section.id);
  const snapshot = index >= 0 ? { ...sections.value[index] } : null;
  if (index >= 0) {
    sections.value[index] = { ...sections.value[index], is_complete: next };
  }
  try {
    const updated = await apiSetPaperSectionComplete(section.id, next);
    const at = sections.value.findIndex((s) => s.id === updated.id);
    if (at >= 0) sections.value[at] = updated;
  } catch (error) {
    if (snapshot !== null) {
      const at = sections.value.findIndex((s) => s.id === snapshot.id);
      if (at >= 0) sections.value[at] = snapshot;
    }
    ElMessage.error(messageOf(error, "标记失败，已恢复原状态"));
  } finally {
    completingId.value = null;
  }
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

/* ---------------- Ctrl+S 与离页保护（B1） ----------------
 *
 * ## 为什么用 `document.addEventListener` 而不是挂在编辑器上
 *
 * Ctrl+S 是**页面级**意图（「把这篇稿存下来」），不是「编辑器里的动作」。
 * 光标在标题输入框、在引用池搜索框、甚至没聚焦任何输入控件时按，
 * 都应该保存当前章。挂在编辑器上只有聚焦正文时才生效 ——
 * 那种「明明按了却没反应」最难归因。
 *
 * ## 为什么必须 `preventDefault`
 *
 * 不拦的话浏览器会弹「另存为网页」对话框，把用户从写作流程里踢出去。
 * 这个坑很实际：用户在论文页按 Ctrl+S，等来的是一个保存 html 的对话框。
 *
 * ## 为什么 G2（快捷键注册表）做完后要迁移
 *
 * 现在只有这一个全局快捷键，手写一次是合理的。等 B1 之后再加 `Ctrl+K`
 * （已有，在 DefaultLayout）、新建任务等，就该统一到一个注册表 ——
 * 否则每个页面各写一份 `keydown`，冲突检测和「输入框内不触发」的规则
 * 会散在十几处。
 */

/**
 * 离页前尽力保存。
 *
 * ## 为什么用 `pagehide` 而不是 `beforeunload`
 *
 * `beforeunload` 在移动端和某些浏览器里不可靠；而 `pagehide` 是
 * Page Lifecycle 规范里「页面即将被丢弃」的统一事件，覆盖刷新/关闭/前进后退。
 *
 * ## 为什么这里只能是「尽力」
 *
 * 浏览器不允许在 `pagehide` 里等异步请求完成。所以这里发出去就不管了 ——
 * 成功与否取决于请求能不能在页面销毁前抵达服务端。
 * **真正的保障是自动保存（800ms）**：正常写作时最多丢 0.8 秒的输入。
 * 这个回调只覆盖「刚打完最后一个字就立刻关页面」那一下。
 *
 * 用 `fetch(..., { keepalive: true })` 而不是 axios：keepalive 让浏览器
 * 在页面销毁后仍继续这个请求，axios 没有暴露这个选项。
 */
function flushOnPageHide(): void {
  if (!editorDirty.value || activeSection.value === null) return;
  const section = activeSection.value;
  if (section.section_kind === "references") return;
  try {
    void fetch(`/api/v1/papers/sections/${section.id}`, {
      method: "PUT",
      keepalive: true,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${localStorage.getItem("scia_access_token") ?? ""}`,
      },
      body: JSON.stringify({
        content: editorContent.value,
        expected_revision: section.revision,
      }),
    });
    /* 本地标记成已存 —— 请求可能失败，但此时页面已经在卸载，
       再让状态条显示「有改动未保存」没有任何人能看见，只会让
       「重进来看见脏标记」变成误报。 */
    editorDirty.value = false;
  } catch {
    /* 忽略：页面正在销毁，没有可展示错误的地方 */
  }
}

/* Ctrl+S 走注册表（G2）。`allowInInput` 保持 false —— 焦点在正文里时
   它是 contenteditable，本来就属于「输入框」，但保存恰恰要在这里生效。
   所以这一条的特殊之处是：**它必须在输入框里也能触发**。
   与 `Ctrl+K` 不同的是，它只在有稿、且当前章可编辑时才做实事。 */
useHotkey({
  combo: "Ctrl+S",
  owner: "PaperView/保存",
  allowInInput: true,
  handler: () => {
    if (current.value === null) return;
    if (activeSection.value === null || isReferencesSection.value) return;
    /* Ctrl+S 是**显式**保存：即使没有改动也要给反馈（用户按了就得有回应），
       否则他会以为快捷键没生效而反复按。 */
    if (!editorDirty.value) {
      ElMessage.info("这一章没有未保存的改动");
      return;
    }
    clearAutoSaveTimer();
    void saveNow({ reason: "shortcut" }).then((saved) => {
      if (saved !== null) void renumberIfNeeded();
    });
  },
});

onMounted(() => {
  void openFromQuery();
  void loadStats();
  // 引用样式清单（A2）。一次拉取，进页面就有下拉内容 ——
  // 放到「点开引用池」时再拉会让下拉先空白一下。
  void loadCitationStyles();
  window.addEventListener("pagehide", flushOnPageHide);
});

onBeforeUnmount(() => {
  clearAutoSaveTimer();
  window.removeEventListener("pagehide", flushOnPageHide);
});

/**
 * 从任务浮窗的「查看结果」跳进来时，直接打开那篇论文（`/papers?draft=<id>`）。
 * 从实验页跳进来时带 `?section=results&from=…&metrics=…`（B4-25）。
 *
 * 为什么不用 `onMounted` 读一次 query：用户本来就在论文页时，
 * 「查看结果」只改 query、组件实例不重建 —— `onMounted` 不会再跑，
 * 表现为「点了跳过来，但还停在上一次打开的那篇」。所以走 watch + immediate。
 */
async function openFromQuery(): Promise<void> {
  const target = route.query.draft;
  if (typeof target === "string" && target) {
    await loadDrafts({ autoSelect: false });
    await openDraft(target);
  } else {
    await loadDrafts({ autoSelect: true });
  }
  await applySectionQuery();
  clearSectionQuery();
}

/** 读取 `section` / `from` / `metrics` 三个键，切章并预填生成提示。 */
async function applySectionQuery(): Promise<void> {
  const wantKind = typeof route.query.section === "string" ? route.query.section : "";
  const from = typeof route.query.from === "string" ? route.query.from : "";
  const metrics = typeof route.query.metrics === "string" ? route.query.metrics : "";
  if (wantKind === "" && from === "" && metrics === "") return;

  // 生成提示先填上：它与「有没有这一章」无关，用户即使手动切章也用得上
  const instruction = buildSectionInstruction(from, metrics);
  if (instruction !== "") sectionInstruction.value = instruction;

  if (wantKind === "") return;
  if (current.value === null) {
    /* 没有草稿时静默返回的话，用户会觉得「点了下一步，过来什么都没变」。
       说一句他才知道要先把草稿建起来。 */
    ElMessage.info("已选好结果章，但还没有论文草稿 —— 先在左侧新建或选择一篇");
    return;
  }
  const section = pickSectionByKind(sections.value, wantKind);
  if (section === null) {
    // 不回落到第一章：那等于让他以为切到了结果章却在写引言
    ElMessage.warning(`这篇稿子里没有「${wantKind}」章，已停在当前章节`);
    return;
  }
  /* 直接赋值而不是调 `selectSection`：后者在 `editorDirty` 时会拦住并提示，
     而此时是「刚打开/刚切草稿」，编辑器里的内容属于上一篇，没有未保存修改。
     调它会因为上一刻的 dirty 标记而拒绝切章，表现为「跳过来还停在旧章」。 */
  activeSectionId.value = section.id;
  syncEditor();
}

/** 三个键消费完就从 URL 上摘掉（一次性意图，刷新不该重放）。 */
function clearSectionQuery(): void {
  const keys = ["section", "from", "metrics"] as const;
  if (keys.every((key) => route.query[key] === undefined)) return;
  const rest = { ...route.query };
  for (const key of keys) delete rest[key];
  void router.replace({ path: route.path, query: rest });
}

watch(
  () => route.query.draft,
  (target) => {
    if (typeof target === "string" && target) {
      void openFromQuery();
    }
  },
);

/* 只改 `section`（已经在论文页、又从实验页点进来）也要响应 ——
   这种情况下 `draft` 没变，上面的 watch 不触发。 */
watch(
  () => route.query.section,
  (kind) => {
    if (typeof kind === "string" && kind) {
      void applySectionQuery().then(clearSectionQuery);
    }
  },
);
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
        <PageShell
          skeleton="axis"
          title="论文撰写"
        />

        <!-- 我的痕迹：轴里页头下方（2026-12-02）。
             原先整条在页头**上方**，第一眼是「0 条摘录」而不是「论文撰写」。
             它带 sections，导师意见能锚定到具体章节。 -->
        <div class="axis-trace">
          <WorkTrace :sections="sectionOptions" />
        </div>

        <div class="axis-group paper-axis-group">
          <PaperDraftList
            :load-error="listLoadError"
            @retry="loadDrafts()"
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
          <nav
            class="section-outline"
            aria-label="章节列表"
            @dragleave="onSectionDragLeave"
            @drop="onSectionDrop"
            @dragover.prevent
          >
            <button
              v-for="(section, index) in sections"
              :key="section.id"
              type="button"
              class="section-outline__item"
              :class="{
                'is-active': section.id === activeSectionId,
                'is-empty': sectionCharCount(section) === 0,
                'is-dragging': dragFromIndex === index,
                'is-drop-before': dragInsertAt === index,
              }"
              :data-section-kind="section.section_kind"
              :draggable="section.section_kind !== 'references' && !reordering"
              :title="
                section.section_kind === 'references'
                  ? '参考文献由引用池生成，固定在最后'
                  : '可拖动调整顺序'
              "
              @dragend="onSectionDragEnd"
              @dragstart="onSectionDragStart($event, index)"
              @dragover="onSectionDragOver($event, index)"
              @click="onOutlineItemClick(section.id)"
            >
              <span class="section-outline__title">{{ section.title }}</span>
              <span class="section-outline__count">
                {{ sectionCharCount(section) > 0 ? sectionCharCount(section) : "—" }}
              </span>
            </button>
            <!-- 末尾落点：没有参考文献章时，插到最后也要有指示线 -->
            <span
              v-if="dragInsertAt !== null && dragInsertAt >= sections.length"
              class="section-outline__drop-end"
              aria-hidden="true"
            />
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
              <!-- 正文 / 大纲（B3）：放在元信息这一行的最左边，
                   因为它切换的是**这一整块面板的内容**，不是某个局部操作。 -->
              <el-radio-group v-model="faceTab" size="small" class="paper-head__tabs">
                <el-radio-button value="edit">正文</el-radio-button>
                <el-radio-button value="outline">大纲</el-radio-button>
              </el-radio-group>
              <el-tag size="small" type="info">
                {{ STATUS_LABELS[current.status] ?? current.status }}
              </el-tag>
              <span v-if="current.target_venue" class="paper-head__venue">
                目标：{{ current.target_venue }}
              </span>
              <!-- 字数 / 目标进度 / 保存状态已搬到页面底部状态栏（W2-1，2026-12-19）：
                   Word 式布局 —— 顶格式条、中页面、底状态栏。 -->
            </div>
          </div>
          <div class="paper-head__actions">
            <el-button size="small" @click="previewVisible = true">整篇预览</el-button>
            <!-- 分屏预览开关（B4-10）：与「整篇预览」并列，因为它们是同一件事的两种看法
                 （一个是打印前通读，一个是边改边看版式）。 -->
            <el-button
              size="small"
              :type="splitOpen ? 'primary' : 'default'"
              :plain="splitOpen"
              @click="splitOpen = !splitOpen"
            >
              {{ splitOpen ? "收起预览" : "分屏预览" }}
            </el-button>
            <!-- 分组分隔（2026-12-08）：6 个按钮一字排开时没有停顿，
                 用户得逐个读才知道哪两个是一类。分三组：
                   ① 看（整篇预览 / 分屏预览）
                   ② 结构（重排图号）
                   ③ 出（版式 / 导出 Word / 改状态）
                 用竖线而不是间距分组 —— 间距已经用到 8px，再加就要换行。 -->
            <span class="paper-head__divider" aria-hidden="true" />
            <!-- 重排图号（B4-16a）：在前面的章插过图之后，后面各章的号会过期。
                 本章的号在插图时已自动修好，这条处理「别的章」。 -->
            <!-- 低频结构操作收进「更多」（L3-5，2026-12-11）。
                 ## 收的是哪两个、为什么是它们
                 「重排图号」在前面的章插过图之后才需要，平时不用；
                 「版式」是设一次就不动的模板选择。两个都是**改一次管很久**的类型。

                 留下的四个是每天都会碰的：整篇预览（导出前通读）、
                 分屏预览（边改边看）、导出 Word（交东西）、改状态（走投稿流程）。

                 ## 为什么合并成一个下拉而不是各自保留
                 页头原来 6 个控件，实测 1440 宽刚好、1366 就开始挤。
                 L3-5 的目标是 ≤5 —— 而这两个恰好是"平时不用但必须找得到"，
                 正是「更多」该装的东西。功能一个没少，只是换了入口。

                 ## 为什么版式名仍要显示在按钮外
                 原来按钮上写着「版式：中文期刊」，不点开就知道会导出成什么样。
                 收进菜单后这个信息没了 —— 所以菜单项的文案带上当前值
                 （「版式：中文期刊」），点开就能确认。 -->
            <el-dropdown trigger="click" @command="onStructureCommand">
              <el-button size="small" :loading="renumberingFigures || templateSaving">
                更多 ▾
              </el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="renumber">
                    重排图号（全篇按出现顺序）
                  </el-dropdown-item>
                  <el-dropdown-item command="template" divided>
                    版式：{{ currentTemplateLabel }}
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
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

        <!-- Word 式格式条（W2-1，2026-12-19）：页头下面、正文上面，固定不跟着滚动。
             原来这排按钮在 RichTextEditor 内部，会跟着正文一起滚走 —— 写到页面下方
             想加粗还得先滚回去。现在搬到这一层（编辑器传 hide-toolbar）。
             高亮状态：编辑器每次事务后发 format-state；点按钮调 editorRef 上 expose 的方法。 -->
        <div
          v-if="faceTab === 'edit' && activeSection && !isReferencesSection"
          class="paper-formatbar"
          role="toolbar"
          aria-label="正文格式"
        >
          <!-- 段落样式：正文 / H1 / H2 / H3 -->
          <div class="paper-formatbar__group" role="group" aria-label="段落样式">
            <button
              v-for="item in BLOCK_OPTIONS"
              :key="item.level"
              type="button"
              class="paper-formatbar__btn paper-formatbar__btn--block"
              :class="{ 'is-active': isBlockActive(editorFmt, item.level) }"
              :aria-pressed="isBlockActive(editorFmt, item.level)"
              :title="item.level === 0 ? '正文（取消标题）' : `${item.label} 标题`"
              @click="editorRef?.setHeading(item.level)"
            >
              {{ item.label }}
            </button>
          </div>

          <span class="paper-formatbar__sep" aria-hidden="true" />

          <div class="paper-formatbar__group" role="group" aria-label="字符格式">
            <button
              type="button"
              class="paper-formatbar__btn"
              :class="{ 'is-active': editorFmt.bold }"
              :aria-pressed="editorFmt.bold"
              title="加粗 (Ctrl+B)"
              @click="editorRef?.toggleBold()"
            >
              <strong>B</strong>
            </button>
            <button
              type="button"
              class="paper-formatbar__btn"
              :class="{ 'is-active': editorFmt.italic }"
              :aria-pressed="editorFmt.italic"
              title="斜体 (Ctrl+I)"
              @click="editorRef?.toggleItalic()"
            >
              <em>I</em>
            </button>
            <button
              type="button"
              class="paper-formatbar__btn"
              :class="{ 'is-active': editorFmt.underline }"
              :aria-pressed="editorFmt.underline"
              title="下划线 (Ctrl+U)"
              @click="editorRef?.toggleUnderline()"
            >
              <u>U</u>
            </button>
          </div>

          <span class="paper-formatbar__sep" aria-hidden="true" />

          <div class="paper-formatbar__group" role="group" aria-label="列表与引用">
            <button
              type="button"
              class="paper-formatbar__btn"
              :class="{ 'is-active': editorFmt.bulletList }"
              :aria-pressed="editorFmt.bulletList"
              title="无序列表"
              @click="editorRef?.toggleBulletList()"
            >
              • 列表
            </button>
            <button
              type="button"
              class="paper-formatbar__btn"
              :class="{ 'is-active': editorFmt.orderedList }"
              :aria-pressed="editorFmt.orderedList"
              title="有序列表"
              @click="editorRef?.toggleOrderedList()"
            >
              1. 列表
            </button>
            <button
              type="button"
              class="paper-formatbar__btn"
              :class="{ 'is-active': editorFmt.blockquote }"
              :aria-pressed="editorFmt.blockquote"
              title="引用块"
              @click="editorRef?.toggleBlockquote()"
            >
              引用
            </button>
          </div>

          <span class="paper-formatbar__sep" aria-hidden="true" />

          <div class="paper-formatbar__group" role="group" aria-label="插入">
            <button
              type="button"
              class="paper-formatbar__btn"
              title="插入 3×3 表格（带表头）"
              @click="editorRef?.insertTable()"
            >
              表格
            </button>
            <button
              type="button"
              class="paper-formatbar__btn"
              title="插入图库里的图"
              @click="openFigurePicker"
            >
              插图
            </button>
            <button
              type="button"
              class="paper-formatbar__btn"
              title="插入公式（LaTeX 源码）"
              @click="openMathDialog"
            >
              公式
            </button>
            <button
              type="button"
              class="paper-formatbar__btn"
              title="插入交叉引用（图 / 表 / 公式）"
              @click="openXrefPicker"
            >
              引用图表
            </button>
          </div>

          <template v-if="editorFmt.inTable">
            <span class="paper-formatbar__sep" aria-hidden="true" />
            <div class="paper-formatbar__group" role="group" aria-label="表格行列">
              <button type="button" class="paper-formatbar__btn" title="在下方加一行" @click="editorRef?.addRow()">＋行</button>
              <button type="button" class="paper-formatbar__btn" title="在右侧加一列" @click="editorRef?.addColumn()">＋列</button>
              <button type="button" class="paper-formatbar__btn" title="删除当前行" @click="editorRef?.deleteRow()">－行</button>
              <button type="button" class="paper-formatbar__btn" title="删除当前列" @click="editorRef?.deleteColumn()">－列</button>
              <button type="button" class="paper-formatbar__btn" title="删除整个表格" @click="editorRef?.deleteTable()">删表</button>
            </div>
          </template>

          <span class="paper-formatbar__sep" aria-hidden="true" />

          <!-- 插入引用（Word 的「插入引文」）：下拉列引用池，点一条把 [n] 插到光标处。
               与引用池里每条右边的「插入到光标处」是同一个动作（insertCitation）。 -->
          <el-dropdown trigger="click" @command="(cmd: number) => insertCitation(cmd)">
            <button
              type="button"
              class="paper-formatbar__btn paper-formatbar__btn--cite"
              title="把引用池里的 [n] 插到光标处"
            >
              插入引用 ▾
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item
                  v-for="(item, index) in citationPool"
                  :key="item.document_id"
                  :command="index + 1"
                >
                  {{ citationOptionLabel(index + 1, item.formatted) }}
                </el-dropdown-item>
                <el-dropdown-item v-if="citationPool.length === 0" disabled>
                  引用池还是空的：先点下方「引用池」里的「添加引用」
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>

          <span class="paper-formatbar__spacer" />

          <div class="paper-formatbar__group" role="group" aria-label="撤销重做">
            <button
              type="button"
              class="paper-formatbar__btn"
              :disabled="!editorFmt.canUndo"
              title="撤销 (Ctrl+Z)"
              @click="editorRef?.undo()"
            >
              撤销
            </button>
            <button
              type="button"
              class="paper-formatbar__btn"
              :disabled="!editorFmt.canRedo"
              title="重做 (Ctrl+Shift+Z)"
              @click="editorRef?.redo()"
            >
              重做
            </button>
          </div>
        </div>

        <!-- 导出不可用：必须说明原因，不能只置灰 -->
        <div v-if="exportAvailability && !exportAvailability.available" class="warn-banner">
          <span class="warn-banner__icon">!</span>
          <div class="warn-banner__text">
            <strong>Word 导出当前不可用</strong>
            <p>{{ exportAvailability.reason }}</p>
          </div>
        </div>

        <template v-if="faceTab === 'edit'">
        <!-- 查找和替换（W2-2，2026-12-20）：Ctrl+F 开 / Ctrl+H 到替换框。
             两行：查找（输入 + 第 N / 共 M 条 + 上/下一处 + 关闭）· 替换（输入 + 替换 + 全部替换）。
             高亮是编辑器里的 ProseMirror decoration —— 不进正文、不进保存。 -->
        <div v-if="findOpen" class="paper-findbar" role="search" aria-label="查找和替换">
          <div class="paper-findbar__row">
            <input
              ref="findInputRef"
              v-model="findQuery"
              class="paper-findbar__input"
              type="search"
              placeholder="在正文里查找…"
              aria-label="查找词"
              @input="onFindInput"
              @keydown.enter.prevent="findNext($event.shiftKey ? -1 : 1)"
              @keydown.esc.prevent="closeFind"
            />
            <span class="paper-findbar__count" aria-live="polite">{{ findCountText }}</span>
            <button
              type="button"
              class="paper-findbar__btn"
              :disabled="findTotal === 0"
              title="上一处（Shift+Enter）"
              aria-label="上一处"
              @click="findNext(-1)"
            >
              ↑
            </button>
            <button
              type="button"
              class="paper-findbar__btn"
              :disabled="findTotal === 0"
              title="下一处（Enter）"
              aria-label="下一处"
              @click="findNext(1)"
            >
              ↓
            </button>
            <button
              type="button"
              class="paper-findbar__btn paper-findbar__btn--close"
              title="关闭（Esc）"
              aria-label="关闭查找"
              @click="closeFind"
            >
              ×
            </button>
          </div>
          <div class="paper-findbar__row">
            <input
              ref="replaceInputRef"
              v-model="findReplace"
              class="paper-findbar__input"
              type="text"
              placeholder="替换为…"
              aria-label="替换为"
              @keydown.enter.prevent="doReplace"
              @keydown.esc.prevent="closeFind"
            />
            <button
              type="button"
              class="paper-findbar__btn paper-findbar__btn--text"
              :disabled="findTotal === 0"
              title="替换当前这一处"
              @click="doReplace"
            >
              替换
            </button>
            <button
              type="button"
              class="paper-findbar__btn paper-findbar__btn--text"
              :disabled="findTotal === 0"
              title="替换全部（一次撤销即可回退）"
              @click="doReplaceAll"
            >
              全部替换
            </button>
          </div>
        </div>

        <div class="paper-columns">
          <!-- 章节树已搬到轴上（.section-outline）。这里只留编辑区。
               搬走的理由：它是目录，不是内容；留在正文左边会把 526px 的编辑区
               再压掉 168px，而它自己 90% 的时间只是被看一眼。 -->
          <div class="section-editor">
            <!-- 白纸（W2-1）：原来是「灰底上没有边界的一块」，正文还被 36em 限在 486px。
                 现在是一张纸：白底 + 细边 + 轻影，宽度由纸定（760），版心跟着变宽。 -->
            <div class="section-editor__sheet">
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
                  content="看这一章改过哪几版，逐字对比，可回滚"
                  placement="top"
                >
                  <!-- 不显示条数：条数要拉一次列表才知道，为它多发一个请求不值。
                       原来的「历史 3」那个数字在服务端化之后没有可靠来源（每章上限 20），
                       与其显示一个可能过期的数字，不如只给入口。 -->
                  <el-button size="small" :disabled="!activeSection" @click="historyOpen = true">
                    历史
                  </el-button>
                </el-tooltip>
                <!-- 保存状态（B1）已搬到页面底部状态栏（W2-1，2026-12-19）：
                     Word 式布局 —— 底栏放「字数 / 目标进度 / 保存状态」。
                     这里只留「保存」这个动作。 -->
                <el-button
                  size="small"
                  v-if="!isReferencesSection"
                  :loading="saving"
                  :disabled="!editorDirty"
                  title="保存当前章（Ctrl+S）"
                  @click="onSaveClick"
                >
                  保存
                </el-button>
              </div>
            </div>

            <!-- 参考文献章是只读的：不是把 textarea 禁用，而是根本不渲染它 -->
            <div v-if="isReferencesSection" class="section-editor__readonly">
              参考文献由「引用池」自动生成并编号，不能直接编辑。请用下方面板添加 / 移除文献。
            </div>

            <!-- A6：正文是"代写"疑心最重的地方（问卷：写正文卡住 66.7%，
               但「帮你写论文初稿」只有 25.0%）。这句话贴着「生成这一章」放，
               说清它读的是你的引用池、补的是表达。参考文献章不渲染。 -->
            <MaterialBasis v-if="!isReferencesSection" kind="paper" />

            <!-- 单章生成提示（B4-25）：从实验页带过来的取材说明。
                 放在编辑器上方而不是生成后提示里 —— 它是**生成前**的输入，
                 用户要先看到（并有机会改）才点「生成这一章」。
                 用可编辑输入框而不是一段说明文字：它是模型的输入参数，
                 不改就只能生成完再手删，多一轮生成。 -->
            <div v-if="sectionInstruction" class="gen-brief">
              <span class="gen-brief__label">取材自实验</span>
              <el-input
                v-model="sectionInstruction"
                size="small"
                class="gen-brief__input"
                placeholder="这一章要围绕什么写（可改，可清空）"
              />
              <el-button link size="small" @click="clearSectionInstruction">
                不用了
              </el-button>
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
                  <!-- 引用样式（A2）。选项由后端给：加样式只改后端一处，
                       前端硬编码会出现「后端支持但界面没有」。 -->
                  <el-select
                    :model-value="citationStyle"
                    class="citation-panel__style"
                    size="small"
                    :disabled="citationPool.length === 0 || citationBusy"
                    title="换参考文献格式（只改参考文献章，正文编号不动）"
                    @update:model-value="changeCitationStyle"
                  >
                    <el-option
                      v-for="opt in citationStyles"
                      :key="opt.value"
                      :label="opt.label"
                      :value="opt.value"
                    />
                  </el-select>
                  <el-button
                    link
                    size="small"
                    :disabled="citationPool.length === 0"
                    @click="openAudit"
                  >
                    引用体检
                  </el-button>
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
            <!-- 富文本编辑器（B4-11）：标题/加粗/列表/引用块 + 撤销重做。
                 替换掉原来的 `el-input type="textarea"` —— textarea 只能输纯文本，
                 而论文正文必须有层级。存储格式同时兼容两种形态（见 utils/richText）。 -->
            <RichTextEditor
              v-else
              ref="editorRef"
              v-model="editorContent"
              class="section-editor__input"
              :min-height="480"
              placeholder="这一章还没有内容。点「生成这一章」会按你的引用池起一段草稿，也可以直接手写。"
              :aria-label="`${activeSection?.title ?? '本章'}正文编辑器`"
              @change="onEditorInput"
              @mention="onMention"
              @mention-query="onMentionQuery"
              @mention-move="onMentionMove"
              @mention-confirm="onMentionConfirm"
              @mention-close="onMentionClose"
              @citation-click="onCitationClick"
              @insert-figure="openFigurePicker"
              @open-math="openMathDialog"
              @insert-xref="openXrefPicker"
              @xref-click="jumpToXref"
              :hide-toolbar="true"
              @format-state="onEditorFormat"
              :find-query="findQuery"
              :find-current="findCurrent"
              @find-result="onFindResult"
            />
            </div>
          </div>

          <!-- 预览分屏（B4-10）：与编辑区并排，跟随编辑区实时更新。
               放在 `paper-columns` 里而不是页面上另开一块 —— 它们共用同一条
               垂直基准（两栏顶部对齐），否则读起来像两个无关的区域。
               宽度由组件自己管（可拖），这里不给 flex 比例。 -->
          <PaperSplitPreview
            v-if="splitOpen && current"
            :draft="current"
            :sections="sections"
            :active-section-id="activeSectionId"
            :editor-content="editorContent"
            :template="splitTemplate"
            @close="splitOpen = false"
          />
        </div>

        <!-- 底部状态栏（W2-1，2026-12-19）：Word 式 —— 字数 / 目标进度 / 保存状态。
             原来这三样散在三处（页头里字数、页头下进度条、章节工具栏里保存状态），
             眼睛要在屏幕上扫三个位置。现在一律压到底部一行。 -->
        <footer class="paper-statusbar" aria-label="写作状态">
          <span class="paper-statusbar__item">
            {{ activeSection?.title ?? "未选章节" }}
            <template v-if="activeSection">· 本章 {{ withThousands(sectionCharCount(activeSection)) }} 字</template>
          </span>
          <span class="paper-statusbar__sep" aria-hidden="true">·</span>
          <button
            type="button"
            class="paper-statusbar__item paper-statusbar__chars"
            title="点一下设定目标字数"
            @click="openTargetDialog"
          >
            全文 <strong>{{ withThousands(totalChars) }}</strong> 字<template v-if="targetInfo !== null">
              / 目标 {{ withThousands(current.target_words ?? 0) }} 字</template>
          </button>
          <template v-if="targetInfo !== null">
            <span
              class="paper-statusbar__bar"
              role="progressbar"
              :aria-valuenow="targetInfo.percent"
              aria-valuemin="0"
              aria-valuemax="100"
            >
              <span
                class="paper-statusbar__fill"
                :class="{ 'is-reached': targetInfo.reached }"
                :style="{ width: `${Math.round(targetInfo.ratio * 100)}%` }"
              />
            </span>
            <span class="paper-statusbar__item paper-statusbar__pct">
              {{ targetInfo.percent }}%<template v-if="targetInfo.reached">（超出 {{ withThousands(targetInfo.over) }} 字）</template><template v-else>（还差 {{ withThousands(targetInfo.remaining) }} 字）</template>
            </span>
          </template>
          <span class="paper-statusbar__spacer" />
          <span v-if="stats !== null" class="paper-statusbar__item paper-statusbar__today">
            今日
            <strong :class="{ 'is-negative': stats.today_delta < 0 }">
              {{ stats.today_delta >= 0 ? "+" : "" }}{{ withThousands(stats.today_delta) }}
            </strong>
            字<template v-if="stats.streak_days > 1"> · 连续 {{ stats.streak_days }} 天</template>
          </span>
          <!-- 保存状态（B1）：常驻（不只在未保存时出现）—— 用户随时要能确认「刚才那段存了没有」 -->
          <span
            v-if="saveStateLabel !== ''"
            class="paper-statusbar__item save-state"
            :class="`save-state--${saveState}`"
            :title="saveError ?? 'Ctrl+S 可立即保存'"
          >
            {{ saveStateLabel }}
          </span>
          <el-button
            v-if="saveState === 'error'"
            link
            type="danger"
            size="small"
            :loading="saving"
            @click="onSaveClick"
          >
            重试
          </el-button>
        </footer>
        </template>

        <!-- 大纲（B3）：一张表回答「哪章空了、哪章还没定稿、改动都落在哪」。
             不是章节列表的放大版 —— 章节列表在轴里是导航（点一下就跳），
             这里是对照（一眼看全篇的完成度）。两者共用 `sectionStats`，
             同一章在两处的字数必然一致。 -->
        <div v-else class="paper-outline">
          <div class="paper-outline__summary">
            <span><strong>{{ outlineSummary.chars }}</strong> 字正文</span>
            <span class="paper-outline__sep">·</span>
            <span>
              <strong>{{ outlineSummary.done }}</strong> / {{ outlineSummary.counted }} 章已定稿
            </span>
            <span class="paper-outline__sep">·</span>
            <span><strong>{{ outlineSummary.cites }}</strong> 处引用标记</span>
          </div>

          <el-table
            :data="sections"
            class="paper-outline__table"
            size="small"
            @row-click="(row: unknown) => openSectionFromOutline((row as PaperSection).id)"
          >
            <el-table-column label="章节" min-width="260">
              <template #default="{ row }">
                <span class="paper-outline__title">{{ (row as PaperSection).title }}</span>
                <span v-if="(row as PaperSection).id === activeSectionId" class="paper-outline__current">
                  正在编辑
                </span>
              </template>
            </el-table-column>
            <el-table-column label="字数" width="96" align="right">
              <template #default="{ row }">
                <span class="paper-outline__num">{{ sectionStat(row as PaperSection).chars }}</span>
              </template>
            </el-table-column>
            <el-table-column label="引用" width="80" align="right">
              <template #default="{ row }">
                <span class="paper-outline__num">{{ sectionStat(row as PaperSection).cites }}</span>
              </template>
            </el-table-column>
            <el-table-column label="最后修改" width="160">
              <template #default="{ row }">
                <span class="paper-outline__time">{{ formatDateTime((row as PaperSection).updated_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="130">
              <template #default="{ row }">
                <span
                  v-if="(row as PaperSection).section_kind === 'references'"
                  class="paper-outline__auto"
                  title="由引用池自动生成，不需要标记完成"
                >
                  自动生成
                </span>
                <el-button
                  v-else
                  link
                  size="small"
                  class="paper-outline__status"
                  :class="`is-${sectionStat(row as PaperSection).status}`"
                  :loading="completingId === row.id"
                  :title="
                    sectionStat(row as PaperSection).status === 'complete'
                      ? '点击退回「草稿」'
                      : '点击标记「已定稿」'
                  "
                  @click.stop="toggleSectionComplete(row as PaperSection)"
                >
                  {{ SECTION_STATUS_LABELS[sectionStat(row as PaperSection).status] }}
                </el-button>
              </template>
            </el-table-column>
          </el-table>

          <p v-if="hasLegacyCitations" class="paper-outline__hint">
            引用数只统计已绑定的引用标记。本稿里还有纯文本形式的 [n]（A1 之前写入），
            那部分不计入 —— 在正文里重新插入一次引用即可绑定。
          </p>
          <p class="paper-outline__hint">
            「完成」只能由你标记：内容写满却还在改、和写完了不再动，系统分不出来。
          </p>
        </div>
      </div>
    </section>
    </div>
    </div>

    <!-- 主流程第 7 步：论文写完去投稿（B5-36）。
         ## 为什么带 `draft` 而不只是标题
         投稿记录与论文草稿的关联字段是 `paper_draft_id`。只带标题的话，
         投稿页只能靠标题字符串去猜是哪篇 —— 而用户改过标题、或两篇论文
         标题很像时就会关联错，且错了看不出来。

         带 id 之后，投稿页直接把它写进 `paper_draft_id`，
         「这条投稿投的是哪篇稿子」是确定的。 -->
    <FlowNext
      step="投稿监测"
      :hint="
        current
          ? `把「${current.title.slice(0, 22)}」带到投稿页登记（自动关联这篇草稿）`
          : '先在左侧选或新建一篇论文，也可以直接去投稿页手动登记'
      "
      to="/submissions"
      :query="current ? { draft: current.id, title: current.title } : undefined"
    />

    <!-- 章节版本历史（B4-8）：时间轴 + 逐字对比 + 回滚。
         替换掉原来的「本机 3 条并排快照」—— 那套换台电脑就没了，
         而且只能并排看、不能 diff。 -->
    <!-- 公式（B4-16b）：源码输入 + 实时预览 -->
    <el-dialog v-model="mathOpen" title="插入公式" width="560px">
      <div class="math-form">
        <div class="math-form__mode">
          <el-radio-group v-model="mathDisplay" size="small">
            <el-radio-button :value="false">行内</el-radio-button>
            <el-radio-button :value="true">独立（占一段、带编号）</el-radio-button>
          </el-radio-group>
          <span class="math-form__hint">
            {{
              mathDisplay
                ? "预览里居中并自动编号 (1)(2)，末尾会带上一个 {#label} 用于交叉引用"
                : "随文字排列，如 $\\alpha+\\beta$"
            }}
          </span>
        </div>

        <el-input
          v-model="mathSource"
          type="textarea"
          :rows="4"
          class="math-form__input"
          placeholder="写 LaTeX 源码，例如：\frac{\partial L}{\partial w} = \sum_{i=1}^{n} x_i"
          aria-label="公式的 LaTeX 源码"
        />

        <div class="math-form__preview">
          <span class="math-form__label">预览</span>
          <!-- 空 input 时给一句引导，而不是一块空白 -->
          <p v-if="mathSource.trim() === ''" class="math-form__tip">
            在上面写公式，这里会立刻显示渲染结果
          </p>
          <p v-else-if="!mathReady" class="math-form__tip">正在加载公式渲染器…</p>
          <!-- ⚠️ 不要借用 `paper-split__body` 来蹭预览的样式。
               它会让「同一个类名在页面里出现两处、语义不同」：对话框关了
               （`el-dialog` 不销毁 DOM）之后那个 body 还在，按类名统计
               `.katex` 就会多数一个 —— 验收脚本踩过。公式排版本来就是
               KaTeX 自带的（`.katex-display` 自己居中），不需要借。 -->
          <div v-else class="math-form__render" v-html="mathPreviewHtml" />
          <p v-if="mathHasError" class="math-form__error">
            这个公式有语法错误：红字部分就是 KaTeX 读不懂的位置，改掉即可
          </p>
        </div>
      </div>
      <template #footer>
        <el-button @click="mathOpen = false">取消</el-button>
        <el-button type="primary" :loading="mathInserting" @click="confirmMath">插入</el-button>
      </template>
    </el-dialog>

    <!-- 目标字数（B4）。空输入 = 取消目标（传 null）—— 传 0 会被后端 422，
         而「目标 0 字」在界面上是恒满的进度条，没有意义。 -->
    <el-dialog v-model="targetDialogOpen" title="设定目标字数" width="420px" append-to-body>
      <p class="target-dialog__hint">
        只算正文，不含参考文献（那部分由引用池生成，不是你写的）。
        清空输入框表示取消目标，进度条会隐藏。
      </p>
      <el-input
        v-model="targetDraft"
        placeholder="例如 15000"
        inputmode="numeric"
        clearable
        @keyup.enter="saveTargetWords"
      >
        <template #append>字</template>
      </el-input>
      <template #footer>
        <el-button @click="targetDialogOpen = false">取消</el-button>
        <el-button type="primary" @click="saveTargetWords">保存</el-button>
      </template>
    </el-dialog>

    <!-- 插图（B4-16a）：从图库选一张 -->
    <FigureLibraryPicker
      v-model="figurePickOpen"
      :max="1"
      @confirm="onFigurePicked"
    />

    <PaperTemplatePicker
      v-model="templateOpen"
      :current="current?.template_key ?? ''"
      :saving="templateSaving"
      @pick="pickTemplate"
    />

    <PaperSectionHistory
      v-model="historyOpen"
      :section="activeSection"
      :editor-content="editorContent"
      @restored="onSectionRestored"
    />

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

    <!-- 交叉引用（A5）：列出本文的图 / 表 / 公式，按标题认，不按 id 敲。
         `append-to-body` 必须加：这个 dialog 在 `paper-columns` 的
         滚动容器里，不加会被祖先的 `overflow` 裁掉下半截。 -->
    <el-dialog v-model="xrefOpen" title="引用图表" width="560px" append-to-body>
      <div class="pick-bar">
        <el-input v-model="xrefKeyword" placeholder="按图表标题 / 章名筛选" clearable />
      </div>
      <p class="pick-hint">
        号是按下标顺序自动算的，正文里显示成「图 3」「表 2」「式 (5)」。
        在前面插了新图之后，点「重排图号」会把它们一起更新。
      </p>
      <div class="pick-list xref-list">
        <p v-if="xrefVisible.length === 0" class="pick-empty">
          没有匹配的图表。换个关键词，或先插图 / 插表。
        </p>
        <button
          v-for="target in xrefVisible"
          :key="`${target.kind}:${target.id}`"
          type="button"
          class="xref-item"
          @click="insertXref(target)"
        >
          <span class="xref-item__label">{{ xrefTargetLabel(target) }}</span>
          <span v-if="target.sectionTitle" class="xref-item__section">
            {{ target.sectionTitle }}
          </span>
        </button>
      </div>
      <template #footer>
        <el-button @click="xrefOpen = false">关闭</el-button>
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

    <!-- `@` 插入引用（B4-12）。
         teleport 到 body：编辑器在可滚动的栏里，浮层留在原地会被裁掉一半
         （`overflow` 会裁掉子元素的溢出，无论 z-index 多高）。 -->
    <Teleport to="body">
      <div
        v-if="mentionOpen"
        class="mention-pop"
        :style="mentionStyle"
        role="dialog"
        aria-label="插入引用"
      >
        <!-- 关键词条（A3）：**不是输入框**。
             关键词就是正文里 `[@` 后面那几个字，焦点一直在正文里 ——
             这里只是把它回显出来，让用户知道「系统在按这几个字找」。
             做成 input 会诱使人点进来打字，而一旦点进来焦点就离开了正文，
             `[@` 会话也就断了。 -->
        <div class="mention-pop__head">
          <span class="mention-pop__query">
            <template v-if="mentionKeyword.trim() !== ''">
              找「{{ mentionKeyword }}」
            </template>
            <template v-else>引用池全部</template>
          </span>
          <span v-if="mentionLoading" class="mention-pop__loading">搜索中…</span>
          <span v-else class="mention-pop__keys">↑↓ 选择 · Enter 插入 · Esc 取消</span>
        </div>
        <ul v-if="mentionCandidates.length > 0" class="mention-pop__list">
          <li
            v-for="(item, index) in mentionCandidates"
            :key="item.documentId"
            class="mention-item"
            :class="{ 'is-active': index === mentionActive }"
            @mousedown.prevent="pickMention(item)"
            @mouseenter="mentionActive = index"
          >
            <span
              class="mention-item__num"
              :class="{ 'mention-item__num--new': item.index === null }"
            >
              {{ item.index === null ? "+" : `[${item.index}]` }}
            </span>
            <span class="mention-item__label">{{ item.label }}</span>
          </li>
        </ul>
        <p v-else class="mention-pop__empty">
          {{ mentionLoading ? "正在搜索…" : mentionKeyword.trim() === "" ? "引用池还是空的，输入关键词从文献库搜" : "没有匹配的文献" }}
        </p>
      </div>
    </Teleport>

    <!-- 引用体检（A4）。
         用弹窗而不是侧栏：它是「提交前检查一遍」的一次性动作，不是常驻面板。
         宽度给到 720 —— 悬空项要显示「前 40 字 + [n] + 后 40 字」的上下文，
         窄了会折成四五行使每一条都读不下去。 -->
    <el-dialog
      v-model="auditOpen"
      title="引用体检"
      width="720px"
      :close-on-click-modal="true"
    >
      <div v-if="auditLoading" class="audit-loading">
        <el-skeleton :rows="3" animated />
      </div>
      <div v-else-if="auditResult" class="audit">
        <div class="audit__summary">
          <span>正文引用 <strong>{{ auditResult.total_marks }}</strong> 处</span>
          <span class="audit__sep" aria-hidden="true">·</span>
          <span>参考文献 <strong>{{ auditResult.total_pool }}</strong> 条</span>
        </div>

        <p v-if="auditResult.warnings.length === 0" class="audit__clean">
          引用与参考文献一一对应，没有发现问题。
        </p>

        <!-- 悬空：正文引了但池里没有。**不给自动修** ——
             [5] 该指向哪篇只有作者知道，猜一个等于把别人的论文标错。 -->
        <section v-if="auditResult.dangling.length > 0" class="audit__block">
          <h3 class="audit__title">
            悬空引用
            <span class="audit__count audit__count--bad">{{ auditResult.dangling.length }}</span>
          </h3>
          <p class="audit__hint">
            正文引用了这些编号，但参考文献表里没有对应条目。投稿前必须逐条修好，或把标记删掉。
          </p>
          <ul class="audit__list">
            <li v-for="item in auditResult.dangling" :key="item.index" class="audit__item">
              <div class="audit__item-head">
                <span class="audit__badge">[{{ item.index }}]</span>
                <span class="audit__where">{{ item.section_title }}</span>
                <el-button link type="primary" size="small" @click="jumpToDangling(item.section_id)">
                  去这一章
                </el-button>
              </div>
              <p class="audit__context">{{ item.context }}</p>
            </li>
          </ul>
        </section>

        <!-- 孤儿：池里有但正文没引。也不自动删 ——
             可能是「先攒参考文献、正文还没写到」，删了要重加一遍。 -->
        <section v-if="auditResult.orphans.length > 0" class="audit__block">
          <h3 class="audit__title">
            未被正文引用
            <span class="audit__count">{{ auditResult.orphans.length }}</span>
          </h3>
          <p class="audit__hint">
            这些文献列在参考文献表里，但正文从未引用过。多数期刊要求至少引用一次。
          </p>
          <ul class="audit__list">
            <li v-for="item in auditResult.orphans" :key="item.document_id" class="audit__item">
              <div class="audit__item-head">
                <span class="audit__badge">[{{ item.index }}]</span>
                <span v-if="!item.has_meta" class="audit__legacy" title="本次升级前加入的文献，只保留旧格式文本">
                  旧格式
                </span>
              </div>
              <p class="audit__context">{{ item.formatted }}</p>
            </li>
          </ul>
        </section>
      </div>
      <template #footer>
        <el-button @click="auditOpen = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 引用卡片（A1）：点正文里的 `[n]` 弹出。
         同样 teleport 到 body —— 编辑器所在栏是 `overflow` 容器，留在原地会被裁。
         点遮罩关闭：卡片是「查看用」的，不该逼用户找关闭按钮。 -->
    <Teleport to="body">
      <div v-if="citationCard" class="cite-card-mask" @click="closeCitationCard" />
      <div
        v-if="citationCard"
        class="cite-card"
        :style="citationCardStyle"
        role="dialog"
        aria-label="引用详情"
      >
        <template v-if="citationCardItem">
          <p class="cite-card__label">这条引用指向</p>
          <p class="cite-card__text">{{ citationCardItem.formatted }}</p>
          <p class="cite-card__key">{{ citationCardItem.cite_key }}</p>
        </template>
        <template v-else>
          <p class="cite-card__label">未解析</p>
          <p class="cite-card__text cite-card__text--warn">
            这条引用的文献不在引用池里。可能是手动输入的编号，或加入引用的文献后来被移出了池。
          </p>
        </template>
        <div class="cite-card__actions">
          <el-button
            v-if="citationCardItem"
            size="small"
            @click="openCitationSource"
          >
            打开原文
          </el-button>
          <el-button
            v-if="citationCard.pos !== null"
            size="small"
            @click="removeCitationMark"
          >
            从正文移除
          </el-button>
          <el-button size="small" text @click="closeCitationCard">关闭</el-button>
        </div>
      </div>
    </Teleport>
</template>

<style scoped src="./paper-view.css"></style>

<style>
/* `@` 引用浮层的样式（B4-12）。
   非 scoped：浮层被 teleport 到 body，scoped 的 `[data-v]` 跟不过去 ——
   同一个坑在 `GlobalSearchPalette` 与 `DuplicateScanDialog` 里踩过。
   选择器全部以 `.mention-` 开头，不会波及别处。 */
.mention-pop {
  position: fixed;
  z-index: var(--z-popover);
  display: flex;
  flex-direction: column;
  max-height: 300px;
  border: 1px solid var(--rule);
  border-radius: var(--r-card);
  background: var(--paper-0);
  box-shadow: var(--shadow-paper);
  overflow: hidden;
}

.mention-pop__head {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  border-bottom: 1px solid var(--rule);
}

/* 关键词条（A3）：只读回显，不是输入框。
   用等宽字体 + 浅底，让它读起来像「当前搜索条件」而不是「可以打字的地方」。 */
.mention-pop__query {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  padding: 0 6px;
  border-radius: 3px;
  background: var(--paper-2);
  color: var(--ink-900);
  font-size: var(--fs-label);
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 键位提示：放在右侧，比放进 placeholder 好 ——
   placeholder 会被输入内容顶掉，而这条提示要一直在。 */
.mention-pop__keys {
  flex: 0 0 auto;
  color: var(--ink-400);
  font-size: var(--fs-micro);
  white-space: nowrap;
}

.mention-pop__input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--ink-900);
  font-family: var(--ff-sans);
  font-size: var(--fs-label);
}

.mention-pop__input::placeholder {
  color: var(--ink-400);
}

.mention-pop__loading {
  flex: 0 0 auto;
  color: var(--ink-400);
  font-size: var(--fs-micro);
}

.mention-pop__list {
  margin: 0;
  padding: var(--sp-1) 0;
  list-style: none;
  overflow-y: auto;
}

.mention-item {
  display: flex;
  align-items: flex-start;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  cursor: pointer;
}

.mention-item.is-active {
  background: var(--hover-wash);
}

.mention-item__num {
  flex: 0 0 auto;
  min-width: 26px;
  color: var(--ink-600);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
  text-align: right;
}

/* 未入池的文献用「+」而不是「[n]」：它还没有编号，显示一个编号会让人
   以为插入后就是那个号 —— 实际上会重新分配 */
.mention-item__num--new {
  color: var(--seal);
  font-size: var(--fs-label);
}

/* 两行而不是单行截断：GB/T 7714 条目的开头是作者名，单行截断会把**题名**
   正好切掉 —— 而题名才是用户认出「是哪篇」的依据，作者只是辅助 */
.mention-item__label {
  flex: 1;
  min-width: 0;
  display: -webkit-box;
  overflow: hidden;
  color: var(--ink-900);
  font-size: var(--fs-label);
  line-height: var(--lh-sans);
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.mention-pop__empty {
  margin: 0;
  padding: var(--sp-4) var(--sp-3);
  color: var(--ink-400);
  font-size: var(--fs-label);
  text-align: center;
}

/* ---------- 引用卡片（A1） ----------
   非 scoped：卡片被 teleport 到 body。理由同 `.mention-pop`。
   选择器全部以 `.cite-card` 开头，不会波及别处。 */

/* 遮罩用透明层接点击，不用半透明黑底：卡片是「顺手看一眼」，
   压暗整页会打断写作节奏（对照 `DuplicateScanDialog` 那种需要专注的弹窗）。 */
.cite-card-mask {
  position: fixed;
  inset: 0;
  z-index: var(--z-popover-mask);
}

.cite-card {
  position: fixed;
  z-index: var(--z-popover);
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-3);
  border: 1px solid var(--rule);
  border-radius: var(--r-card);
  background: var(--paper-0);
  box-shadow: var(--shadow-pop);
}

.cite-card__label {
  margin: 0;
  color: var(--ink-400);
  font-size: var(--fs-micro);
  letter-spacing: 0.04em;
}

.cite-card__text {
  margin: 0;
  color: var(--ink-900);
  font-size: var(--fs-label);
  line-height: 1.6;
  /* 参考文献条目本身很长，超过 6 行就滚动 —— 卡片不该长到盖住半个屏幕 */
  max-height: 132px;
  overflow-y: auto;
}

.cite-card__text--warn {
  color: var(--ink-600);
}

.cite-card__key {
  margin: 0;
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.cite-card__actions {
  display: flex;
  gap: var(--sp-2);
  padding-top: var(--sp-2);
  border-top: 1px solid var(--rule);
}
</style>
