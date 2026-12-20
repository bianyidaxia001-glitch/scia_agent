<script setup lang="ts">
/**
 * 科研选题页（菜单 #1）：对话式输入研究方向，生成 3 个带来源标注的选题方案。
 *
 * ## 2026-12-20（好用化 批次 3 / I3-1）：为什么改成对话式
 *
 * 原来的首屏是「两张表单 + 一个按钮」：方向框、文献下拉、生成按钮竖着排下来，
 * 方案列表在下面。能用，但不像用户每天在用的 ChatGPT / DeepSeek ——
 * 后两者已经教会了用户「上面说话、下面出结果、左边翻历史」。
 *
 * 现在：
 * - **左主栏**：大输入框（Ctrl+Enter 提交）+ 示例 chips（点一下直接生成）
 *   → 你问的一句（右对齐气泡）→ 选题方案（左对齐，PlanCard 原样复用）；
 * - **右栏**：最近选题（学科筛选 + 历史批次列表，点一条就回看；每条可删）。
 *
 * 功能一个没少：选参考文献、上传论文、学科筛选、删批次、带入研究方案、
 * 免责声明常驻、页头读数（批次数 / 可选文献数）。
 */

import { computed, onMounted, ref } from "vue";
import { useActions } from "@/composables/useCommandRegistry";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";

import { apiListDocuments, apiUploadDocument } from "@/api/library";
import { ApiRequestError } from "@/api/http";
import {
  apiPlanTopics,
  apiDeleteTopicBatch,
  apiTopicHistory,
  type TopicPlanBatch,
  type TopicPlanItem,
} from "@/api/topics";
import FlowNext from "@/components/FlowNext.vue";
import WorkTrace from "@/components/WorkTrace.vue";
import PlanCard from "@/components/PlanCard.vue";
import StatLine, { type StatItem } from "@/components/StatLine.vue";
import type { DocumentItem, ImportResult } from "@/types/api";
import PageShell from "@/components/PageShell.vue";
import { useSubjects } from "@/composables/useSubjects";
import {
  TOPIC_EXAMPLES,
  canSubmit,
  isSubmitShortcut,
  type TopicExample,
} from "@/utils/topicComposer";
import { shortBatchId } from "@/utils/topic-plan";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "topic.generate",
    title: "生成选题方案",
    group: "选题",
    keywords: ["生成", "选题"],
    hint: "输入方向，从文献库生成带依据的选题",
    run: () => { handleGenerate(); },
  },
]);

/** 后端在响应里也会带同样的文案；这里做兜底，保证生成前也能看到。 */
const DEFAULT_DISCLAIMER = "政策与市场信息为模型推演，需人工核实";

const route = useRoute();
const router = useRouter();

/**
 * 用一条方案的主题去生成综述（B4-26）。
 *
 * ## 为什么主题取 `plan.title` 而不是 `direction`（页面上的研究方向）
 *
 * 研究方向是宽泛的（「激光增材制造」），方案标题才是可检索的具体主题
 * （「激光功率对 SLM 致密度的影响机制」）。综述要的是后者 —— 用前者
 * 检索出来的文献跨度太大，写出来是一篇泛泛的领域介绍。
 *
 * ## 为什么这里再判一次空
 *
 * 卡片 emit 的已经是清洗后的主题，直接用就行。但**组件事件参数在模板里
 * 没有类型保障**：改成 `emit("use-for-review")` 不传值、或传错顺序时，
 * 这里会拿到 `undefined` 并把 `?topic=undefined` 静默塞进地址栏 ——
 * 综述页收到字面量 "undefined" 当主题，检索为空且不报错。
 * 多一行的代价换一个不会静默出错的入口。
 */
function usePlanForReview(topic: string): void {
  const cleaned = (topic ?? "").trim();
  if (cleaned === "") {
    // 兜底：卡片已禁用按钮，正常走不到这里。留一句提示防「点了没反应」
    ElMessage.warning("这条方案没有标题，无法作为综述主题");
    return;
  }
  void router.push({ path: "/reviews", query: { topic: cleaned } });
}

const direction = ref("");
/** 从上游带过来的方向（检索命中 / IDR 创新点）。非空时历史批次不许覆盖方向框。 */
const incomingDirection = ref("");
/** 从 IDR 跳回来时那条创新点标题，用于页头说明来由 */
const fromIdea = ref("");
const selectedDocIds = ref<string[]>([]);
const loading = ref(false);
const error = ref("");
const plans = ref<TopicPlanItem[]>([]);
const disclaimer = ref("");
const batchId = ref<string | null>(null);

/* ---------------- 对话气泡的两句话 ----------------
 * `pendingDirection`：正在生成的那一问（loading 时显示，失败/成功都清掉）；
 * `askedDirection`：当前结果对应的那一问（生成成功或从历史回看时写入）。
 * 分开存是因为 loading 期间 `direction` 可能被用户又改了 —— 气泡要显示
 * 「你刚才问的那句」，不是输入框里现在的字。
 */
const pendingDirection = ref("");
const askedDirection = ref("");
/** 输入法是否正在组合（拼音未上屏）。与 `event.isComposing` 一起交给 isSubmitShortcut。 */
const composing = ref(false);

/** 按钮禁用与 Ctrl+Enter 共用这一个判断（见 utils/topicComposer.canSubmit）。 */
const submitReady = computed(() => canSubmit(direction.value, loading.value || uploading.value));

/**
 * 大输入框按键：Ctrl+Enter（macOS Cmd+Enter）提交，Enter 照常换行。
 * 输入法组合中的回车是在选词，必须放过去（否则打拼音一按回车就提交半句话）。
 */
function onComposerKeydown(event: KeyboardEvent): void {
  const submit = isSubmitShortcut({
    key: event.key,
    ctrlKey: event.ctrlKey,
    metaKey: event.metaKey,
    isComposing: composing.value || event.isComposing,
    keyCode: event.keyCode,
  });
  if (!submit) return;
  event.preventDefault();
  void handleGenerate();
}

/**
 * 用一条方案的主题去研究方案页生成 IDR（I3-2 · 2026-12-20）。
 *
 * 比「下一步 研究方案」带过去的方向更具体：方向是用户输入的宽泛词（「数字金融与融资约束」），
 * 方案标题才是可做的题目（「数字金融赋能中小企业融资与合规协同机制研究」）。
 * 只跳转 + 带 `?direction=`，不自动生成（方案页读该参数预填研究方向，等用户点生成）。
 */
function usePlanForPlan(topic: string): void {
  const cleaned = (topic ?? "").trim();
  if (cleaned === "") {
    ElMessage.warning("这条方案没有标题，无法作为研究方向");
    return;
  }
  void router.push({ path: "/ideas", query: { direction: cleaned.slice(0, 60) } });
}

/** 点示例 chip：把完整方向填进输入框并**直接提交**（ChatGPT 建议词的行为）。 */
function useExample(example: TopicExample): void {
  if (loading.value || uploading.value) return;
  direction.value = example.direction;
  void handleGenerate();
}

/* ---------------- 历史批次（右栏） ----------------
 * 方案生成后是落库的，但以前只有 POST 一个出口，刷新就看不见了。
 * 现在挂载时把最近几十批读回来，「刷新页面不会丢」这句话才成立。
 * 保留多批而不是只留最新一批：用户「换一批」之后常常想翻回上一批对比。
 */
const history = ref<TopicPlanBatch[]>([]);
const historyLoading = ref(false);
/** 历史累计批次数（**不受 `limit` 影响**，由后端直接给）。 */
const totalBatches = ref<number | null>(null);
/** 文献库里的文献总数（`page.total`，不是本页拿到的前 100 条）。 */
const docTotal = ref<number | null>(null);
/** 当前正在看的是历史里的哪一批；正在生成新方案时为 null。 */
const viewingBatchId = ref<string | null>(null);
/* 学科筛选。
   2026-11-16 加。依据：`_决策_1115会议.md` D-02 原文
   「**必须配套**：文献库、选题、图谱都要有学科筛选，演示时能一键只看金融」。
   2026-12-09（B9-10）：**不再自己维护一份**，与文献库共用 `useSubjects`
   （模块级缓存，同一次会话只请求一次）。 */
const { subjects: SUBJECTS, ensureLoaded: ensureSubjects } = useSubjects();
const subject = ref<string>("");

/**
 * 页头一行读数（L3-2 收尾，2026-12-12）。
 *
 * ① 批次 `19` —— 累计生成过多少批。取 `total_batches` 而不是
 *    `history.length`：后者是**本页请求的那几十条**，用它会稳稳地说成 30。
 * ② 可选文献 `202` —— 取 `page.total` 而不是 `documents.length`：
 *    同理，后者被 `page_size: 100` 截断。这个数回答的是「我手上能作为依据的
 *    材料有多少」，正是这页说的「从文献库生成带依据的选题方案」。
 *
 * 都没加载出来时整行不显示（`null` 渲染成 `—`，但只在至少一项有时才显示）：
 * 显示 `0 批` 会让人以为历史被清空了。
 */
const headerStats = computed<StatItem[]>(() => {
  const items: StatItem[] = [];
  if (totalBatches.value !== null) {
    items.push({
      value: totalBatches.value,
      label: "批方案",
      hint: "历史累计生成批次数（不受本页显示条数限制）",
    });
  }
  if (docTotal.value !== null) {
    items.push({
      value: docTotal.value,
      label: "篇可选文献",
      hint: "文献库总数，勾选后方案会优先引用这些文献",
    });
  }
  return items;
});

/** 正在删除批次（按钮 loading，防重复点击）。 */
const deleting = ref(false);

/**
 * 删掉某一批方案（默认是当前正在看的那批；右栏每条的 × 传自己的 id）。
 *
 * ## 为什么要二次确认
 *
 * 删除不可逆（`topic_plans` 没有回收站）。而这一批可能已经被
 * 「选定 → 带入实验」引用过 —— 删了之后实验记录里的 `topic_plan_id` 变悬空。
 * 所以先问一句，并把「不可撤销」写在提示里。
 *
 * ## 为什么删完要重新 loadHistory
 *
 * 删的可能不是最新一批。如果只从本地 `history` 里剔除，`total_batches`
 * 会与实际不符（那个数由后端给）。重新拉一次最省事，也不会出现
 * 「页码错位」这类只有多批时才会暴露的问题。
 */
async function onDeleteBatch(targetId?: string): Promise<void> {
  const id = targetId ?? viewingBatchId.value ?? batchId.value;
  if (!id || deleting.value) return;

  try {
    await ElMessageBox.confirm(
      "删掉后再也找不回来。已带入实验的方案不受影响，但这里会空掉。",
      "删掉这批选题方案？",
      { confirmButtonText: "删掉", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return; // 用户取消
  }

  deleting.value = true;
  try {
    const res = await apiDeleteTopicBatch(id);
    ElMessage.success(`已删除 ${res.deleted} 条方案`);
    // 删的正是当前展示的那批 → 清空，loadHistory 会自动落到最新一批
    if (id === viewingBatchId.value || id === batchId.value) {
      plans.value = [];
      batchId.value = null;
      viewingBatchId.value = null;
      askedDirection.value = "";
    }
    await loadHistory();
  } catch (err) {
    // 不吞错误：用户点了删除就必须知道结果
    const msg = err instanceof Error ? err.message : String(err);
    ElMessage.error(`删除失败：${msg}`);
  } finally {
    deleting.value = false;
  }
}

async function loadHistory(): Promise<void> {
  historyLoading.value = true;
  try {
    const res = await apiTopicHistory({ limit: 30, subject: subject.value });
    history.value = res.batches;
    totalBatches.value = res.total_batches;
    // 只有页面上还没有方案时才自动填充，避免覆盖用户刚生成的结果。
    // keepDirection：本次是从上游带方向跳进来的（检索命中 / IDR 创新点），
    // 历史批次只负责填方案卡，不能把用户带来的方向覆盖成旧批次的方向。
    // 注意必须是 incomingDirection.value —— 写成 ref 本身永远是 truthy（对象），
    // 那样每次进页面方向框都会空着。
    if (res.batches.length > 0 && plans.value.length === 0 && !loading.value) {
      applyBatch(res.batches[0], Boolean(incomingDirection.value));
    }
  } catch {
    // 历史读不到不影响生成，静默降级——生成按钮仍然可用
    history.value = [];
  } finally {
    historyLoading.value = false;
  }
}

/** 把某一批方案显示到页面上（点右栏一条 / 挂载时自动落最新一批）。 */
function applyBatch(batch: TopicPlanBatch, keepDirection = false): void {
  plans.value = batch.plans;
  batchId.value = batch.batch_id;
  viewingBatchId.value = batch.batch_id;
  askedDirection.value = batch.direction;
  // keepDirection：从上游带方向跳过来时，别用历史批次里的旧方向把它覆盖掉。
  // 用户在右栏手动点一批时仍要跟着切换方向，所以默认 false。
  if (!keepDirection) {
    direction.value = batch.direction;
  }
}

/** 右栏点一条历史批次。 */
function onSelectBatch(id: string): void {
  const batch = history.value.find((b) => b.batch_id === id);
  if (batch) {
    applyBatch(batch);
  }
}

/**
 * 学科筛选变了：清掉当前展示，让 loadHistory 自动落到该学科最新一批
 * （该学科没有历史时留空态引导，而不是继续显示另一个学科的方案）。
 */
function onSubjectChange(): void {
  plans.value = [];
  batchId.value = null;
  viewingBatchId.value = null;
  askedDirection.value = "";
  void loadHistory();
}

/** 批次时间显示成「11-14 17:32」，避免一长串 ISO 串占满一行。 */
function formatBatchTime(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** 可选文献列表。加载失败不影响主流程，只是选不了依据。 */
const documents = ref<DocumentItem[]>([]);
const docsLoading = ref(false);
const docsError = ref("");

/* ---------------- 直接上传论文（需求方原话「上传几个论文」） ----------------
 *
 * 原本只能先去文献库导入、再回来勾选，两步能走通但和需求方的描述对不上。
 * 现在选题页就能传，传完自动勾选——用户上传就是为了用它，不该让他再找一遍。
 */

const uploadInput = ref<HTMLInputElement | null>(null);
const uploading = ref(false);
const uploadNotice = ref("");

/** 后端只收 PDF / BibTeX；先在本地挡一次，省一次注定失败的往返。 */
const UPLOAD_EXTENSIONS = [".pdf", ".bib", ".bibtex", ".txt"];

function openUploadPicker(): void {
  uploadInput.value?.click();
}

async function onUploadChosen(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  // 清空以便同一个文件能再次选择（否则 change 不再触发）
  input.value = "";
  if (!file) return;

  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!UPLOAD_EXTENSIONS.includes(ext)) {
    uploadNotice.value = `只支持 PDF 或 BibTeX 文件，选的是「${ext || "无扩展名"}」`;
    return;
  }

  uploading.value = true;
  uploadNotice.value = "";
  try {
    const form = new FormData();
    form.append("file", file);
    const result = await apiUploadDocument(form);
    handleImportResult(result);
  } catch (e: unknown) {
    // 重复文献不报错（后端把重复放在 duplicates 里而不是抛异常），
    // 走到这里的都是真失败：格式不对、解析失败、网络问题
    uploadNotice.value =
      e instanceof ApiRequestError ? e.message : "上传失败，请稍后重试";
  } finally {
    uploading.value = false;
  }
}

/**
 * 处理导入结果：把新文献和（自己名下的）重复文献都勾上。
 *
 * 新文献直接 push 进列表头，不再重拉一次列表——后端返回的本来就是
 * 完整的 DocumentItem，重拉只是浪费一次请求。
 * 重复项里别人的文献不自动勾：那是别人名下的条目，用户上传同名文件
 * 多半是想传自己的，勾上反而容易把别人的成果当成自己的依据。
 */
function handleImportResult(result: ImportResult): void {
  const created = result.created ?? [];
  const ownDuplicates = (result.duplicates ?? []).filter((d) => d.is_owned_by_requester);

  for (const doc of created) {
    if (!documents.value.some((d) => d.id === doc.id)) {
      documents.value.unshift(doc);
    }
  }

  const toSelect = [
    ...created.map((d) => d.id),
    ...ownDuplicates.map((d) => d.id),
  ];
  for (const id of toSelect) {
    if (!selectedDocIds.value.includes(id)) {
      selectedDocIds.value.push(id);
    }
  }

  const parts: string[] = [];
  if (created.length > 0) {
    parts.push(`成功导入 ${created.length} 篇并已自动勾选`);
  }
  if (ownDuplicates.length > 0) {
    parts.push(`${ownDuplicates.length} 篇与库内重复（已勾选现有条目）`);
  }
  if (result.message) {
    parts.push(result.message);
  }
  if (parts.length > 0) {
    ElMessage.success(parts.join("；"));
  }
}

async function loadDocuments() {
  docsLoading.value = true;
  docsError.value = "";
  try {
    const page = await apiListDocuments({ page: 1, page_size: 100 });
    documents.value = page.items;
    docTotal.value = page.total;
  } catch (e: unknown) {
    docsError.value = e instanceof Error ? e.message : "文献列表加载失败";
  } finally {
    docsLoading.value = false;
  }
}

async function handleGenerate() {
  if (loading.value || uploading.value) return;
  const text = direction.value.trim();
  if (!text) {
    error.value = "请先填写研究方向";
    return;
  }

  loading.value = true;
  error.value = "";
  plans.value = [];
  batchId.value = null;
  viewingBatchId.value = null;
  pendingDirection.value = text;

  try {
    const res = await apiPlanTopics({
      direction: text,
      doc_ids: [...selectedDocIds.value],
    });
    plans.value = res.plans;
    disclaimer.value = res.disclaimer;
    batchId.value = res.batch_id;
    viewingBatchId.value = res.batch_id;
    askedDirection.value = text;
    // 新生成的一批也要进右栏历史，否则「刚生成完」和「从历史里选」两套数据不一致
    void loadHistory();
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "生成失败，请稍后重试";
    // 失败时气泡仍显示「你问的那句」，用户改输入框重按 Ctrl+Enter 即可重试
    askedDirection.value = text;
  } finally {
    loading.value = false;
    pendingDirection.value = "";
  }
}

/**
 * 接上游带过来的参数。
 *
 * 三条入口都往这里跳：
 * - 检索页 `?query=<命中标题>`：把检索到的方向当成研究方向的起点
 * - IDR 页 `?idea=<点子标题>&direction=<关键词>`：创新点梳理完回来重新选题
 * - 文献库 `?docs=<id,id>`：把勾选的文献直接带进来当参考
 *
 * 只做「填进去 + 说明来源」，不自动触发生成：生成一次要 15-40 秒且消耗额度，
 * 让用户自己确认方向改对了再点，比替他做决定稳妥。
 */
function applyIncomingQuery(): void {
  const q = route.query;

  const directionParam = typeof q.direction === "string" ? q.direction.trim() : "";
  const queryParam = typeof q.query === "string" ? q.query.trim() : "";
  const ideaParam = typeof q.idea === "string" ? q.idea.trim() : "";

  if (directionParam) {
    direction.value = directionParam;
    incomingDirection.value = directionParam;
  } else if (queryParam) {
    // 检索命中标题通常很长（英文全名），截到 60 字够模型判断方向
    const clipped = queryParam.length > 60 ? queryParam.slice(0, 60) : queryParam;
    direction.value = clipped;
    incomingDirection.value = clipped;
  }

  if (ideaParam) {
    fromIdea.value = ideaParam;
    if (!direction.value) {
      direction.value = ideaParam.slice(0, 60);
      incomingDirection.value = direction.value;
    }
  }

  const docsParam = typeof q.docs === "string" ? q.docs : "";
  if (docsParam) {
    const ids = docsParam
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
      .slice(0, 20);
    if (ids.length > 0) {
      // 等文献列表加载完再对齐：文档还没到就赋值会被下拉框清空
      pendingDocIds = ids;
    }
  }
}

/** 等 loadDocuments 拿到列表后再套用，避免被 el-select 的选项校验清掉 */
let pendingDocIds: string[] = [];

onMounted(async () => {
  applyIncomingQuery();
  // 学科下拉的数据源（B9-10），与文献库共用缓存
  void ensureSubjects();
  await loadDocuments();
  if (pendingDocIds.length > 0) {
    const known = new Set(documents.value.map((d) => d.id));
    selectedDocIds.value = pendingDocIds.filter((id) => known.has(id));
    pendingDocIds = [];
  }
  void loadHistory();
});
</script>

<template>
  <div class="topic-view">
    <!-- 页头由 PageShell 渲染（B2-3）。嵌入构思工作台时自动收起，只留读数。 -->
    <PageShell
      title="科研选题"
      hint="输入方向，从文献库生成带依据的选题方案"
      flush
      :stats-visible="headerStats.length > 0"
    >
      <!-- 一行读数（L3-2）：历史批次 + 可选文献。 -->
      <template #stats>
        <StatLine :items="headerStats" />
      </template>
      <template #actions-extra>
        <div class="page-head__trace">
          <WorkTrace />
        </div>
      </template>
    </PageShell>

    <!-- ================= 左主栏：输入 → 回答 ================= -->
    <section class="tp-main" aria-label="选题对话">
      <!-- 输入区：ChatGPT 式大输入框 -->
      <div class="tp-composer">
        <label class="tp-composer__label" for="tp-direction">研究方向</label>
        <textarea
          id="tp-direction"
          v-model="direction"
          class="tp-composer__input"
          rows="3"
          :disabled="loading"
          placeholder="输入研究方向，例如：数字金融对中小企业融资约束的影响"
          @keydown="onComposerKeydown"
          @compositionstart="composing = true"
          @compositionend="composing = false"
        ></textarea>

        <div class="tp-composer__foot">
          <div class="tp-composer__refs">
            <el-select
              v-model="selectedDocIds"
              class="tp-refs__select"
              multiple
              filterable
              ariaLabel="选择用作依据的文献"
              collapse-tags
              collapse-tags-tooltip
              fit-input-width
              popper-class="topic-doc-select"
              :disabled="loading || docsLoading"
              :loading="docsLoading"
              :placeholder="docsLoading ? '正在加载文献…' : '参考文献（可选，不选也能生成）'"
            >
              <el-option
                v-for="d in documents"
                :key="d.id"
                :label="d.year ? `${d.title}（${d.year}）` : d.title"
                :value="d.id"
              />
            </el-select>
            <!-- 隐藏的文件选择器，由「上传论文」按钮触发 -->
            <input
              ref="uploadInput"
              type="file"
              accept=".pdf,.bib,.bibtex,.txt"
              class="tp-refs__file"
              @change="onUploadChosen"
            />
            <el-button
              class="tp-refs__upload"
              size="small"
              :loading="uploading"
              :disabled="loading"
              @click="openUploadPicker"
            >
              {{ uploading ? "导入中…" : "上传论文" }}
            </el-button>
          </div>
          <div class="tp-composer__send">
            <span class="tp-kbd" aria-hidden="true">Ctrl + Enter</span>
            <el-button
              type="primary"
              :loading="loading || uploading"
              :disabled="!submitReady"
              @click="handleGenerate"
            >
              {{ uploading ? "等文献导入完成…" : loading ? "生成中…" : "生成选题方案" }}
            </el-button>
          </div>
        </div>

        <p v-if="uploadNotice" class="tp-note tp-note--error">{{ uploadNotice }}</p>
        <p v-if="docsError" class="tp-note tp-note--warn">
          文献列表加载失败：{{ docsError }}（仍可生成，但无法引用文献）
        </p>
        <p v-else-if="!docsLoading && documents.length === 0" class="tp-note tp-note--warn">
          文献库暂无文献，可直接点「上传论文」导入，方案将完全依赖模型推演
        </p>

        <!-- 示例 chips：点一下 = 填好 + 直接提交（见 useExample） -->
        <div class="tp-examples" role="group" aria-label="示例方向">
          <span class="tp-examples__label">试试</span>
          <button
            v-for="ex in TOPIC_EXAMPLES"
            :key="ex.label"
            type="button"
            class="tp-chip"
            :disabled="loading || uploading"
            :title="ex.direction"
            @click="useExample(ex)"
          >
            {{ ex.label }}
          </button>
        </div>
      </div>

      <!-- 硬性要求：这句话必须在页面可见，不能藏折叠或 tooltip 里 -->
      <el-alert
        class="tp-disclaimer"
        :title="disclaimer || DEFAULT_DISCLAIMER"
        type="warning"
        :closable="false"
        show-icon
      />

      <!-- fromIdea 是动态提示，不属于页头固定结构 -->
      <p v-if="fromIdea" class="tp-from">
        已带入研究方案创新点：<b>{{ fromIdea }}</b>，可直接改方向后重新生成方案。
      </p>

      <!-- 对话流（自己滚）：问 → 答。可滚动区给键盘入口（axe scrollable-region-focusable） -->
      <div
        class="tp-stream"
        tabindex="0"
        role="group"
        aria-label="选题结果（可滚动）"
      >
        <!-- 用户那一问（右对齐气泡） -->
        <div v-if="loading" class="tp-ask">
          <span class="tp-ask__label">你问</span>
          <p class="tp-ask__text">{{ pendingDirection }}</p>
        </div>
        <div v-else-if="askedDirection" class="tp-ask">
          <span class="tp-ask__label">你问</span>
          <p class="tp-ask__text">{{ askedDirection }}</p>
        </div>

        <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

        <p v-if="loading" class="tp-thinking" aria-live="polite">
          <span class="tp-thinking__dot" aria-hidden="true"></span>
          正在生成方案，约需 10–40 秒…
        </p>

        <!-- 生成前的引导：不能留一片空白让人不知道下一步做什么 -->
        <div v-if="!plans.length && !loading && !error" class="tp-empty">
          <p class="tp-empty__title">还没有生成方案</p>
          <p class="tp-empty__text">
            在上面写下研究方向，或点一条示例直接生成。
          </p>
          <ul class="tp-empty__list">
            <li>不选文献也能生成，但「依据出处」只能由模型推演，会逐条标为「模型推演」</li>
            <li>勾了参考文献，方案会优先引用这些文献，能溯源的条目标「文献支撑」</li>
            <li>生成一次约 15–40 秒，结果自动保存，刷新后在右侧「最近选题」还能翻到</li>
          </ul>
        </div>

        <!-- 助手回答：方案列表 -->
        <section v-if="plans.length" class="tp-answer" aria-label="选题方案">
          <div class="tp-answer__head">
            <span class="tp-answer__who">选题方案</span>
            <span class="tp-answer__meta">
              {{ plans.length }} 条<template v-if="batchId"> · 批次 {{ shortBatchId(batchId) }}</template>
            </span>
            <el-button
              v-if="batchId"
              link
              type="danger"
              size="small"
              class="tp-answer__delete"
              :loading="deleting"
              @click="onDeleteBatch()"
            >
              删掉这批
            </el-button>
          </div>
          <PlanCard
            v-for="(plan, i) in plans"
            :key="plan.id || i"
            :plan="plan"
            :index="i"
            @use-for-review="usePlanForReview"
            @use-for-plan="usePlanForPlan"
          />
        </section>
      </div>

      <!-- 主流程第 3 步：选题之后进 IDR。把当前方向带过去，省得再打一遍 -->
      <FlowNext
        class="tp-next"
        step="研究方案"
        :hint="
          plans.length
            ? `把「${direction.slice(0, 24)}」带到研究方案页去生创新点`
            : '先在上面生成一批方案，或直接去研究方案页手写点子'
        "
        to="/ideas"
        :query="direction ? { direction } : undefined"
      />
    </section>

    <!-- ================= 右栏：最近选题 ================= -->
    <aside class="tp-history" aria-label="最近选题">
      <div class="tp-history__head">
        <h2 class="tp-history__title">最近选题</h2>
        <span v-if="totalBatches !== null" class="tp-history__count">{{ totalBatches }}</span>
      </div>
      <el-select
        v-model="subject"
        size="small"
        class="tp-history__subject"
        ariaLabel="按学科筛选历史选题"
        placeholder="全部学科"
        clearable
        @change="onSubjectChange"
      >
        <el-option label="全部学科" value="" />
        <el-option v-for="s in SUBJECTS" :key="s" :label="s" :value="s" />
      </el-select>

      <ul v-if="history.length" class="tp-history__list">
        <li
          v-for="b in history"
          :key="b.batch_id"
          class="tp-history__row"
          :class="{ 'is-active': viewingBatchId === b.batch_id }"
        >
          <button
            type="button"
            class="tp-history__item"
            :aria-current="viewingBatchId === b.batch_id ? 'true' : undefined"
            @click="onSelectBatch(b.batch_id)"
          >
            <span class="tp-history__time">{{ formatBatchTime(b.created_at) }} · {{ b.plans.length }} 条</span>
            <span class="tp-history__dir">{{ b.direction }}</span>
          </button>
          <button
            type="button"
            class="tp-history__del"
            :disabled="deleting"
            :aria-label="`删除这批选题方案：${b.direction}`"
            title="删除这批"
            @click="onDeleteBatch(b.batch_id)"
          >
            ×
          </button>
        </li>
      </ul>
      <p v-else-if="!historyLoading" class="tp-history__empty">
        还没有历史批次。生成一次后会出现在这里。
      </p>
    </aside>
  </div>
</template>

<style scoped>
/* ============================================================================
 * I3-1 对话式选题（2026-12-20）
 * 布局：左主栏（输入 → 对话流 → 下一步）| 右栏 248 最近选题。
 * 样式变量走 tokens.css 的 --ux-* 段（批次 0 / X0-4 立的）。
 * ========================================================================== */
.topic-view {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 248px;
  gap: 16px;
  height: 100%;
  min-height: 0;
  max-width: 1120px;
  margin-inline: auto;
}

.tp-main {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  min-height: 0;
}

/* ---- 输入区：ChatGPT 式大输入框 ---- */
.tp-composer {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--ux-line);
  border-radius: var(--ux-r-6);
  background: var(--ux-bg-2);
  transition: border-color 0.12s ease, box-shadow 0.12s ease;
}

.tp-composer:focus-within {
  border-color: var(--ux-accent);
  box-shadow: 0 0 0 2px var(--ux-accent-soft);
}

.tp-composer__label {
  font-size: var(--ux-fs-12);
  font-weight: 600;
  color: var(--ux-text-2);
}

.tp-composer__input {
  display: block;
  width: 100%;
  box-sizing: border-box;
  min-height: 64px;
  max-height: 200px;
  padding: 2px;
  border: 0;
  background: transparent;
  font-family: inherit;
  font-size: var(--ux-fs-16);
  line-height: 1.6;
  color: var(--ux-text-1);
  resize: vertical;
}

.tp-composer__input:focus {
  outline: none;
}

.tp-composer__input::placeholder {
  color: var(--ux-text-3);
}

.tp-composer__input:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.tp-composer__foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.tp-composer__refs {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1 1 260px;
  min-width: 0;
}

.tp-refs__select {
  flex: 1 1 auto;
  min-width: 140px;
}

.tp-refs__file {
  display: none;
}

.tp-refs__upload {
  flex: none;
}

.tp-composer__send {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
  flex: none;
}

.tp-kbd {
  padding: 1px 6px;
  border: 1px solid var(--ux-line);
  border-radius: var(--ux-r-2);
  font-family: var(--ff-num, monospace);
  font-size: var(--ux-fs-11);
  color: var(--ux-text-3);
  white-space: nowrap;
}

.tp-note {
  margin: 0;
  font-size: var(--ux-fs-12);
  line-height: 1.5;
}

.tp-note--error {
  color: var(--ux-danger);
}

.tp-note--warn {
  color: var(--ux-text-3);
}

/* ---- 示例 chips ---- */
.tp-examples {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding-top: 2px;
}

.tp-examples__label {
  font-size: var(--ux-fs-12);
  color: var(--ux-text-3);
}

.tp-chip {
  padding: 3px 10px;
  border: 1px solid var(--ux-line);
  border-radius: 999px;
  background: var(--ux-bg-1);
  font-family: inherit;
  font-size: var(--ux-fs-12);
  line-height: 1.5;
  color: var(--ux-text-2);
  cursor: pointer;
  transition: border-color 0.12s ease, color 0.12s ease, background-color 0.12s ease;
}

.tp-chip:hover:not(:disabled) {
  border-color: var(--ux-accent);
  color: var(--ux-accent);
  background: var(--ux-accent-soft);
}

.tp-chip:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.tp-chip:focus-visible {
  outline: 2px solid var(--ux-accent);
  outline-offset: 1px;
}

.tp-disclaimer {
  flex: 0 0 auto;
}

/* 从 IDR 跳回来时的来源说明 */
.tp-from {
  flex: 0 0 auto;
  margin: 0;
  font-size: var(--ux-fs-12);
  line-height: 1.6;
  color: var(--ux-accent);
}

.tp-from b {
  font-weight: 600;
}

/* ---- 对话流：自己滚，输入区与「下一步」常驻 ---- */
.tp-stream {
  flex: 1 1 auto;
  min-height: 200px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow-y: auto;
  padding: 2px 2px 12px;
}

.tp-stream:focus-visible {
  outline: 2px solid var(--ux-accent);
  outline-offset: -2px;
}

/* 用户那一问：右对齐气泡（ChatGPT / DeepSeek 的语言） */
.tp-ask {
  display: flex;
  align-items: baseline;
  justify-content: flex-end;
  gap: 8px;
  align-self: flex-end;
  max-width: 88%;
}

.tp-ask__label {
  flex: none;
  font-size: var(--ux-fs-11);
  color: var(--ux-text-3);
}

.tp-ask__text {
  margin: 0;
  padding: 8px 12px;
  border-radius: var(--ux-r-6);
  background: var(--ux-accent-soft);
  font-size: var(--ux-fs-14);
  line-height: 1.6;
  color: var(--ux-text-1);
  white-space: pre-wrap;
  word-break: break-word;
}

/* 正在生成：一个会呼吸的点 + 文字 */
.tp-thinking {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  font-size: var(--ux-fs-13);
  color: var(--ux-text-2);
}

.tp-thinking__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--ux-accent);
  animation: tp-blink 1s ease-in-out infinite;
}

@keyframes tp-blink {
  0%,
  100% {
    opacity: 0.25;
  }
  50% {
    opacity: 1;
  }
}

/* 空态引导：左边一条竖线，像页边批注 */
.tp-empty {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 0 10px 12px;
  border-left: 2px solid var(--ux-line-strong);
}

.tp-empty__title {
  margin: 0;
  font-size: var(--ux-fs-16);
  font-weight: 600;
  color: var(--ux-text-1);
}

.tp-empty__text {
  margin: 0;
  font-size: var(--ux-fs-13);
  line-height: 1.7;
  color: var(--ux-text-2);
}

.tp-empty__list {
  margin: 0;
  padding-left: 18px;
  font-size: var(--ux-fs-12);
  line-height: 1.8;
  color: var(--ux-text-3);
}

/* 助手回答：方案列表 */
.tp-answer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 0 0 auto;
}

.tp-answer__head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--ux-line);
  font-size: var(--ux-fs-12);
  color: var(--ux-text-3);
}

.tp-answer__who {
  font-weight: 600;
  color: var(--ux-text-2);
}

.tp-answer__meta {
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
}

.tp-answer__delete {
  margin-left: auto;
  padding: 0;
  height: auto;
  font-size: var(--ux-fs-12);
}

.tp-next {
  flex: 0 0 auto;
}

/* ---- 右栏：最近选题 ---- */
.tp-history {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  min-height: 0;
  padding: 10px 8px 10px 10px;
  border: 1px solid var(--ux-line);
  border-radius: var(--ux-r-6);
  background: var(--ux-bg-2);
}

.tp-history__head {
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 0 2px;
}

.tp-history__title {
  margin: 0;
  font-size: var(--ux-fs-13);
  font-weight: 600;
  color: var(--ux-text-1);
}

.tp-history__count {
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
  font-size: var(--ux-fs-12);
  color: var(--ux-text-3);
}

.tp-history__subject {
  width: 100%;
}

.tp-history__list {
  list-style: none;
  margin: 0;
  padding: 0;
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.tp-history__row {
  display: flex;
  align-items: flex-start;
  gap: 2px;
  border-radius: var(--ux-r-2);
}

.tp-history__row:hover {
  background: var(--hover-wash);
}

.tp-history__row.is-active {
  background: var(--ux-accent-soft);
}

.tp-history__item {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 4px 6px 6px;
  border: 0;
  background: transparent;
  font-family: inherit;
  text-align: left;
  color: inherit;
  cursor: pointer;
}

.tp-history__item:focus-visible {
  outline: 2px solid var(--ux-accent);
  outline-offset: -2px;
  border-radius: var(--ux-r-2);
}

.tp-history__time {
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
  font-size: var(--ux-fs-11);
  color: var(--ux-text-3);
}

.tp-history__dir {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: var(--ux-fs-12);
  line-height: 1.45;
  color: var(--ux-text-1);
  word-break: break-word;
}

.tp-history__row.is-active .tp-history__dir {
  color: var(--ux-accent);
  font-weight: 600;
}

.tp-history__del {
  flex: none;
  width: 22px;
  height: 22px;
  margin-top: 4px;
  padding: 0;
  border: 0;
  border-radius: var(--ux-r-2);
  background: transparent;
  font-size: var(--ux-fs-14);
  line-height: 1;
  color: var(--ux-text-3);
  cursor: pointer;
}

.tp-history__del:hover:not(:disabled) {
  color: var(--ux-danger);
  background: var(--ux-bg-1);
}

.tp-history__del:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.tp-history__empty {
  margin: 4px 4px 0;
  font-size: var(--ux-fs-12);
  line-height: 1.6;
  color: var(--ux-text-3);
}

/* 窄屏（≤1120）：两栏变单栏，历史落到下面；内滚取消，整页滚 */
@media (max-width: 1120px) {
  .topic-view {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
  }

  .tp-stream {
    min-height: 0;
    overflow-y: visible;
  }

  .tp-history {
    max-height: 280px;
  }
}

@media (max-width: 640px) {
  .tp-ask {
    max-width: 100%;
  }

  .tp-composer__send {
    width: 100%;
  }

  .tp-composer__send :deep(.el-button) {
    flex: 1 1 auto;
  }

  .tp-kbd {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .tp-thinking__dot {
    animation: none;
  }
}
</style>

<style>
/*
 * 文献下拉被 teleport 到 body，scoped 样式够不到，所以用 popper-class 限定。
 * 文献标题常超过 100 字符（英文全名），不截断会把弹层撑出视口、页面出现横向滚动条。
 */
.topic-doc-select .el-select-dropdown__item {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
