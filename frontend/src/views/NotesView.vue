<script setup lang="ts">
/**
 * 文献笔记列表（F1）。
 *
 * ## 这一页解决什么
 *
 * 之前笔记只有两个入口：文献精读页的「我的痕迹」抽屉（只能在那一篇的上下文里看），
 * 和问答页的回答下方「存为笔记」。**没有一页能回答「我这一年读了什么、想了什么」** ——
 * 而笔记是这套系统里唯一完全属于用户自己的东西（不像文献有可见性、不像论文有审稿）。
 *
 * ## 数据从接口拉，不走 utils/notes.ts 缓存
 *
 * `utils/notes.ts` 的缓存是给痕迹条用的：它把结果按 `documentId` 拆开，
 * 只服务「这篇有多少条」这种同步读取。列表页需要完整列表 + 标题 + 搜索，
 * 用它反而要再摊平回来，且拿不到后端算好的 `document_title`。
 *
 * ## 不做客户端分页
 *
 * 后端上限 200 条（`MY_NOTES_LIMIT`）。一学期认真读的量就在这个数量级，
 * 再加一层分页会把「我积累了多少」这个唯一价值变成「第一页有多少」。
 * 真被截断时页面顶部会显示一行提示 —— 不静默截断。
 */
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { apiListAllNotes, type ApiNoteWithDoc } from "@/api/notes";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";
import { formatDateTime } from "@/utils/format";
import {
  filterNotes,
  groupByDocument,
  isExcerpt,
  isFiltering,
  locatorOf,
  noteTitle,
  type NoteKind,
  type NoteSort,
} from "@/utils/noteFilter";

const route = useRoute();
const router = useRouter();

const notes = ref<ApiNoteWithDoc[]>([]);
const loading = ref(false);
const loadError = ref("");
const keyword = ref("");
const kind = ref<NoteKind>("all");
const docFilter = ref("");
const sortBy = ref<NoteSort>("updated");

/** 后端上限。拉到这个数说明可能被截断，要提示。 */
const LIMIT = 200;

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) return error.message || fallback;
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}

async function load(): Promise<void> {
  loading.value = true;
  loadError.value = "";
  try {
    notes.value = await apiListAllNotes(LIMIT);
  } catch (error) {
    loadError.value = messageOf(error, "加载笔记失败");
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  void load();
  // 从详情页删除后 `?refresh=` 会变，回列表要重新拉 ——
  // 否则删掉的那条还挂在列表里，点进去是 404。
  if (typeof route.query.doc === "string") {
    docFilter.value = route.query.doc;
  }
});

/** 正文摘要：卡片上最多给两行，够判断「是不是我要找的那条」。 */
function excerptOf(note: ApiNoteWithDoc): string {
  const text = note.content.replace(/\s+/g, " ").trim();
  return text.length > 140 ? `${text.slice(0, 140)}…` : text;
}

/** 按文献分组：轴的「按文献看」那一组。 */
const byDocument = computed(() => groupByDocument(notes.value));

const excerptCount = computed(() => notes.value.filter(isExcerpt).length);
const qaCount = computed(() => notes.value.length - excerptCount.value);

/** 有没有在做筛选。决定空态说「还没有笔记」还是「没筛到」，也决定「清除筛选」显不显示。 */
const filtering = computed(() =>
  isFiltering({
    keyword: keyword.value,
    kind: kind.value,
    documentId: docFilter.value,
  }),
);

const visible = computed<ApiNoteWithDoc[]>(() =>
  filterNotes(notes.value, {
    keyword: keyword.value,
    kind: kind.value,
    documentId: docFilter.value,
    sort: sortBy.value,
  }),
);

/** 可能被截断：拉到的条数正好等于上限。 */
const truncated = computed(() => notes.value.length >= LIMIT);

function selectDoc(id: string): void {
  docFilter.value = docFilter.value === id ? "" : id;
}

function resetFilters(): void {
  keyword.value = "";
  kind.value = "all";
  docFilter.value = "";
}

function openNote(note: ApiNoteWithDoc): void {
  void router.push(`/notes/${note.id}`);
}

function openDocument(note: ApiNoteWithDoc): void {
  // 到文献库按标题搜这篇 —— 精读页按 id 打开需要 readerId 参数，
  // 而文献库接收 `q`，这条路在两个页面都成立。
  void router.push({ path: "/library", query: { q: note.document_title } });
}

/** 路由 query 变化时同步筛选（顶栏「我的痕迹」可能带 doc 过来）。 */
watch(
  () => route.query.doc,
  (next) => {
    docFilter.value = typeof next === "string" ? next : "";
  },
);
</script>

<template>
  <div class="notes-page axis-host">
    <div class="axis-page">
      <aside class="axis-rail">
        <div class="axis-rail__inner">
          <!-- 轴：标题 / 搜索 / 类型 / 按文献 / 读数 -->
          <PageShell
            skeleton="axis"
            title="文献笔记"
            hint="阅读摘录与问答沉淀都在这里。按文献、按类型找，或直接搜内容"
          />

          <div class="axis-group">
            <p class="axis-label">搜索</p>
            <el-input
              v-model="keyword"
              size="small"
              placeholder="标题 / 正文 / 批注"
              clearable
            />
          </div>

          <div class="axis-group">
            <p class="axis-label">类型</p>
            <button
              type="button"
              class="axis-item"
              :class="{ 'is-active': kind === 'all' }"
              :aria-pressed="kind === 'all'"
              @click="kind = 'all'"
            >
              <span class="axis-item__name">全部</span>
              <span class="axis-item__count">{{ notes.length }}</span>
            </button>
            <button
              type="button"
              class="axis-item"
              :class="{ 'is-active': kind === 'excerpt' }"
              :aria-pressed="kind === 'excerpt'"
              @click="kind = 'excerpt'"
            >
              <span class="axis-item__name">阅读摘录</span>
              <span class="axis-item__count">{{ excerptCount }}</span>
            </button>
            <button
              type="button"
              class="axis-item"
              :class="{ 'is-active': kind === 'qa' }"
              :aria-pressed="kind === 'qa'"
              @click="kind = 'qa'"
            >
              <span class="axis-item__name">问答沉淀</span>
              <span class="axis-item__count">{{ qaCount }}</span>
            </button>
          </div>

          <!-- 按文献：只有 1 篇时不渲染 —— 一项的「筛选」没有意义，
               反而占掉轴里已经紧张的高度。 -->
          <div v-if="byDocument.length > 1" class="axis-group">
            <p class="axis-label">按文献</p>
            <button
              v-for="doc in byDocument.slice(0, 12)"
              :key="doc.id"
              type="button"
              class="axis-item"
              :class="{ 'is-active': docFilter === doc.id }"
              :aria-pressed="docFilter === doc.id"
              :title="doc.title"
              @click="selectDoc(doc.id)"
            >
              <span class="axis-item__name">{{ doc.title }}</span>
              <span class="axis-item__count">{{ doc.count }}</span>
            </button>
            <p v-if="byDocument.length > 12" class="axis-meter">
              还有 {{ byDocument.length - 12 }} 篇没列出（用搜索更快）
            </p>
          </div>

          <div class="axis-foot">
            <p class="axis-foot__count">
              共 {{ visible.length }} 条<template v-if="filtering">（已筛选）</template>
              · {{ byDocument.length }} 篇文献
            </p>
          </div>
        </div>
      </aside>

      <div class="axis-face">
        <div class="face-bar">
          <el-select v-model="sortBy" size="small" class="face-bar__select">
            <el-option label="最近更新" value="updated" />
            <el-option label="最近创建" value="created" />
          </el-select>
          <span class="notes-hint">点一条打开详情，可改标题与批注</span>
          <div class="face-bar__spacer"></div>
          <el-button v-if="filtering" size="small" text @click="resetFilters">
            清除筛选
          </el-button>
        </div>

        <div v-loading="loading" class="face-body notes-body">
          <p v-if="loadError" class="notes-error">
            {{ loadError }}
            <el-button link type="primary" size="small" @click="load">重试</el-button>
          </p>

          <!-- 截断提示：200 条这个上限是设计选择（不分页），
               但「只显示了一部分」必须让用户知道，否则会以为后半年的笔记丢了。 -->
          <p v-if="truncated && !loadError" class="notes-truncated">
            只显示最近的 {{ LIMIT }} 条（后端上限）。更早的笔记请用搜索或按文献筛选。
          </p>

          <EmptyState
            v-if="!loading && visible.length === 0 && !loadError"
            :description="
              filtering
                ? '没有符合条件的笔记'
                : '还没有笔记'
            "
            :hint="
              filtering
                ? '换个关键词，或点「清除筛选」看全部'
                : '在文献精读页选中一段存摘录，或在问答页把回答存为笔记，都会出现在这里'
            "
            tone="document"
            :fill="true"
          />

          <article
            v-for="note in visible"
            :key="note.id"
            class="note-card"
            tabindex="0"
            role="button"
            @click="openNote(note)"
            @keydown.enter="openNote(note)"
          >
            <header class="note-card__head">
              <h2 class="note-card__title">{{ noteTitle(note) }}</h2>
              <span class="note-card__kind">
                {{ isExcerpt(note) ? "摘录" : "问答" }}
              </span>
              <span class="note-card__locator">{{ locatorOf(note) }}</span>
            </header>

            <p class="note-card__body">{{ excerptOf(note) }}</p>

            <!-- 批注用左侧竖线区分：它是「我说的」，与摘录原文必须一眼可辨 -->
            <p v-if="note.comment" class="note-card__comment">{{ note.comment }}</p>

            <footer class="note-card__foot">
              <button
                type="button"
                class="note-card__source"
                :title="`去文献库找《${note.document_title}》`"
                @click.stop="openDocument(note)"
              >
                {{ note.document_title || "（未知文献）" }}
              </button>
              <span class="note-card__time">{{ formatDateTime(note.created_at) }}</span>
            </footer>
          </article>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 布局归 .axis-page（全局骨架）。这里只留宽度上限，不写 display:flex ——
   scoped 带 [data-v]，特异性高于 .axis-page，会把 grid 覆盖回 flex，
   轴和面变成上下堆叠。 */
.notes-page {
  max-width: 1440px;
  margin-inline: auto;
}

/* 面里唯一滚动区。不写 calc(100vh - N)：这个页面嵌在 layout 里，
   高度由 .axis-page 的 grid 给定，写死视口高度会让底部被裁掉。 */
.notes-body {
  overflow-y: auto;
  padding-right: 4px;
}

.notes-hint {
  font-size: var(--fs-label);
  color: var(--ink-400);
}

.notes-error {
  margin: 12px 0;
  font-size: var(--fs-label);
  color: var(--ink-900);
}

.notes-truncated {
  margin: 8px 0 0;
  padding: 6px 0;
  border-top: 1px solid var(--rule);
  border-bottom: 1px solid var(--rule);
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

/* 笔记卡片：无边框无底色，靠墨线与留白分组（v2 的 .page-card 同口径） */
.note-card {
  padding: 14px 0;
  border-bottom: 1px solid var(--rule);
  cursor: pointer;
}

/* hover 只给标题加下划线，不加底色。
   底色要留左右 8px 才不会贴边，而负 margin 在滚动容器里会引出横向滚动；
   加 padding 又让卡片内容与 face-bar 不对齐。「一条下划线」零布局风险，
   且它与「这一整块可以点」的语义一致 —— 下划线本来就是纸上的东西。 */
.note-card:hover .note-card__title {
  text-decoration: underline;
  text-underline-offset: 3px;
  text-decoration-color: var(--rule-strong);
}

.note-card:focus-visible {
  outline: 1px solid var(--ink-900);
  outline-offset: 2px;
}

.note-card__head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.note-card__title {
  margin: 0;
  font-size: var(--fs-body);
  font-weight: var(--fw-bold);
  color: var(--ink-900);
  overflow-wrap: anywhere;
}

.note-card__kind,
.note-card__locator {
  font-size: var(--fs-micro);
  color: var(--ink-400);
  letter-spacing: 0.08em;
}

.note-card__body {
  margin: 6px 0 0;
  font-size: var(--fs-label);
  line-height: 1.75;
  color: var(--ink-600);
  overflow-wrap: anywhere;
}

.note-card__comment {
  margin: 8px 0 0;
  padding-left: 10px;
  border-left: 2px solid var(--rule-strong);
  font-size: var(--fs-label);
  line-height: 1.7;
  color: var(--ink-600);
  overflow-wrap: anywhere;
}

.note-card__foot {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-top: 8px;
  flex-wrap: wrap;
}

/* 来源文献是个按钮（能跳到文献库），但视觉上要像文字链接 ——
   做成 el-button 会在每条笔记里多一个矩形，20 条就是 20 个框。 */
.note-card__source {
  max-width: 100%;
  padding: 0;
  border: 0;
  background: none;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-600);
  text-align: left;
  text-decoration: underline;
  text-decoration-color: var(--rule);
  text-underline-offset: 3px;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.note-card__source:hover {
  text-decoration-color: var(--ink-900);
  color: var(--ink-900);
}

.note-card__time {
  margin-left: auto;
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
}

/* 窄屏（<1180）：轴收到顶部，面回到自然高度。
   与 LibraryView / SubmissionView 同一断点口径。 */
@media (max-width: 1180px) {
  .notes-body {
    overflow: visible;
    padding-right: 0;
  }
}
</style>
