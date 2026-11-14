<script setup lang="ts">
/**
 * 成果展示与 PPT（菜单 #11）。
 *
 * 两个诚实性要求：
 * 1. PPT 导出前先自检：后端没装 python-pptx 时禁用按钮并显示安装命令。
 * 2. 没有可导内容就明说：后端返回 400，前端把原因翻译成人话。
 *
 * 阶段二修改（AC-02）：图表单独一块区域、标明出处、进 PPT 持久化勾选。
 */
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";

import {
  apiCreateAchievement,
  apiDeleteAchievement,
  apiExportPpt,
  apiGenerateScript,
  apiGetAchievementBoard,
  apiGetPptAvailability,
  type ScriptResult,
} from "@/api/achievements";
import { ApiRequestError, http } from "@/api/http";
import { apiListReviews } from "@/api/reviews";
import EmptyState from "@/components/EmptyState.vue";
import type {
  Achievement,
  AchievementBoard,
  AchievementKind,
  AchievementCreatePayload,
  Highlight,
  PptExportAvailability,
} from "@/types/research";
import {
  describeEntry,
  formatTraceable,
  summarizeReviews,
  type ReviewSummary,
} from "@/utils/review-entry";
import { formatDateTime } from "@/utils/format";

const router = useRouter();

const reviewSummary = ref<ReviewSummary>(summarizeReviews([]));
const reviewsLoading = ref(false);

const KIND_OPTIONS: Array<{ value: AchievementKind; label: string }> = [
  { value: "paper", label: "论文" },
  { value: "experiment", label: "实验" },
  { value: "figure", label: "图表" },
  { value: "dataset", label: "数据集" },
  { value: "code", label: "代码 / 工具" },
  { value: "patent", label: "专利" },
  { value: "other", label: "其他" },
];

const board = ref<AchievementBoard | null>(null);
const availability = ref<PptExportAvailability | null>(null);
const loading = ref(false);
const exporting = ref(false);

const figureGroup = computed(() => {
  return board.value?.groups?.find((g) => g.kind === "figure");
});

const otherGroups = computed(() => {
  return board.value?.groups?.filter((g) => g.kind !== "figure") ?? [];
});

const createVisible = ref(false);
const creating = ref(false);
const createForm = reactive<{
  kind: AchievementKind;
  title: string;
  description: string;
  include_in_ppt: boolean;
  highlights: Highlight[];
}>({
  kind: "paper",
  title: "",
  description: "",
  include_in_ppt: true,
  highlights: [],
});

/* ---------------- 组会讲解稿（AC-01） ----------------
 * 学长原话：「包括要生成这个稿子，讲解稿」——供组会汇报直接念。
 * 稿子的素材就是看板上这些成果，所以入口放在同一页：
 * 用户刚挑完「哪些成果值得讲」，紧接着就能生成对应的讲稿。
 */
const scriptVisible = ref(false);
const scriptLoading = ref(false);
const scriptResult = ref<ScriptResult | null>(null);
const scriptError = ref("");
const scriptForm = reactive({
  focus: "",
  only_include_in_ppt: true,
});

async function generateScript(): Promise<void> {
  scriptLoading.value = true;
  scriptError.value = "";
  scriptResult.value = null;
  try {
    scriptResult.value = await apiGenerateScript({
      focus: scriptForm.focus,
      only_include_in_ppt: scriptForm.only_include_in_ppt,
    });
  } catch (error) {
    scriptError.value = messageOf(error, "生成讲解稿失败，请稍后重试");
  } finally {
    scriptLoading.value = false;
  }
}

function openScript(): void {
  scriptVisible.value = true;
  scriptResult.value = null;
  scriptError.value = "";
}

/** 复制到剪贴板。取不到 clipboard 权限时退回选中提示，不静默失败。 */
async function copyScript(): Promise<void> {
  const text = scriptResult.value?.script ?? "";
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success("已复制，可以直接粘到讲稿里");
  } catch {
    ElMessage.warning("浏览器不允许自动复制，请手动选中文本复制");
  }
}

/* ---------------- 导出设置 ---------------- */
const exportVisible = ref(false);
const exportForm = reactive({
  title: "科研进展汇报",
  subtitle: "",
  only_include_in_ppt: true,
});

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.code === "NO_ACHIEVEMENT_TO_EXPORT") {
      return "没有可导出的成果。请先添加成果，或关掉「只导出标记进 PPT 的」限制。";
    }
    if (error.code === "PPTX_NOT_INSTALLED") {
      return "服务器未安装 python-pptx，无法生成 PPT";
    }
    return error.message || fallback;
  }
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}

async function loadAll(): Promise<void> {
  loading.value = true;
  try {
    const [b, a] = await Promise.all([
      apiGetAchievementBoard(),
      apiGetPptAvailability(true),
    ]);
    board.value = b;
    availability.value = a;
  } catch (error) {
    ElMessage.error(messageOf(error, "加载成果看板失败"));
  } finally {
    loading.value = false;
  }
}

async function loadReviewSummary(): Promise<void> {
  reviewsLoading.value = true;
  try {
    const page = await apiListReviews({ page: 1, page_size: 100 });
    reviewSummary.value = summarizeReviews(page.items);
  } catch {
    reviewSummary.value = summarizeReviews([]);
  } finally {
    reviewsLoading.value = false;
  }
}

function openReviews(): void {
  void router.push({ name: "reviews" });
}

async function togglePpt(item: Achievement) {
  const targetState = item.include_in_ppt;
  try {
    await http.patch(`/achievements/${item.id}`, {
      include_in_ppt: targetState,
    });
    ElMessage.success(targetState ? "已标记进 PPT" : "已取消进 PPT");
    await loadAll();
  } catch (error) {
    item.include_in_ppt = !targetState;
    ElMessage.error(messageOf(error, "更新状态失败"));
  }
}

function addHighlight(): void {
  createForm.highlights.push({ label: "", value: "", source: "" });
}

function removeHighlight(index: number): void {
  createForm.highlights.splice(index, 1);
}

async function createAchievement(): Promise<void> {
  if (!createForm.title.trim()) {
    ElMessage.warning("请填写成果标题");
    return;
  }
  const highlights = createForm.highlights
    .filter((h) => h.label.trim() && h.value.trim())
    .map((h) => ({
      label: h.label.trim(),
      value: h.value.trim(),
      source: h.source?.trim() || null,
    }));

  creating.value = true;
  try {
    const payload: AchievementCreatePayload = {
      kind: createForm.kind,
      title: createForm.title.trim(),
      description: createForm.description.trim() || null,
      include_in_ppt: createForm.include_in_ppt,
      highlights,
    };
    await apiCreateAchievement(payload);
    createVisible.value = false;
    createForm.title = "";
    createForm.description = "";
    createForm.highlights = [];
    createForm.kind = "paper";
    createForm.include_in_ppt = true;
    await loadAll();
    ElMessage.success("已加入成果看板");
  } catch (error) {
    ElMessage.error(messageOf(error, "添加失败"));
  } finally {
    creating.value = false;
  }
}

async function removeAchievement(item: Achievement): Promise<void> {
  try {
    await ElMessageBox.confirm(`确定删除成果「${item.title}」吗？`, "删除成果", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteAchievement(item.id);
    await loadAll();
    ElMessage.success("已删除");
  } catch (error) {
    ElMessage.error(messageOf(error, "删除失败"));
  }
}

function openExport(): void {
  if (!availability.value?.available) {
    ElMessage.warning(
      availability.value?.reason || "PPT 导出不可用，请先在服务器安装 python-pptx",
    );
    return;
  }
  if ((availability.value?.candidate_count ?? 0) === 0) {
    ElMessage.warning("当前没有标记进 PPT 的成果，先添加或在成果里勾选「进 PPT」");
    return;
  }
  exportForm.only_include_in_ppt = true;
  exportVisible.value = true;
}

async function doExport(): Promise<void> {
  exporting.value = true;
  try {
    await apiExportPpt({
      title: exportForm.title.trim() || "科研进展汇报",
      subtitle: exportForm.subtitle.trim() || null,
      only_include_in_ppt: exportForm.only_include_in_ppt,
    });
    exportVisible.value = false;
    ElMessage.success("PPT 已生成并开始下载");
  } catch (error) {
    ElMessage.error(messageOf(error, "导出失败"));
  } finally {
    exporting.value = false;
  }
}

const isEmpty = computed(() => (board.value?.total ?? 0) === 0);

onMounted(() => {
  void loadAll();
  void loadReviewSummary();
});
</script>
<template>
  <div class="achievement-page">
    <section class="review-entry" v-loading="reviewsLoading">
      <div class="review-entry__main">
        <div class="review-entry__head">
          <span class="review-entry__badge">RAG</span>
          <h2>文献综述（每条引用可回溯原文）</h2>
        </div>
        <p class="review-entry__desc">{{ describeEntry(reviewSummary) }}</p >
        <div class="review-entry__metrics" v-if="reviewSummary.has_data">
          <span class="review-entry__metric">
            <em>{{ formatTraceable(reviewSummary) }}</em>
            <label>引用可溯源</label>
          </span>
          <span class="review-entry__metric">
            <em>{{ reviewSummary.count }}</em>
            <label>篇综述</label>
          </span>
          <span class="review-entry__metric">
            <em>{{ reviewSummary.documentTotal }}</em>
            <label>篇文献参与</label>
          </span>
          <span class="review-entry__metric" v-if="reviewSummary.latest">
            <em>{{ formatDateTime(reviewSummary.latest.created_at) }}</em>
            <label>最近生成</label>
          </span>
        </div>
      </div>
      <div class="review-entry__side">
        <el-button type="primary" @click="openReviews">
          {{ reviewSummary.has_data ? "查看综述" : "去生成综述" }}
        </el-button>
        <span class="review-entry__hint">
          检索命中的原文片段 → 按主题组织 → 生成带引用的正文，引用可点回片段核对。
        </span>
      </div>
    </section>

    <div class="board-head">
      <div class="board-head__info">
        <span class="board-head__count">{{ board?.total ?? 0 }} 项成果</span>
        <span class="board-head__ppt">其中 {{ board?.ppt_count ?? 0 }} 项标记进 PPT</span>
      </div>
      <div class="board-head__actions">
        <el-button size="small" @click="createVisible = true">添加成果</el-button>
        <!-- 讲解稿与 PPT 是同一批成果的两种产出：一个讲、一个放。
             没有成果时两个都给不出去，所以一起判空。 -->
        <el-button
          size="small"
          :disabled="(board?.total ?? 0) === 0"
          @click="openScript"
        >
          生成讲解稿
        </el-button>
        <el-button
          size="small"
          type="primary"
          :disabled="!availability?.available"
          @click="openExport"
        >
          导出组会 PPT
        </el-button>
      </div>
    </div>

    <div v-if="availability && !availability.available" class="warn-banner">
      <strong>PPT 导出暂不可用：</strong>{{ availability.reason }}
      <div v-if="availability.how_to_fix" class="warn-banner__fix">
        修复：<code>{{ availability.how_to_fix }}</code>
      </div>
    </div>

    <div v-loading="loading" class="board-body">
      <EmptyState
        v-if="!loading && isEmpty"
        description="还没有任何成果"
        hint="成果需要手动提名 —— 不是所有实验都值得放进展板。点「添加成果」把论文、实验、图表一条条加进来，之后可以一键导出组会 PPT。"
        tone="document"
      />

      <section v-if="!isEmpty" class="figure-section">
        <header class="figure-section__head">
          <h2>图表成果汇总</h2>
          <span>{{ figureGroup?.count ?? 0 }} 张图表</span>
        </header>

        <div v-if="figureGroup && figureGroup.items.length > 0" class="card-grid">
          <article
            v-for="item in figureGroup.items"
            :key="item.id"
            class="ach-card"
            :class="{ 'ach-card--noppt': !item.include_in_ppt }"
          >
            <header class="ach-card__head">
              <h3 class="ach-card__title">{{ item.title }}</h3>
              <el-tag size="small" :type="item.source_kind === 'linked' ? 'success' : 'info'">
                {{ item.source_kind === 'linked' ? '关联来源' : '手动添加' }}
              </el-tag>
            </header>

            <p v-if="item.description" class="ach-card__desc">{{ item.description }}</p >

            <dl v-if="item.highlights.length > 0" class="ach-card__data">
              <template v-for="(h, index) in item.highlights" :key="index">
                <dt>{{ h.label }}</dt>
                <dd>
                  {{ h.value }}
                  <span v-if="h.source" class="ach-card__src">（{{ h.source }}）</span>
                </dd>
              </template>
            </dl>

            <footer class="ach-card__foot">
              <el-checkbox
                v-model="item.include_in_ppt"
                @change="togglePpt(item)"
                size="small"
              >
                进 PPT
              </el-checkbox>
              <el-button link type="danger" size="small" @click="removeAchievement(item)">
                删除
              </el-button>
            </footer>
          </article>
        </div>
        <EmptyState
          v-else
          description="还没有图表成果"
          hint="去「文献库」提取图表，或点上方「添加成果」手动上传图片记录。"
          tone="document"
        />
      </section>

      <section
        v-for="group in otherGroups"
        :key="group.kind"
        class="kind-group"
      >
        <header class="kind-group__head">
          <h2>{{ group.label }}</h2>
          <span class="kind-group__count">{{ group.count }} 项</span>
        </header>

        <div class="card-grid">
          <article
            v-for="item in group.items"
            :key="item.id"
            class="ach-card"
            :class="{ 'ach-card--noppt': !item.include_in_ppt }"
          >
            <header class="ach-card__head">
              <h3 class="ach-card__title">{{ item.title }}</h3>
              <el-tag v-if="item.source_kind === 'linked'" size="small" type="success">
                已关联
              </el-tag>
            </header>

            <p v-if="item.description" class="ach-card__desc">{{ item.description }}</p >

            <dl v-if="item.highlights.length > 0" class="ach-card__data">
              <template v-for="(h, index) in item.highlights" :key="index">
                <dt>{{ h.label }}</dt>
                <dd>
                  {{ h.value }}
                  <span v-if="h.source" class="ach-card__src">（{{ h.source }}）</span>
                </dd>
              </template>
            </dl>

            <footer class="ach-card__foot">
              <el-checkbox
                v-model="item.include_in_ppt"
                @change="togglePpt(item)"
                size="small"
              >
                进 PPT
              </el-checkbox>
              <el-button link type="danger" size="small" @click="removeAchievement(item)">
                删除
              </el-button>
            </footer>
          </article>
        </div>
      </section>

      <div v-if="!isEmpty && (board?.empty_kinds?.length ?? 0) > 0" class="empty-kinds">
        <span>还没有数据的类型：</span>
        <el-tag v-for="item in board?.empty_kinds ?? []" :key="item.kind" size="small" type="info">
          {{ item.label }}
        </el-tag>
      </div>
    </div>

    <el-dialog v-model="createVisible" title="添加成果" width="560px">
      <el-form label-width="92px">
        <el-form-item label="类型">
          <el-select v-model="createForm.kind" style="width: 100%">
            <el-option
              v-for="item in KIND_OPTIONS"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="标题" required>
          <el-input v-model="createForm.title" maxlength="300" show-word-limit placeholder="展示用的精炼措辞" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input
            v-model="createForm.description"
            type="textarea"
            :rows="3"
            maxlength="5000"
            placeholder="这项成果解决了什么问题、有什么结果"
          />
        </el-form-item>
        <el-form-item label="关键数据">
          <div class="highlight-editor">
            <div v-for="(h, index) in createForm.highlights" :key="index" class="highlight-row">
              <el-input v-model="h.label" placeholder="指标（抗拉强度）" size="small" />
              <el-input v-model="h.value" placeholder="值（420 MPa）" size="small" />
              <el-input v-model="h.source" placeholder="出处（可空）" size="small" />
              <el-button link type="danger" size="small" @click="removeHighlight(index)">删</el-button>
            </div>
            <el-button link type="primary" size="small" @click="addHighlight">+ 加一条数据</el-button>
            <p class="highlight-hint">数据点会原样写进 PPT，并带上出处。不清楚来源的数字建议先不填。</p >
          </div>
        </el-form-item>
        <el-form-item label="进 PPT">
          <el-switch v-model="createForm.include_in_ppt" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createAchievement">添加</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="exportVisible" title="导出组会 PPT" width="480px">
      <el-form label-width="92px">
        <el-form-item label="封面标题">
          <el-input v-model="exportForm.title" maxlength="200" />
        </el-form-item>
        <el-form-item label="副标题">
          <el-input v-model="exportForm.subtitle" maxlength="200" placeholder="如：材料学院第 8 周组会" />
        </el-form-item>
        <el-form-item label="范围">
          <el-checkbox v-model="exportForm.only_include_in_ppt">只导出标记了「进 PPT」的</el-checkbox>
          <div class="export-hint">当前可导出 {{ availability?.candidate_count ?? 0 }} 项</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="exportVisible = false">取消</el-button>
        <el-button type="primary" :loading="exporting" @click="doExport">生成并下载</el-button>
      </template>
    </el-dialog>

    <!-- 组会讲解稿（AC-01）：素材就是看板上的成果，讲什么由人定 -->
    <el-dialog
      v-model="scriptVisible"
      title="生成组会讲解稿"
      width="min(92vw, 720px)"
      top="6vh"
    >
      <el-form label-width="92px" :disabled="scriptLoading">
        <el-form-item label="汇报重点">
          <el-input
            v-model="scriptForm.focus"
            maxlength="200"
            placeholder="可留空。如：重点讲工艺窗口的确定过程"
          />
        </el-form-item>
        <el-form-item label="范围">
          <el-checkbox v-model="scriptForm.only_include_in_ppt">
            只讲标记了「进 PPT」的
          </el-checkbox>
        </el-form-item>
      </el-form>

      <div class="script-actions">
        <el-button type="primary" :loading="scriptLoading" @click="generateScript">
          {{ scriptLoading ? "生成中，约 10–30 秒…" : scriptResult ? "换一版" : "开始生成" }}
        </el-button>
        <el-button v-if="scriptResult" @click="copyScript">复制稿子</el-button>
      </div>

      <el-alert
        v-if="scriptError"
        :title="scriptError"
        type="error"
        :closable="false"
        show-icon
        class="script-alert"
      />

      <div v-if="scriptResult" class="script-result">
        <div class="script-meta">
          <span>{{ scriptResult.covered_count }} 项成果</span>
          <span class="script-meta__sep">·</span>
          <span>{{ scriptResult.char_count }} 字</span>
          <span class="script-meta__sep">·</span>
          <span>约 {{ scriptResult.estimated_minutes }} 分钟</span>
        </div>

        <div v-if="scriptResult.highlights.length > 0" class="script-highlights">
          <span class="script-highlights__label">讲了这些</span>
          <el-tag
            v-for="(h, i) in scriptResult.highlights"
            :key="i"
            size="small"
            type="info"
            effect="plain"
          >
            {{ h }}
          </el-tag>
        </div>

        <div v-if="scriptResult.opening" class="script-opening">
          <span class="script-opening__label">开场</span>
          <p class="script-opening__text">{{ scriptResult.opening }}</p>
        </div>

        <div class="script-body">
          <pre class="script-body__text">{{ scriptResult.script }}</pre>
        </div>

        <!-- 硬性要求：免责标注必须可见，不能藏起来 -->
        <p class="script-disclaimer">{{ scriptResult.disclaimer }}</p>
      </div>
    </el-dialog>
  </div>
</template>
<style scoped>
.achievement-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.review-entry {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
  flex-wrap: wrap;
  padding: 14px 16px;
  border: 1px solid var(--scia-border, #e5e6eb);
  border-left: 3px solid var(--scia-brand, #2f6fed);
  border-radius: var(--scia-radius-card, 12px);
  background: var(--scia-bg-subtle, #f7f9fc);
}
.review-entry__main { flex: 1 1 420px; min-width: 0; }
.review-entry__head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.review-entry__head h2 { margin: 0; font-size: var(--scia-fs-lg, 18px); font-weight: 600; color: var(--scia-text-title, #1d2129); }
.review-entry__badge {
  padding: 1px 6px; border-radius: 4px; background: var(--scia-brand, #2f6fed);
  color: #fff; font-size: var(--scia-fs-xs, 12px); font-weight: 600; letter-spacing: 0.4px;
}
.review-entry__desc { margin: 0; font-size: var(--scia-fs-sm, 14px); line-height: 1.65; color: var(--scia-text-secondary, #4e5969); }
.review-entry__metrics { display: flex; gap: 22px; flex-wrap: wrap; margin-top: 10px; }
.review-entry__metric { display: flex; flex-direction: column; gap: 1px; }
.review-entry__metric em { font-style: normal; font-size: 15px; font-weight: 600; color: var(--scia-text-title, #1d2129); font-variant-numeric: tabular-nums; }
.review-entry__metric label { font-size: var(--scia-fs-xs, 12px); color: var(--scia-text-tertiary, #86909c); }
.review-entry__side { display: flex; flex-direction: column; align-items: flex-end; gap: 6px; flex: 0 0 auto; }
.review-entry__hint { max-width: 260px; text-align: right; font-size: var(--scia-fs-xs, 12px); line-height: 1.55; color: var(--scia-text-tertiary, #86909c); }

@media (max-width: 720px) {
  .review-entry__side { align-items: flex-start; }
  .review-entry__hint { text-align: left; }
}

.board-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.board-head__info { display: flex; align-items: baseline; gap: 10px; }
.board-head__count { font-size: 15px; font-weight: 600; color: var(--scia-text-title, #1d2129); }
.board-head__ppt { font-size: var(--scia-fs-sm, 14px); color: var(--scia-text-secondary, #4e5969); }
.board-head__actions { display: flex; gap: 8px; }

.warn-banner {
  padding: 10px 14px; border-radius: 8px; background: #fff7e8;
  border: 1px solid #ffd591; font-size: var(--scia-fs-sm, 14px); line-height: 1.7; color: #ad6800;
}
.warn-banner__fix { margin-top: 4px; }
.warn-banner__fix code { padding: 1px 6px; border-radius: 4px; background: rgba(0, 0, 0, 0.06); font-size: var(--scia-fs-xs, 12px); }

.figure-section {
  padding: var(--scia-card-pad, 16px);
  background: var(--scia-surface, #ffffff);
  border-radius: var(--scia-radius-card, 12px);
  box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0,0,0,0.05));
  border: 1px solid var(--scia-border, #e5e6eb);
}
.figure-section__head {
  display: flex; align-items: baseline; gap: 10px; margin-bottom: 12px;
  padding-bottom: 8px; border-bottom: 1px solid var(--scia-border, #e5e6eb);
}
.figure-section__head h2 { margin: 0; font-size: 16px; font-weight: 600; color: var(--scia-text-title, #1d2129); }
.figure-section__head span { font-size: var(--scia-fs-xs, 12px); color: var(--scia-text-tertiary, #86909c); }

.board-body { display: flex; flex-direction: column; gap: 18px; min-height: 120px; }
.kind-group__head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid var(--scia-border, #e5e6eb); }
.kind-group__head h2 { margin: 0; font-size: var(--scia-fs-md, 14px); font-weight: 600; color: var(--scia-text-title, #1d2129); }
.kind-group__count { font-size: var(--scia-fs-xs, 12px); color: var(--scia-text-tertiary, #86909c); }

.card-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 420px)); gap: 12px; }

.ach-card {
  display: flex; flex-direction: column; padding: 12px 14px;
  border-radius: 8px; background: var(--scia-surface, #ffffff);
  border: 1px solid var(--scia-border, #e5e6eb);
  transition: border-color 160ms ease, box-shadow 160ms ease;
}
.ach-card:hover { border-color: #c9cdd4; box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0,0,0,0.04)); }
.ach-card--noppt { opacity: 0.72; }
.ach-card__head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
.ach-card__title { margin: 0; font-size: var(--scia-fs-md, 14px); font-weight: 600; color: var(--scia-text-title, #1d2129); line-height: 1.45; }
.ach-card__desc { margin: 0 0 10px; font-size: var(--scia-fs-sm, 14px); line-height: 1.65; color: var(--scia-text-body, #4e5969); }
.ach-card__data { display: grid; grid-template-columns: auto 1fr; gap: 4px 10px; margin: 0 0 10px; padding: 8px 10px; border-radius: 6px; background: var(--scia-bg-subtle, #f7f8fa); font-size: var(--scia-fs-xs, 12px); }
.ach-card__data dt { color: var(--scia-text-secondary, #4e5969); white-space: nowrap; }
.ach-card__data dd { margin: 0; font-weight: 500; color: var(--scia-text-title, #1d2129); }
.ach-card__src { font-weight: 400; color: var(--scia-text-tertiary, #86909c); }
.ach-card__foot { display: flex; align-items: center; justify-content: space-between; margin-top: auto; padding-top: 8px; border-top: 1px dashed var(--scia-border, #e5e6eb); }

.empty-kinds { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: var(--scia-fs-xs, 12px); color: var(--scia-text-tertiary, #86909c); }
.highlight-editor { width: 100%; }
.highlight-row { display: grid; grid-template-columns: 1fr 1fr 1fr auto; gap: 6px; margin-bottom: 6px; }
.highlight-hint { margin: 6px 0 0; font-size: var(--scia-fs-xs, 12px); line-height: 1.6; color: var(--scia-text-tertiary, #86909c); }
.export-hint { font-size: var(--scia-fs-xs, 12px); color: var(--scia-text-tertiary, #86909c); }

/* ---------------- 讲解稿弹窗 ---------------- */
.script-actions {
  display: flex;
  gap: 8px;
  margin: 4px 0 12px;
}

.script-alert {
  margin-bottom: 12px;
}

.script-result {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.script-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--scia-text-muted, #86909c);
  font-variant-numeric: tabular-nums;
}

.script-meta__sep {
  color: var(--scia-border, #d0d3d9);
}

.script-highlights {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.script-highlights__label {
  font-size: 12px;
  color: var(--scia-text-muted, #86909c);
  margin-right: 2px;
}

.script-opening {
  padding: 10px 12px;
  border-left: 3px solid var(--scia-primary, #2563eb);
  border-radius: 4px;
  background: #f5f8ff;
}

.script-opening__label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-primary, #2563eb);
}

.script-opening__text {
  margin: 4px 0 0;
  font-size: 13px;
  line-height: 1.75;
  color: var(--scia-text-title, #1d2129);
}

/* 稿子要能直接照读，行距给足；限高再内部滚动，避免弹窗撑出屏幕 */
.script-body {
  max-height: 46vh;
  overflow-y: auto;
  padding: 14px 16px;
  border: 1px solid var(--scia-border, #e5e6eb);
  border-radius: 8px;
  background: #fbfcfd;
}

.script-body__text {
  margin: 0;
  font-family: inherit;
  font-size: 13.5px;
  line-height: 2;
  color: var(--scia-text-title, #1d2129);
  white-space: pre-wrap;
  word-break: break-word;
}

.script-disclaimer {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: #b45309;
}
</style>

/* ---------------- 讲解稿弹窗 ---------------- */
.script-actions {
  display: flex;
  gap: 8px;
  margin: 4px 0 12px;
}

.script-alert {
  margin-bottom: 12px;
}

.script-result {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.script-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--scia-text-muted, #86909c);
  font-variant-numeric: tabular-nums;
}

.script-meta__sep {
  color: var(--scia-border, #d0d3d9);
}

.script-highlights {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.script-highlights__label {
  font-size: 12px;
  color: var(--scia-text-muted, #86909c);
  margin-right: 2px;
}

.script-opening {
  padding: 10px 12px;
  border-left: 3px solid var(--scia-primary, #2563eb);
  border-radius: 4px;
  background: #f5f8ff;
}

.script-opening__label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-primary, #2563eb);
}

.script-opening__text {
  margin: 4px 0 0;
  font-size: 13px;
  line-height: 1.75;
  color: var(--scia-text-title, #1d2129);
}
