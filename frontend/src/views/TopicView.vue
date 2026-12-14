<script setup lang="ts">
/** 科研选题页（菜单 #1）：选文献 + 输入研究方向，生成 3 个带来源标注的选题方案。 */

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

/* ---------------- 历史批次 ----------------
 * 方案生成后是落库的，但以前只有 POST 一个出口，刷新就看不见了。
 * 现在挂载时把最近一批读回来，「刷新页面不会丢」这句话才成立。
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
   实测当时只有文献库有，选题页 grep 学科相关 0 命中 —— 42 条里 30 条是材料方向，
   演示金融主线往下翻会串学科。

   2026-12-09（B9-10）：**不再自己维护一份**。原先两页各写一份 `SUBJECTS`
   加注释「保持一致」—— 那是靠注释维持一致性，加学科时要改两处。
   现在与文献库共用 `useSubjects`（模块级缓存，同一次会话只请求一次）。 */
const { subjects: SUBJECTS, ensureLoaded: ensureSubjects } = useSubjects();
const subject = ref<string>("");

/**
 * 页头一行读数（L3-2 收尾，2026-12-12）。
 *
 * ## 为什么这页需要
 *
 * 这页首屏是一个表单：方向框、参考文献勾选、生成按钮。**一个数字都没有** ——
 * 用户看不出"我以前生成过东西没有"，而下面确实挂着 19 批历史方案。
 * 「切换历史批次」那个下拉里能翻到，但下拉收起时它不显示任何数量。
 *
 * ## 两个数为什么是这两个
 *
 * ① 批次 `19` —— 累计生成过多少批。取 `total_batches` 而不是
 *    `history.length`：后者是**本页请求的 10 条**，用它会稳稳地说成 10。
 * ② 可选文献 `202` —— 取 `page.total` 而不是 `documents.length`：
 *    同理，后者被 `page_size: 100` 截断。这个数回答的是「我手上能作为依据的
 *    材料有多少」，正是这页 hint 说的「从文献库生成带依据的选题方案」。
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
 * 删掉当前正在查看的这一批方案。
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
async function onDeleteBatch(): Promise<void> {
  const id = viewingBatchId.value ?? batchId.value;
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
    // 清空当前视图：否则页面上还留着刚删掉的那批卡
    plans.value = [];
    batchId.value = null;
    viewingBatchId.value = null;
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
    const res = await apiTopicHistory({ limit: 10, subject: subject.value });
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

/** 把某一批方案显示到页面上。 */
function applyBatch(batch: TopicPlanBatch, keepDirection = false): void {
  plans.value = batch.plans;
  batchId.value = batch.batch_id;
  viewingBatchId.value = batch.batch_id;
  // keepDirection：从上游带方向跳过来时，别用历史批次里的旧方向把它覆盖掉。
  // 用户在批次下拉里手动切换时仍要跟着切换方向，所以默认 false。
  if (!keepDirection) {
    direction.value = batch.direction;
  }
}

/** 历史下拉切换。 */
function onSelectBatch(id: string): void {
  const batch = history.value.find((b) => b.batch_id === id);
  if (batch) {
    applyBatch(batch);
  }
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

  try {
    const res = await apiPlanTopics({
      direction: text,
      doc_ids: [...selectedDocIds.value],
    });
    plans.value = res.plans;
    disclaimer.value = res.disclaimer;
    batchId.value = res.batch_id;
    viewingBatchId.value = res.batch_id;
    // 新生成的一批也要进历史下拉，否则「刚生成完」和「从历史里选」两套数据不一致
    void loadHistory();
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "生成失败，请稍后重试";
    // 生成失败时把历史最近一批填回去，别让页面变空
    if (history.value.length > 0) {
      applyBatch(history.value[0]);
    }
  } finally {
    loading.value = false;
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
    <!-- P2-1 补漏（第三处）：原来用自建 .topic-view__head + h2，
         视觉上和其他页对齐了（所以前两次巡检查不出来），但整页 h1 = 0，
         且不吃 Page Shell 的统一间距。副标题 33 字压到 20 字（§10 规则 ≤24）。 -->
    <!-- 页头由 PageShell 渲染（B2-3）。WorkTrace 走 #actions-extra（身份信息，排在操作前）。 -->
    <PageShell
      title="科研选题"
      hint="输入方向，从文献库生成带依据的选题方案"
      flush
      :stats-visible="headerStats.length > 0"
    >
      <!-- 一行读数（L3-2）：历史批次 + 可选文献。这页首屏原本只有表单。 -->
      <template #stats>
        <StatLine :items="headerStats" />
      </template>
      <template #actions-extra>
        <div class="page-head__trace">
          <WorkTrace />
        </div>
      </template>
    </PageShell>
    <!-- fromIdea 是动态提示，不属于页头固定结构，挪到页头外 -->
    <p v-if="fromIdea" class="topic-view__from">
      已带入研究方案创新点：<b>{{ fromIdea }}</b>，可直接改方向后重新生成方案。
    </p>

    <section class="topic-view__form">
      <div class="field">
        <label class="field__label">研究方向</label>
        <el-input
          v-model="direction"
          type="textarea"
          :rows="2"
          :disabled="loading"
          placeholder="例如：激光选区熔化工艺参数对致密度的影响"
        />
      </div>

      <div class="field">
        <label class="field__label">
          参考文献
          <span class="field__hint">可选，勾选后方案会优先引用这些文献</span>
        </label>
        <!-- 隐藏的文件选择器，由「上传论文」按钮触发 -->
        <input
          ref="uploadInput"
          type="file"
          accept=".pdf,.bib,.bibtex,.txt"
          class="field__file-input"
          @change="onUploadChosen"
        />
        <div class="field__picker-row">
          <el-select
            v-model="selectedDocIds"
            multiple
            filterable
            ariaLabel="选择用作依据的文献"

            collapse-tags
            collapse-tags-tooltip
            fit-input-width
            popper-class="topic-doc-select"
            :disabled="loading || docsLoading"
            :loading="docsLoading"
            :placeholder="docsLoading ? '正在加载文献…' : '不选也能生成，但方案将不带文献依据'"
            style="flex: 1; min-width: 0"
          >
            <el-option
              v-for="d in documents"
              :key="d.id"
              :label="d.year ? `${d.title}（${d.year}）` : d.title"
              :value="d.id"
            />
          </el-select>
          <!-- `size="small"`（2026-12-08）：这枚按钮与左侧下拉在同一行，
               下拉是 32px（项目的统一口径），按钮不写 size 会落到 EP 默认的 36px，
               实测同一行上沿齐、下沿凸出 4px。 -->
          <el-button
            class="field__upload-btn"
            size="small"
            :loading="uploading"
            :disabled="loading"
            @click="openUploadPicker"
          >
            {{ uploading ? "导入中…" : "上传论文" }}
          </el-button>
        </div>
        <p v-if="uploadNotice" class="field__error field__error--upload">
          {{ uploadNotice }}
        </p>
        <p v-if="docsError" class="field__error">
          文献列表加载失败：{{ docsError }}（仍可生成，但无法引用文献）
        </p>
        <p v-else-if="!docsLoading && documents.length === 0" class="field__error">
          文献库暂无文献，可直接点「上传论文」导入，方案将完全依赖模型推演
        </p>
        <!-- 原来这里还有两行「手里有论文原文的话…」的说明。
             与上方 label 的 hint 重复，而 1280×800 下方案列表只剩 97px 可视高，
             这一句就占 44px。删掉不影响理解。 -->
      </div>

      <div class="topic-view__actions">
        <el-button
          type="primary"
          :loading="loading || uploading"
          :disabled="uploading"
          @click="handleGenerate"
        >
          {{ uploading ? "等文献导入完成…" : loading ? "生成中…" : "生成选题方案" }}
        </el-button>
      </div>
    </section>

    <!-- 硬性要求：这句话必须在页面可见，不能藏折叠或 tooltip 里 -->
    <el-alert
      :title="disclaimer || DEFAULT_DISCLAIMER"
      type="warning"
      :closable="false"
      show-icon
    />

    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

    <p v-if="loading" class="topic-view__loading">正在生成方案，约需 10–40 秒…</p>

    <!-- 生成前的引导：不能留一片空白让人不知道下一步做什么 -->
    <div v-if="!plans.length && !loading && !error" class="topic-view__guide">
      <p class="topic-view__guide-title">还没有生成方案</p>
      <p class="topic-view__guide-text">
        上面填好研究方向，需要引用文献的话在下拉里选几篇，然后点「生成选题方案」。
      </p>
      <ul class="topic-view__guide-list">
        <li>不选文献也能生成，但方案的「依据出处」只能由模型推演，会逐条标注为「模型推演」</li>
        <li>选了文献，模型会优先引用这些文献的摘要，能溯源的条目会标「文献支撑」</li>
        <li>生成一次约 15–40 秒，结果会自动保存，刷新页面不会丢</li>
      </ul>
      <!-- 历史读取失败或为空时这里不出现；有历史但没自动填充（极少数竞态）
           也要给一条手动入口，不能让用户觉得「明明生成过却是空的」 -->
      <!-- 这个 select 的 ariaLabel 没被 Element 透传到内部 input 上（其余几个都行，
           原因没深究），改用 label 包裹的隐式关联 —— axe 认这个，且不依赖组件实现。 -->
      <label v-if="history.length > 0" class="topic-history-pick">
        <span class="topic-history-pick__sr">选择历史方案批次</span>
        <el-select
          :model-value="undefined"
          size="small"
          placeholder="选一批历史方案查看"
          style="width: 280px"
          @change="onSelectBatch"
        >
          <el-option
            v-for="b in history"
            :key="b.batch_id"
            :label="`${formatBatchTime(b.created_at)} · ${b.direction.slice(0, 20)}`"
            :value="b.batch_id"
          />
        </el-select>
      </label>
    </div>

    <section v-if="plans.length" class="topic-view__list">
      <div class="topic-view__list-head">
        <!-- 学科筛选放在历史批次旁边：两者都是「缩小范围看」的动作，
             摆一起比塞进左侧表单里更符合直觉（表单那边是「输入」，这里是「过滤」）。
             选「全部」时清空 subject，请求就不带这个参数。 -->
        <el-select
          v-model="subject"
          size="small"
          class="topic-view__subject"
          ariaLabel="按学科筛选历史方案"
          placeholder="全部学科"
          clearable
          @change="() => void loadHistory()"
        >
          <el-option label="全部学科" value="" />
          <el-option v-for="s in SUBJECTS" :key="s" :label="s" :value="s" />
        </el-select>
        <p v-if="batchId" class="topic-view__batch">
          本次生成批次：{{ batchId.slice(0, 8) }}
          <!-- 删除入口（2026-12-13，M6）：原来只有生成和读取，没有删除，
               用户生成一堆不满意的方案后只能看着它们永远堆在历史里。 -->
          <el-button
            link
            type="danger"
            size="small"
            class="topic-view__delete"
            :loading="deleting"
            @click="onDeleteBatch"
          >
            删掉这批
          </el-button>
        </p>
        <!-- 生成过多批才显示切换器；只有一批时多一个下拉纯属噪音 -->
        <label v-if="history.length > 1" class="topic-history-pick">
          <span class="topic-history-pick__sr">切换历史批次</span>
          <el-select
            :model-value="viewingBatchId ?? undefined"
            size="small"
            class="topic-view__history"
            placeholder="切换历史批次"
            @change="onSelectBatch"
          >
          <el-option
            v-for="b in history"
            :key="b.batch_id"
              :label="`${formatBatchTime(b.created_at)} · ${b.direction.slice(0, 20)}`"
              :value="b.batch_id"
            />
          </el-select>
        </label>
      </div>
      <!-- 方案卡单独包一层做内部滚动：表单与批次切换器常驻可见，
           3 张卡在 800 高的屏里放不下（每张约 400px），让滚动条长在这个盒子里 -->
      <!-- 可滚动区域必须有键盘入口：只靠鼠标滚轮的话键盘用户看不到下面几行
           （axe scrollable-region-focusable）。tabindex=0 让它可聚焦，
           方向键/PageDown 就能滚。 -->
      <!-- is-scrollable：本页按 A 档处理（允许页内滚动）。
           量过：列表容器只有 194px，方案卡 322px × 3 张，压到一张能装下就得
           牺牲「3 个方案纵向对比」这个核心用途。这和「文献辅助处理」同性质，
           都是读长文，所以给同样的安全区 + 底部渐隐，见 main.css。 -->
      <div
        class="topic-view__list-body is-scrollable"
        tabindex="0"
        role="group"
        aria-label="历史方案列表（可滚动）"
      >
        <PlanCard
          v-for="(plan, i) in plans"
          :key="plan.id || i"
          :plan="plan"
          :index="i"
          @use-for-review="usePlanForReview"
        />
      </div>
    </section>

    <!-- 主流程第 3 步：选题之后进 IDR。把当前方向带过去，省得再打一遍 -->
    <FlowNext
      step="研究方案"
      :hint="
        plans.length
          ? `把「${direction.slice(0, 24)}」带到研究方案页去生创新点`
          : '先在上面生成一批方案，或直接去研究方案页手写点子'
      "
      to="/ideas"
      :query="direction ? { direction } : undefined"
    />
  </div>
</template>

<style scoped>
/* 只给读屏看的标签（见模板里的「选择历史方案批次」） */
.topic-history-pick {
  display: inline-block;
  margin-top: 4px;
}

.topic-history-pick__sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
  border: 0;
}

.topic-view {
  display: flex;
  flex-direction: column;
  gap: 18px;
  /* 不要再写 padding —— .layout__main 已经统一给了 24px，这里再加就翻倍 */
  max-width: 1040px;   /* P2-6：原来 880 比内容区 1016 窄，左右各留 68px 空 */
  /* 撑满主区，让方案列表在内部滚而不是整页滚。
     高度继承外壳，不写死像素。 */
  height: 100%;
  min-height: 0;
  margin-inline: auto;
}

/* 表单与引导区不参与压缩：结果出来后仍要能改方向、换批次 */
.topic-view__head,
.topic-view__form,
.topic-view__guide {
  flex: 0 0 auto;
}

.topic-view__title {
  margin: 0 0 6px;
  font-size: 30px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.topic-view__desc {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

/* 从 IDR 跳回来时的来源说明 */
.topic-view__from {
  margin: 6px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-primary, var(--scia-primary));
}

.topic-view__from b {
  font-weight: 600;
}

.topic-view__form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.field__label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-body);
}

.field__hint {
  margin-left: 8px;
  font-size: 11.5px;
  font-weight: 400;
  color: var(--scia-text-muted);
}

.field__error {
  margin: 0;
  font-size: 11.5px;
  color: var(--scia-tone-amber-fg);
}

.field__error--upload {
  color: var(--scia-tone-red-fg);
}

.field__hint--block {
  display: block;
  margin-left: 0;
}

/* 下拉 + 上传按钮并排；按钮 loading 时宽度不变，避免布局跳动 */
.field__picker-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  width: 100%;
}

.field__upload-btn {
  flex: none;
}

.field__file-input {
  display: none;
}

.topic-view__actions {
  display: flex;
  justify-content: flex-end;
}

.topic-view__loading {
  margin: 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* ---- 生成前的引导 ---- */

.topic-view__guide {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 16px 0 16px 14px;
  /* v2：虚线圆角提示卡 → 左竖线批注。
     虚线 + 圆角 + 浅灰底三样同时出现，读起来像「一张撕下来的便签」；
     稿纸上引导语应该像页边批注：一条竖线，然后是字。 */
  border: none;
  border-left: 2px solid var(--rule-strong, #c9c9c1);
  border-radius: var(--r-0, 0);
  background: transparent;
}

.topic-view__guide-title {
  margin: 0;
  font-family: var(--ff-serif, inherit);
  font-size: var(--fs-title, 17px);
  font-weight: var(--fw-bold, 600);
  color: var(--ink-900, #16181d);
}

.topic-view__guide-text {
  margin: 0;
  font-size: var(--fs-body, 13.5px);
  line-height: 1.75;
  color: var(--ink-600, #3d434b);
}

.topic-view__guide-list {
  margin: 0;
  padding-left: 18px;
  font-size: var(--fs-label, 11.5px);
  line-height: 1.9;
  color: var(--ink-400, #6b7178);
}

.topic-view__list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1 1 auto;
  /* 最小 340：实测页头 73 + 表单 210 + 提示 + 列表头 28 之后只剩 256px，
     只够露出半张方案卡 —— 而方案卡本身约 400px，等于每次都要滚两下才能读完一条。
     设 340 后卡片区能显示一张半，「生成完就能看到结果」才成立。
     这一页不在「整页不出滚动条」的约束里（它本来就有页内滚动）。 */
  min-height: 340px;
}

/* 方案卡容器：自己滚，不让整页滚。
   3 张方案卡约 1200px，800 高的屏装不下，压着表单区一起滚会把
   「填完就能看到结果」这件事搞丢——表单滚出视野后用户找不到改方向的地方了。 */
.topic-view__list-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  /* 24px 是 A 档安全区（同 .is-scrollable）。写在这里是因为 scoped 的 padding
     特异性高于全局工具类，会把它盖回去。 */
  padding-bottom: 24px;
}

/* 批次行：左边显示批次号，右边是历史切换器 */
.topic-view__list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex: 0 0 auto;
}

.topic-view__batch {
  margin: 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  /* 批次号 + 删除按钮同一行；允许换行，窄屏下不让按钮把批次号挤没 */
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.topic-view__delete {
  font-size: 11.5px;
  /* 删除是破坏性操作，但它在页面上是次要动作（主按钮是「生成」）——
     所以用 link 形态 + 11.5px，靠颜色区分危险级别，不靠尺寸抢注意力 */
  padding: 0;
  height: auto;
}

.topic-view__history {
  width: 240px;
  flex: none;
}

@media (max-width: 640px) {
  .topic-view {
    /* 窄屏主区 padding 已由 .layout__main 给到 16px，这里不再叠加；
       高度交给内容，窄屏单列本就该比视口高 */
    height: auto;
  }

  /* 窄屏不做内部滚动：外层已经要滚了，里面再套一层会出现「滚到底卡住、
     以为没了」的双层滚动条，很难用 */
  .topic-view__list-body {
    overflow-y: visible;
  }

  .topic-view__actions {
    justify-content: stretch;
  }

  /* 批次行：学科下拉 + 批次号 + 历史批次下拉（240px 定宽、label 拼了
     时间与 20 字选题方向）。390 宽下一行放不下，实测横向溢出 75px，
     右端的历史批次下拉被切在屏幕外，等于这个功能在手机上点不到。
     改成换行 + 历史批次独占一行。 */
  .topic-view__list-head {
    flex-wrap: wrap;
    justify-content: flex-start;
  }

  .topic-view__history {
    width: 100%;
    flex: 1 1 100%;
  }

  .topic-view__actions :deep(.el-button) {
    width: 100%;
  }
}
</style>

<style>
/*
 * 文献下拉被 teleport 到 body，scoped 样式够不到，所以用 popper-class 限定。
 * 文献标题常超过 100 字符（英文全名），不截断会把弹层撑出视口、页面出现横向滚动条。
 */
.topic-view__subject {
  width: 132px;
  flex: 0 0 auto;
}

.topic-doc-select .el-select-dropdown__item {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
