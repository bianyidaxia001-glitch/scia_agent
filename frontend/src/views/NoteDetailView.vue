<script setup lang="ts">
/**
 * 单条笔记详情（F1）。
 *
 * ## 这一页存在的理由
 *
 * 笔记原来只能在「我的痕迹」抽屉里看 —— 那是**某篇文献的上下文里**的一个侧栏，
 * 关掉页面就没了。而笔记的价值恰恰在「过两个月回来找」：
 * 那时手上只有一条链接（或从列表点进来），需要一页能独立打开的东西。
 *
 * ## 正文为什么不能改
 *
 * 后端 `PATCH /library/notes/{id}` 只开放 `title` 与 `comment`（见 `NoteUpdate`
 * 与 `update_note` 的说明）：正文一改，段落号 / 页码锚点就对不上，这条摘录会
 * **安静地指向另一段**。所以这一页不提供正文编辑框，而是明写「要改正文请删了重摘」。
 *
 * 这条限制不是懒 —— 它挡住的是「看起来对、实际指错」这一类最难发现的数据问题。
 */
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { apiDeleteNote, apiGetNote, apiUpdateNote, type ApiNoteWithDoc } from "@/api/notes";
import { ApiRequestError } from "@/api/http";
import PageShell from "@/components/PageShell.vue";
import { formatDateTime } from "@/utils/format";

const route = useRoute();
const router = useRouter();

const note = ref<ApiNoteWithDoc | null>(null);
const loading = ref(false);
const loadError = ref("");
const saving = ref(false);
const editing = ref(false);
const draftTitle = ref("");
const draftComment = ref("");

const noteId = computed(() => String(route.params.id ?? ""));

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) return error.message || fallback;
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}

async function load(): Promise<void> {
  if (noteId.value === "") {
    loadError.value = "链接里缺少笔记编号";
    return;
  }
  loading.value = true;
  loadError.value = "";
  try {
    note.value = await apiGetNote(noteId.value);
    draftTitle.value = note.value.title ?? "";
    draftComment.value = note.value.comment ?? "";
  } catch (error) {
    note.value = null;
    loadError.value = messageOf(error, "这条笔记打不开（可能已被删除）");
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  void load();
});

/** 详情页之间直接跳（比如从一条笔记的引用跳到另一条）时也要重拉。 */
watch(noteId, () => {
  editing.value = false;
  void load();
});

const isExcerpt = computed(
  () => note.value !== null && (note.value.paragraph_index !== null || note.value.page !== null),
);

/** 定位文案：页码与段落号是两套坐标系，文案里必须区分开。 */
const locator = computed(() => {
  if (note.value === null) return "";
  if (note.value.page !== null) return `PDF 第 ${note.value.page} 页`;
  if (note.value.paragraph_index !== null) return `第 ${note.value.paragraph_index + 1} 段`;
  return "问答沉淀（没有原文定位）";
});

/** 标题为空时退回默认标题，与列表页同一口径。 */
const displayTitle = computed(() => note.value?.title?.trim() || "（无标题笔记）");

function startEdit(): void {
  draftTitle.value = note.value?.title ?? "";
  draftComment.value = note.value?.comment ?? "";
  editing.value = true;
}

function cancelEdit(): void {
  editing.value = false;
  draftTitle.value = note.value?.title ?? "";
  draftComment.value = note.value?.comment ?? "";
}

async function save(): Promise<void> {
  if (note.value === null) return;
  saving.value = true;
  try {
    // `comment` 传空串表示「清空批注但保留条目」（后端约定，见 NoteUpdate）。
    // 不能传 null —— 那是「不改这一项」，清空会失效。
    const updated = await apiUpdateNote(note.value.id, {
      title: draftTitle.value.trim(),
      comment: draftComment.value,
    });
    /* 只合并 title / comment，**不能整体替换**。
     *
     * PATCH 返回的是 `NotePublic`（不带 `document_title`）—— 这是后端的
     * 有意设计：按文献查的接口不需要重复告诉你「属于哪篇」。
     * 但这一页要显示来源文献，整体替换会让「来自《XX》」那一行变成空串，
     * 而接口 200、无报错。 */
    note.value = {
      ...note.value,
      title: updated.title,
      comment: updated.comment,
      updated_at: updated.updated_at,
    };
    editing.value = false;
  } catch (error) {
    loadError.value = messageOf(error, "保存失败");
  } finally {
    saving.value = false;
  }
}

async function remove(): Promise<void> {
  if (note.value === null) return;
  saving.value = true;
  try {
    await apiDeleteNote(note.value.id);
    await router.push("/notes");
  } catch (error) {
    loadError.value = messageOf(error, "删除失败");
  } finally {
    saving.value = false;
  }
}

function backToList(): void {
  void router.push("/notes");
}

function openDocument(): void {
  if (note.value === null) return;
  void router.push({ path: "/library", query: { q: note.value.document_title } });
}
</script>

<template>
  <div class="note-detail">
    <PageShell
      :title="displayTitle"
      eyebrow="收集"
      :hint="note ? `${locator} · 创建于 ${formatDateTime(note.created_at)}` : '单条笔记'"
      :loading="loading"
      :error="loadError"
      :on-retry="load"
      error-hint="这条笔记可能已被删除，或链接里的编号不对。"
      :primary="{
        key: 'edit',
        label: '改标题与批注',
        onClick: startEdit,
        disabled: note === null || editing,
      }"
      :actions="[{ key: 'doc', label: '看原文', onClick: openDocument, disabled: note === null }]"
    />

    <!-- 返回列表做成正文上方的文字链接，不占页头按钮位：
         页头只有一个主任务（改标题与批注），「返回」是导航不是动作。
         用 router.push 而不是 history.back —— 从外部链接直接进来时
         back 会退出站点。 -->
    <p class="note-back">
      <button type="button" class="note-back__link" @click="backToList">
        ← 返回笔记列表
      </button>
    </p>

    <div v-if="note && !loading" class="note-detail__body">
      <!-- 来源：一条笔记脱离文献就没有意义，所以这一行放在正文之前 -->
      <p class="note-source">
        来自
        <button type="button" class="note-source__link" @click="openDocument">
          《{{ note.document_title || "未知文献" }}》
        </button>
        <span class="note-source__kind">{{ isExcerpt ? "阅读摘录" : "问答沉淀" }}</span>
      </p>

      <section class="note-block">
        <p class="note-block__label">
          {{ isExcerpt ? "摘录原文" : "回答正文" }}
          <span class="note-block__meta">{{ note.content.length }} 字</span>
        </p>
        <p class="note-block__text">{{ note.content }}</p>
      </section>

      <section v-if="!editing" class="note-block">
        <p class="note-block__label">我的批注</p>
        <p v-if="note.comment" class="note-block__comment">{{ note.comment }}</p>
        <p v-else class="note-block__empty">还没有批注。点上方「改标题与批注」写一句。</p>
      </section>

      <section v-else class="note-block">
        <p class="note-block__label">编辑</p>
        <label class="note-field">
          <span class="note-field__label">标题</span>
          <el-input v-model="draftTitle" maxlength="200" show-word-limit size="small" />
        </label>
        <label class="note-field">
          <span class="note-field__label">批注</span>
          <el-input
            v-model="draftComment"
            type="textarea"
            :rows="4"
            maxlength="4000"
            show-word-limit
            placeholder="留空表示只保留摘录、不写批注"
          />
        </label>
        <div class="note-edit-actions">
          <el-button size="small" :disabled="saving" @click="cancelEdit">取消</el-button>
          <el-button size="small" type="primary" :loading="saving" @click="save">
            保存
          </el-button>
        </div>
      </section>

      <!-- 锚点信息：解释「这条摘录能跳回原文哪一处」。
           不显示的话用户不知道为什么有的笔记能定位、有的不能。 -->
      <section v-if="isExcerpt" class="note-block">
        <p class="note-block__label">原文定位</p>
        <p class="note-block__hint">
          {{ locator }}。摘录正文不可修改 —— 一改锚点就对不上，
          这条笔记会安静地指向另一段。要换内容请回原文重新摘一条。
        </p>
      </section>

      <!-- 引用快照：问答沉淀才有，来自当时那次回答 -->
      <section v-if="note.citations.length > 0" class="note-block">
        <p class="note-block__label">当时的引用（{{ note.citations.length }} 条）</p>
        <ul class="note-cites">
          <li v-for="(cite, index) in note.citations" :key="index" class="note-cites__item">
            {{ (cite as Record<string, unknown>).document_title || "（无标题）" }}
            <span v-if="(cite as Record<string, unknown>).snippet" class="note-cites__snippet">
              {{ (cite as Record<string, unknown>).snippet }}
            </span>
          </li>
        </ul>
      </section>

      <footer class="note-foot">
        <span class="note-foot__time">
          创建 {{ formatDateTime(note.created_at) }}<template
            v-if="note.updated_at !== note.created_at"
          >，最后改于 {{ formatDateTime(note.updated_at) }}</template>
        </span>
        <div class="note-foot__spacer"></div>
        <el-button size="small" link type="danger" :loading="saving" @click="remove">
          删除这条笔记
        </el-button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.note-detail {
  max-width: 820px;
  margin-inline: auto;
  /* 根容器不写 padding：.layout__main 已给 24px（v2 硬约束） */
}

.note-detail__body {
  margin-top: 20px;
}

.note-back {
  margin: 12px 0 0;
}

.note-back__link {
  padding: 0;
  border: 0;
  background: none;
  font-family: inherit;
  font-size: var(--fs-label);
  color: var(--ink-400);
  cursor: pointer;
}

.note-back__link:hover {
  color: var(--ink-900);
}

.note-source {
  margin: 0 0 20px;
  font-size: var(--fs-label);
  color: var(--ink-400);
}

.note-source__link {
  padding: 0;
  border: 0;
  background: none;
  font-family: inherit;
  font-size: inherit;
  color: var(--ink-900);
  text-decoration: underline;
  text-decoration-color: var(--rule);
  text-underline-offset: 3px;
  cursor: pointer;
}

.note-source__link:hover {
  text-decoration-color: var(--ink-900);
}

.note-source__kind {
  margin-left: 10px;
  letter-spacing: 0.08em;
}

/* 区块靠「墨线 + 留白」分组，不用卡片（v2 轴—面口径） */
.note-block {
  padding: 16px 0;
  border-top: 1px solid var(--rule);
}

.note-block__label {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 10px;
  font-size: var(--fs-micro);
  letter-spacing: 0.12em;
  color: var(--ink-400);
}

.note-block__meta {
  margin-left: auto;
  font-family: var(--ff-num);
  font-variant-numeric: tabular-nums;
}

/* 17px 是 v2 的「阅读正文」档。笔记正文属于长文阅读，
   不用 13.5px 档 —— 那一档是表格与列表主体的尺寸，读 3000 字会累。 */
.note-block__text {
  margin: 0;
  font-size: 17px;
  line-height: 1.85;
  color: var(--ink-900);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* 批注是我说的话，用左侧竖线与摘录原文区分 —— 两者混在一起时，
   过两个月回来分不清哪句是作者写的、哪句是我写的。 */
.note-block__comment {
  margin: 0;
  padding-left: 12px;
  border-left: 2px solid var(--rule-strong);
  font-size: var(--fs-body);
  line-height: 1.85;
  color: var(--ink-600);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.note-block__empty,
.note-block__hint {
  margin: 0;
  font-size: var(--fs-label);
  line-height: 1.8;
  color: var(--ink-400);
}

.note-field {
  display: block;
  margin-bottom: 14px;
}

.note-field__label {
  display: block;
  margin-bottom: 6px;
  font-size: var(--fs-label);
  color: var(--ink-600);
}

.note-edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.note-cites {
  margin: 0;
  padding: 0 0 0 16px;
  font-size: var(--fs-label);
  line-height: 1.8;
  color: var(--ink-600);
}

.note-cites__item + .note-cites__item {
  margin-top: 6px;
}

.note-cites__snippet {
  display: block;
  margin-top: 2px;
  color: var(--ink-400);
}

.note-foot {
  display: flex;
  align-items: center;
  gap: 12px;
  padding-top: 16px;
  border-top: 1px solid var(--rule);
  flex-wrap: wrap;
}

.note-foot__time {
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
}

.note-foot__spacer {
  margin-left: auto;
}
</style>
