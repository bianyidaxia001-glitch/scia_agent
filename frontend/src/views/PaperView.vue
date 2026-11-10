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
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import {
  apiCreatePaper,
  apiDeletePaper,
  apiGeneratePaperSection,
  apiGetPaper,
  apiListPapers,
  apiListPaperSections,
  apiSavePaperSection,
  apiUpdatePaper,
} from "@/api/papers";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import type {
  MaterialLevel,
  PaperDraft,
  PaperSection,
  SectionKind,
} from "@/types/research";
import { formatDateTime } from "@/utils/format";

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

/** 最近一次生成的提示，显示在编辑区上方 */
const lastNotice = ref("");
const lastMaterialLevel = ref<MaterialLevel | null>(null);

/* ---------------- 新建对话框 ---------------- */
const createVisible = ref(false);
const createForm = reactive({ title: "", target_venue: "" });
const creating = ref(false);

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.code === "SECTION_REVISION_CONFLICT") {
      return "这一章已被修改（可能开了两个页面），请刷新后再保存";
    }
    if (error.code === "LLM_NOT_CONFIGURED") {
      return "尚未配置大模型，请在 backend/.env 中填写 LLM_BASE_URL 与 LLM_MODEL";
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
    const [draft, list] = await Promise.all([
      apiGetPaper(id),
      apiListPaperSections(id),
    ]);
    current.value = draft;
    sections.value = list;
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
    ElMessage.success("已创建，六章框架已预置");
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

const totalChars = computed(() =>
  sections.value.reduce((sum, s) => sum + sectionCharCount(s), 0),
);

onMounted(loadDrafts);
</script>

<template>
  <div class="paper-page">
    <!-- 左：草稿列表 -->
    <aside class="paper-side">
      <header class="paper-side__head">
        <h2>论文草稿</h2>
        <el-button type="primary" size="small" @click="createVisible = true">
          新建
        </el-button>
      </header>

      <div v-loading="listLoading" class="paper-side__list">
        <EmptyState
          v-if="!listLoading && drafts.length === 0"
          description="还没有论文草稿"
          hint="点右上角「新建」，系统会自动预置摘要/引言/方法/结果/讨论/结论六章"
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
        <header class="paper-head">
          <div class="paper-head__main">
            <h1 class="paper-head__title">{{ current.title }}</h1>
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
        </header>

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
              </div>
              <div class="section-editor__actions">
                <el-button
                  size="small"
                  :loading="generating"
                  :disabled="!activeSection || activeSection.section_kind === 'references'"
                  @click="generateCurrent"
                >
                  {{ generating ? "生成中…" : "生成这一章" }}
                </el-button>
                <el-button
                  size="small"
                  type="primary"
                  :loading="saving"
                  :disabled="!editorDirty"
                  @click="saveSection"
                >
                  {{ editorDirty ? "保存" : "已保存" }}
                </el-button>
              </div>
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

            <el-input
              v-model="editorContent"
              type="textarea"
              class="section-editor__input"
              :autosize="{ minRows: 16, maxRows: 40 }"
              placeholder="这一章还没有内容。可以点「生成这一章」得到初稿，也可以直接手写。"
              @input="onEditorInput"
            />
          </div>
        </div>
      </div>
    </section>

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
  </div>
</template>

<style scoped>
.paper-page {
  display: flex;
  gap: 16px;
  height: 100%;
  min-height: 0;
}

/* ---- 左侧草稿列表 ---- */
.paper-side {
  width: 264px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: var(--scia-surface, #ffffff);
  border: 1px solid var(--scia-border, #e5e6eb);
  border-radius: 10px;
  overflow: hidden;
}

.paper-side__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border-bottom: 1px solid var(--scia-border, #e5e6eb);
}

.paper-side__head h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--scia-text-title, #1d2129);
}

.paper-side__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px;
}

.paper-side__foot {
  padding: 8px 14px;
  border-top: 1px solid var(--scia-border, #e5e6eb);
  font-size: 12px;
  color: var(--scia-text-disabled, #86909c);
}

.draft-card {
  display: block;
  width: 100%;
  text-align: left;
  padding: 10px 12px;
  margin-bottom: 6px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  cursor: pointer;
  transition: background-color 160ms ease, border-color 160ms ease;
  font-family: inherit;
}

.draft-card:hover {
  background: #f7f8fa;
}

.draft-card--active {
  background: #e8f3ff;
  border-color: var(--scia-primary, #2563eb);
}

.draft-card__title {
  font-size: 13px;
  font-weight: 500;
  color: var(--scia-text-title, #1d2129);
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
  color: var(--scia-text-secondary, #4e5969);
  margin-bottom: 6px;
}

.draft-card__status {
  padding: 1px 6px;
  border-radius: 4px;
  background: #f2f3f5;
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
  color: var(--scia-text-disabled, #86909c);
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
  border: 1px solid var(--scia-border, #e5e6eb);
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
  border-bottom: 1px solid var(--scia-border, #e5e6eb);
}

.paper-head__title {
  margin: 0 0 8px;
  font-size: 16px;
  font-weight: 600;
  color: var(--scia-text-title, #1d2129);
  line-height: 1.4;
}

.paper-head__meta {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: var(--scia-text-secondary, #4e5969);
  flex-wrap: wrap;
}

.paper-columns {
  flex: 1;
  min-height: 0;
  display: flex;
}

.section-tree {
  width: 168px;
  flex-shrink: 0;
  border-right: 1px solid var(--scia-border, #e5e6eb);
  overflow-y: auto;
  padding: 8px;
}

.section-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  text-align: left;
  padding: 8px 10px;
  margin-bottom: 4px;
  border: none;
  border-radius: 6px;
  background: transparent;
  cursor: pointer;
  font-family: inherit;
  transition: background-color 160ms ease;
}

.section-item:hover {
  background: #f7f8fa;
}

.section-item--active {
  background: #e8f3ff;
}

.section-item__title {
  font-size: 13px;
  color: var(--scia-text-title, #1d2129);
  font-weight: 500;
}

.section-item--empty .section-item__title {
  color: var(--scia-text-secondary, #4e5969);
  font-weight: 400;
}

.section-item__count {
  font-size: 11px;
  color: var(--scia-text-disabled, #86909c);
}

.section-editor {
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
  color: var(--scia-text-title, #1d2129);
}

.section-editor__rev {
  margin-left: 8px;
  font-size: 11px;
  font-weight: 400;
  color: var(--scia-text-disabled, #86909c);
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

@media (max-width: 900px) {
  .paper-page {
    flex-direction: column;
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
    border-bottom: 1px solid var(--scia-border, #e5e6eb);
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
</style>
