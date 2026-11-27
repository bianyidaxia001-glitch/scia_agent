<script setup lang="ts">
/**
 * 工作页「我的痕迹」：40px 痕迹条 + 320px 抽屉。
 *
 * ## 这是什么
 *
 * 学生与导师的差别不是权限，是「我要动手改」和「我要判断行不行」。
 * 但五个主流程页（检索/选题/文献库/文献处理/IDR）目前都没有「我的」这一层 ——
 * 读完的摘录、导师的意见、自己改过的痕迹，全都不在页面上。
 *
 * 这个组件就是那一层。它的位置换过一次方案：
 *
 * - 原方案：工作页常驻右栏 256px
 * - **现在：顶部 40px 条 + 按需抽屉**
 *
 * 换的理由是几何上放不下 —— 1280 下内容宽 1016，文献处理页本身已是
 * 「左列表 + 中 PDF + 译文」三栏，再切 320 只剩 680，PDF 装不下；
 * 而且每页常驻右栏会让每页都内部滚动，直接撞「只有文献处理页允许页内滚动」。
 *
 * ## 为什么导师端整组不渲染（不是收起）
 *
 * 这是「学生端不是导师端子集」最硬的可视证据。收起会留一个"本来有东西"的暗示，
 * 渲染再置灰更是承认"有内容但不给你看"，反而招来"能不能申请看"的追问。
 * 不渲染 = 这本来就是他的地方。
 *
 * ## 无障碍
 *
 * 抽屉是浮层，必须满足：打开时焦点移入首项、`Esc` 关闭、关闭后焦点回到触发元素。
 * 漏了任何一条，键盘/读屏用户会"消失在遮罩后面"。
 */

import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";

import { apiListIdeas } from "@/api/ideas";
import { apiMentorInbox } from "@/api/mentor";
import { apiAddCitation, apiListPapers } from "@/api/papers";
import { useAuthStore } from "@/stores/auth";
import type { MentorFeedback } from "@/types/api";
import { formatDateTime } from "@/utils/format";
import {
  loadAnchor,
  saveAnchor,
  type FeedbackAnchor,
} from "@/utils/feedbackAnchor";
import { appendToWhy, MAX_FIELD } from "@/utils/ideaArg";
import {
  listNotes,
  listNotesByDoc,
  removeNote,
  subscribeNotes,
  updateNoteComment,
  type DocNote,
} from "@/utils/notes";

interface Props {
  /**
   * 当前文献 id。传了才允许「记一条」——
   * 摘录必须自带出处，没有文献归属的笔记等于便签，不如不做。
   */
  documentId?: string;
  /** 当前文献标题，写进笔记快照 */
  documentTitle?: string;
  /**
   * 可选：当前论文的章节列表。
   *
   * 传了才允许把导师意见锚定到某一章 —— 只有论文页有章节，
   * 其他页面（检索/文献库/IDR）传空就行。
   */
  sections?: { id: string; title: string }[];
}

const props = withDefaults(defineProps<Props>(), {
  documentId: "",
  documentTitle: "",
  sections: () => [],
});

const auth = useAuthStore();

/**
 * 只有学生端渲染。管理端、导师端、未登录一律不渲染整组。
 * 注意是 v-if 而不是样式隐藏 —— 见文件头注释。
 */
const visible = computed<boolean>(() => auth.user?.role === "member");

const drawerOpen = ref(false);
const activeTab = ref<"notes" | "feedback" | "history">("notes");
const triggerRef = ref<HTMLElement | null>(null);
const drawerRef = ref<HTMLElement | null>(null);

/* ---------------- 笔记 ---------------- */

const notes = ref<DocNote[]>([]);

function reloadNotes(): void {
  // 有 documentId 时只看这篇；没有则看全部（痕迹条要显示总积累）
  notes.value = props.documentId === "" ? listNotes() : listNotesByDoc(props.documentId);
}

let unsubscribe: (() => void) | null = null;
onMounted(() => {
  reloadNotes();
  unsubscribe = subscribeNotes(reloadNotes);
  void loadFeedback();
});
onBeforeUnmount(() => {
  unsubscribe?.();
});

watch(() => props.documentId, reloadNotes);

/** 按天分组，给「历史」tab 用。 */
const notesByDay = computed<{ day: string; items: DocNote[] }[]>(() => {
  const groups = new Map<string, DocNote[]>();
  for (const note of notes.value) {
    const day = note.createdAt.slice(0, 10);
    const bucket = groups.get(day);
    if (bucket === undefined) {
      groups.set(day, [note]);
    } else {
      bucket.push(note);
    }
  }
  return [...groups.entries()]
    .map(([day, items]) => ({ day, items }))
    .sort((a, b) => b.day.localeCompare(a.day));
});

function dropNote(note: DocNote): void {
  if (!removeNote(note.id)) {
    ElMessage.error("删除失败，请重试");
    return;
  }
  ElMessage.success("已删除这条摘录");
}

/** 就地改批注。用 prompt 是为了不引入第二套编辑态 —— 见下方 openCommentEditor */
function editComment(note: DocNote): void {
  const next = window.prompt("批注（留空表示只保留摘录）", note.comment);
  if (next === null) {
    return;
  }
  if (!updateNoteComment(note.id, next)) {
    ElMessage.error("保存失败，请重试");
    return;
  }
  ElMessage.success(next.trim() === "" ? "已清空批注" : "批注已保存");
}

/* ---------------- 摘录的去处（P0 缺口补齐）----------------
 *
 * ## 原来缺的是什么
 *
 * 摘录之前只能「存 / 改批注 / 删」—— 读完留下了东西，但用不出去。
 * 方案对这一步的要求是「一键贴进论文引用池与 IDR 理由」，
 * 否则「把读过变成能引用」只完成了一半。
 *
 * ## 三个去处为什么这样分
 *
 * - **复制**：摘录最常见用途是贴进 Word/微信跟导师说「你看这段」，
 *   所以复制的是「引文 + 出处」一整句，不是光秃秃的正文。
 * - **→论文**：后端引用池按「文献」为单位（document_id），
 *   所以这里做的是把这个**出处**加入某篇草稿的引用池，参考文献章会自动重排。
 *   **不把摘录塞进正文** —— 正文怎么写是学生的事，替他插一段等于代笔。
 * - **→IDR**：追加到那条 IDR 的「我的理由」。理由本来就要引经据典，
 *   而「怎么验证」「为什么否掉它」是学生自己的判断，不该被别人的话填满。
 */
type UseMode = "paper" | "idea";

const useOpen = ref(false);
const useMode = ref<UseMode>("paper");
const useNote = ref<DocNote | null>(null);
const useLoading = ref(false);
const useSaving = ref(false);

const paperOptions = ref<{ id: string; title: string }[]>([]);
const ideaOptions = ref<{ id: string; title: string }[]>([]);
const pickedPaperId = ref("");
const pickedIdeaId = ref("");

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message !== "") {
    return error.message;
  }
  return fallback;
}

/** 统一的引文格式：引文 + 出处。复制和贴进 IDR 都用它，保证两处说法一致。 */
function excerptText(note: DocNote): string {
  const title = note.documentTitle === "" ? "未命名文献" : note.documentTitle;
  return `「${note.quote.trim()}」——《${title}》第 ${note.paragraphIndex + 1} 段`;
}

async function copyExcerpt(note: DocNote): Promise<void> {
  const text = excerptText(note);
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success("已复制引文（含出处）");
  } catch {
    // 非安全上下文（http 非 localhost）没有 clipboard API，退回老办法
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    if (ok) {
      ElMessage.success("已复制引文（含出处）");
    } else {
      ElMessage.error("复制失败，请手动选中");
    }
  }
}

async function openUse(note: DocNote, mode: UseMode): Promise<void> {
  useNote.value = note;
  useMode.value = mode;
  useOpen.value = true;
  useLoading.value = true;
  try {
    if (mode === "paper") {
      const page = await apiListPapers({ page: 1, page_size: 50 });
      paperOptions.value = page.items.map((item) => ({ id: item.id, title: item.title }));
      pickedPaperId.value = paperOptions.value[0]?.id ?? "";
    } else {
      const page = await apiListIdeas({ mine: true, page: 1, page_size: 50 });
      ideaOptions.value = page.items.map((item) => ({ id: item.id, title: item.title }));
      pickedIdeaId.value = ideaOptions.value[0]?.id ?? "";
    }
  } catch (error) {
    ElMessage.error(messageOf(error, "读取列表失败，请稍后重试"));
  } finally {
    useLoading.value = false;
  }
}

async function confirmUse(): Promise<void> {
  const note = useNote.value;
  if (note === null) return;

  if (useMode.value === "paper") {
    if (pickedPaperId.value === "") {
      ElMessage.warning("先选一篇论文");
      return;
    }
    useSaving.value = true;
    try {
      const result = await apiAddCitation(pickedPaperId.value, note.documentId);
      ElMessage.success(`已加入引用池（现 ${result.citations} 条），参考文献章已更新`);
      useOpen.value = false;
    } catch (error) {
      ElMessage.error(messageOf(error, "加入引用池失败"));
    } finally {
      useSaving.value = false;
    }
    return;
  }

  if (pickedIdeaId.value === "") {
    ElMessage.warning("先选一条 IDR");
    return;
  }
  const result = appendToWhy(pickedIdeaId.value, excerptText(note));
  if (!result.ok) {
    ElMessage.warning(`「我的理由」只剩 ${result.remaining} 字，先精简一点再贴`);
    return;
  }
  ElMessage.success(`已写入「我的理由」（现 ${result.chars} 字）`);
  useOpen.value = false;
}

/* ---------------- 导师意见 ---------------- */

const feedback = ref<MentorFeedback[]>([]);
const feedbackLoading = ref(false);

/** 待处理 = 还没标记「已办」的。读没读过不影响这个数 —— 学生要知道还有几件没动。 */
const pendingCount = computed<number>(() => feedback.value.filter((f) => f.done_at === null).length);

async function loadFeedback(): Promise<void> {
  if (!visible.value) {
    return;
  }
  feedbackLoading.value = true;
  try {
    const data = await apiMentorInbox();
    feedback.value = data.items;
    reloadAnchors();
  } catch {
    // 后端未启动 / 网络抖动：痕迹条少一个数字，不影响笔记功能
    feedback.value = [];
  } finally {
    feedbackLoading.value = false;
  }
}

/* ---------------- 意见锚定 ----------------
 *
 * 后端已有 status（待改/已改）和 student_reply（回执），
 * 「处理 → 回执」这两步其实早就有。缺的只有一环：**这条意见针对哪里**。
 *
 * 没这一环，学生改完只能说「我都改了」，说不出「第 3 条我改在摘要」。
 */
const anchors = reactive<Record<string, FeedbackAnchor>>({});
const pickingId = ref<string>("");

function reloadAnchors(): void {
  for (const item of feedback.value) {
    const a = loadAnchor(item.id);
    if (a === null) {
      delete anchors[item.id];
    } else {
      anchors[item.id] = a;
    }
  }
}

function startPick(feedbackId: string): void {
  pickingId.value = pickingId.value === feedbackId ? "" : feedbackId;
}

function pickSection(feedbackId: string, sectionId: string): void {
  const sec = props.sections.find((s) => s.id === sectionId);
  if (sec === undefined) {
    return;
  }
  const existing = anchors[feedbackId];
  // 一句备忘可选：不写也能锚，写了将来回执更有据
  const plan = window.prompt("这条你打算怎么改？（可留空）", existing?.plan ?? "");
  if (plan === null) {
    return;
  }
  const next: FeedbackAnchor = { sectionId: sec.id, sectionTitle: sec.title, plan };
  if (!saveAnchor(feedbackId, next)) {
    ElMessage.error("本地保存失败");
    return;
  }
  anchors[feedbackId] = next;
  pickingId.value = "";
  ElMessage.success(`已关联到「${sec.title}」`);
}

function dropAnchor(feedbackId: string): void {
  if (!saveAnchor(feedbackId, null)) {
    ElMessage.error("本地保存失败");
    return;
  }
  delete anchors[feedbackId];
  ElMessage.success("已解除关联");
}

/* ---------------- 抽屉开合与焦点管理 ---------------- */

async function openDrawer(tab: "notes" | "feedback" | "history" = "notes"): Promise<void> {
  activeTab.value = tab;
  drawerOpen.value = true;
  await nextTick();
  // 焦点移入抽屉首项：读屏用户需要知道"界面变了"
  const first = drawerRef.value?.querySelector<HTMLElement>(
    "button, [href], input, textarea, [tabindex]:not([tabindex='-1'])",
  );
  first?.focus();
}

function closeDrawer(): void {
  drawerOpen.value = false;
  // 焦点归还触发元素：否则键盘用户按完 Esc 焦点落到 body，得从头 Tab 一遍
  triggerRef.value?.focus();
}

function onKeydown(ev: KeyboardEvent): void {
  if (!drawerOpen.value) {
    return;
  }
  if (ev.key === "Escape") {
    ev.preventDefault();
    closeDrawer();
    return;
  }
  if (ev.key !== "Tab") {
    return;
  }
  // focus trap：抽屉是模态浮层，Tab 不该跑到背后页面去
  const root = drawerRef.value;
  if (root === null) {
    return;
  }
  const items = [
    ...root.querySelectorAll<HTMLElement>(
      "button:not([disabled]), [href], input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])",
    ),
  ];
  if (items.length === 0) {
    return;
  }
  const first = items[0];
  const last = items[items.length - 1];
  if (ev.shiftKey && document.activeElement === first) {
    ev.preventDefault();
    last.focus();
  } else if (!ev.shiftKey && document.activeElement === last) {
    ev.preventDefault();
    first.focus();
  }
}

onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));

/* ---------------- 展示辅助 ---------------- */

const noteCount = computed<number>(() => notes.value.length);

/** 摘录正文最多显示 3 行，长段落不撑爆抽屉 */
function preview(text: string): string {
  return text.length > 120 ? `${text.slice(0, 120)}…` : text;
}

const canRecord = computed<boolean>(() => props.documentId !== "");

function hintRecord(): void {
  if (canRecord.value) {
    openDrawer("notes");
    return;
  }
  ElMessage.info("到「文献辅助处理」页选中段落，就能存成摘录");
}
</script>

<template>
  <div v-if="visible" class="trace-wrap">
    <!-- 40px 痕迹条。不额外占一整行的高度预算：它替换的是各页标题下方的空白 -->
    <div class="trace-bar">
      <button
        ref="triggerRef"
        type="button"
        class="trace-bar__main"
        :aria-expanded="drawerOpen"
        aria-controls="work-trace-drawer"
        @click="openDrawer('notes')"
      >
        <span class="trace-bar__stat">
          <span class="trace-bar__num">{{ noteCount }}</span>
          <span class="trace-bar__label">条摘录</span>
        </span>
        <span class="trace-bar__dot" aria-hidden="true">·</span>
        <span class="trace-bar__stat">
          <span class="trace-bar__num">{{ pendingCount }}</span>
          <span class="trace-bar__label">件意见待处理</span>
        </span>
      </button>

      <button
        type="button"
        class="trace-bar__add"
        :class="{ 'trace-bar__add--off': !canRecord }"
        @click="hintRecord"
      >
        + 记一条
      </button>

      <button
        type="button"
        class="trace-bar__more"
        :aria-expanded="drawerOpen"
        aria-controls="work-trace-drawer"
        @click="openDrawer('notes')"
      >
        展开
        <span class="trace-bar__chev" aria-hidden="true">›</span>
      </button>
    </div>

    <!-- 遮罩：点空白处关闭 -->
    <div v-if="drawerOpen" class="trace-mask" @click="closeDrawer" />

    <aside
      v-if="drawerOpen"
      id="work-trace-drawer"
      ref="drawerRef"
      class="trace-drawer"
      role="dialog"
      aria-modal="true"
      aria-label="我的痕迹"
    >
      <header class="trace-drawer__head">
        <div class="trace-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            class="trace-tab"
            :class="{ 'trace-tab--on': activeTab === 'notes' }"
            :aria-selected="activeTab === 'notes'"
            @click="activeTab = 'notes'"
          >
            摘录
            <span class="trace-tab__badge">{{ noteCount }}</span>
          </button>
          <button
            type="button"
            role="tab"
            class="trace-tab"
            :class="{ 'trace-tab--on': activeTab === 'feedback' }"
            :aria-selected="activeTab === 'feedback'"
            @click="activeTab = 'feedback'"
          >
            意见
            <span v-if="pendingCount > 0" class="trace-tab__badge trace-tab__badge--warn">
              {{ pendingCount }}
            </span>
          </button>
          <button
            type="button"
            role="tab"
            class="trace-tab"
            :class="{ 'trace-tab--on': activeTab === 'history' }"
            :aria-selected="activeTab === 'history'"
            @click="activeTab = 'history'"
          >
            历史
          </button>
        </div>
        <button type="button" class="trace-drawer__close" aria-label="关闭" @click="closeDrawer">
          ×
        </button>
      </header>

      <div class="trace-drawer__body">
        <!-- 摘录 -->
        <template v-if="activeTab === 'notes'">
          <p v-if="notes.length === 0" class="trace-empty">
            还没有摘录。到「文献辅助处理」页选中一段话，就能存成摘录。
          </p>
          <ul v-else class="trace-list">
            <li v-for="note in notes" :key="note.id" class="trace-item">
              <p class="trace-item__quote">{{ preview(note.quote) }}</p>
              <p v-if="note.comment !== ''" class="trace-item__comment">
                <span class="trace-item__comment-label">批注</span>{{ note.comment }}
              </p>
              <p class="trace-item__meta">
                <span class="trace-item__src">{{ note.documentTitle || "未命名文献" }}</span>
                <span aria-hidden="true">·</span>
                <span>第 {{ note.paragraphIndex + 1 }} 段</span>
              </p>
              <div class="trace-item__acts">
                <button type="button" class="trace-link" @click="editComment(note)">
                  {{ note.comment === "" ? "加批注" : "改批注" }}
                </button>
                <button type="button" class="trace-link" @click="copyExcerpt(note)">复制</button>
                <button type="button" class="trace-link" @click="openUse(note, 'paper')">
                  →论文
                </button>
                <button type="button" class="trace-link" @click="openUse(note, 'idea')">
                  →IDR
                </button>
                <button type="button" class="trace-link trace-link--danger" @click="dropNote(note)">
                  删除
                </button>
              </div>
            </li>
          </ul>
        </template>

        <!-- 意见 -->
        <template v-else-if="activeTab === 'feedback'">
          <p v-if="feedbackLoading && feedback.length === 0" class="trace-empty">读取中…</p>
          <p v-else-if="feedback.length === 0" class="trace-empty">
            导师还没有留言。他给你批了稿或提了要求，会出现在这里。
          </p>
          <ul v-else class="trace-list">
            <li
              v-for="item in feedback"
              :key="item.id"
              class="trace-item"
              :class="{ 'trace-item--done': item.done_at !== null }"
            >
              <p class="trace-item__from">
                {{ item.mentor_name }}
                <span v-if="item.done_at !== null" class="trace-item__tag">已办</span>
              </p>
              <p class="trace-item__quote">{{ preview(item.content) }}</p>
              <p class="trace-item__meta">{{ formatDateTime(item.created_at) }}</p>

              <!-- 锚定：这条意见针对哪一章。
                   只有论文页传了 sections 才出现。 -->
              <div v-if="sections.length > 0" class="anchor">
                <template v-if="anchors[item.id]">
                  <span class="anchor__tag">关联：{{ anchors[item.id].sectionTitle }}</span>
                  <button type="button" class="trace-link" @click="startPick(item.id)">改</button>
                  <button type="button" class="trace-link" @click="dropAnchor(item.id)">解除</button>
                </template>
                <button v-else type="button" class="trace-link" @click="startPick(item.id)">
                  关联到哪一章
                </button>

                <div v-if="pickingId === item.id" class="anchor__pick">
                  <button
                    v-for="sec in sections"
                    :key="sec.id"
                    type="button"
                    class="anchor__opt"
                    @click="pickSection(item.id, sec.id)"
                  >
                    {{ sec.title }}
                  </button>
                </div>

                <p v-if="anchors[item.id]?.plan" class="anchor__plan">
                  {{ anchors[item.id].plan }}
                </p>
              </div>
            </li>
          </ul>
        </template>

        <!-- 历史 -->
        <template v-else>
          <p v-if="notesByDay.length === 0" class="trace-empty">还没有记录。</p>
          <div v-for="group in notesByDay" :key="group.day" class="trace-day">
            <p class="trace-day__label">{{ group.day }}（{{ group.items.length }} 条）</p>
            <ul class="trace-list">
              <li v-for="note in group.items" :key="note.id" class="trace-item trace-item--slim">
                <p class="trace-item__quote">{{ preview(note.quote) }}</p>
                <p class="trace-item__meta">{{ note.documentTitle || "未命名文献" }}</p>
              </li>
            </ul>
          </div>
        </template>
      </div>
    </aside>

    <!-- 摘录的去处：加入引用池 / 作为 IDR 理由。
         append-to-body：抽屉本身是 fixed 浮层，对话框若留在原位会被遮罩压住。 -->
    <el-dialog
      v-model="useOpen"
      :title="useMode === 'paper' ? '加入论文引用池' : '作为 IDR 的「我的理由」'"
      width="460px"
      append-to-body
    >
      <p class="use-quote">{{ useNote === null ? "" : excerptText(useNote) }}</p>

      <div v-if="useLoading" class="use-state">读取中…</div>

      <template v-else-if="useMode === 'paper'">
        <p v-if="paperOptions.length === 0" class="use-state">
          还没有论文草稿。先去「论文撰写」新建一篇，再回来贴出处。
        </p>
        <el-select v-else v-model="pickedPaperId" placeholder="选一篇论文" style="width: 100%">
          <el-option
            v-for="item in paperOptions"
            :key="item.id"
            :label="item.title"
            :value="item.id"
          />
        </el-select>
        <p class="use-hint">
          会把《{{ useNote?.documentTitle || "这篇文献" }}》加入该论文的引用池，参考文献章自动重排。
          摘录本身不写进正文 —— 正文怎么写由你定。
        </p>
      </template>

      <template v-else>
        <p v-if="ideaOptions.length === 0" class="use-state">
          还没有 IDR。先去「科研 IDR」提炼一条方向，再回来把这段作为理由。
        </p>
        <el-select v-else v-model="pickedIdeaId" placeholder="选一条 IDR" style="width: 100%">
          <el-option
            v-for="item in ideaOptions"
            :key="item.id"
            :label="item.title"
            :value="item.id"
          />
        </el-select>
        <p class="use-hint">
          追加到这条 IDR 的「我的理由」，上限 {{ MAX_FIELD }} 字。系统评分和你的理由分开显示。
        </p>
      </template>

      <template #footer>
        <el-button size="small" @click="useOpen = false">取消</el-button>
        <el-button
          size="small"
          type="primary"
          :loading="useSaving"
          :disabled="useLoading || (useMode === 'paper' ? paperOptions.length === 0 : ideaOptions.length === 0)"
          @click="confirmUse"
        >
          {{ useMode === "paper" ? "加入引用池" : "写入理由" }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
/* ---------------- 痕迹条 ---------------- */
.trace-wrap {
  flex: 0 0 auto;
}

.trace-bar {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  height: 40px;
  padding: 0 var(--scia-space-3);
  margin-bottom: var(--scia-space-3);
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
}

.trace-bar__main {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 6px;
  background: none;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.15s ease;
}

.trace-bar__main:hover {
  background: var(--scia-hover-fill);
}

.trace-bar__main:focus-visible {
  outline: 2px solid var(--scia-primary);
  outline-offset: 1px;
}

.trace-bar__stat {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
}

/* 数字用等宽数字，两个数并排时不会左右跳 */
.trace-bar__num {
  font-size: var(--scia-fs-md);
  font-weight: 600;
  color: var(--scia-text-title);
  font-variant-numeric: tabular-nums;
}

.trace-bar__label {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.trace-bar__dot {
  color: var(--scia-border);
}

.trace-bar__add {
  margin-left: auto;
  padding: 3px 9px;
  font-size: var(--scia-fs-xs);
  font-weight: 500;
  color: var(--scia-primary);
  background: var(--scia-selected-bg);
  border: none;
  border-radius: 6px;
  cursor: pointer;
}

.trace-bar__add--off {
  color: var(--scia-text-muted);
  background: var(--scia-hover-fill);
}

.trace-bar__more {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 3px 6px;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  background: none;
  border: none;
  cursor: pointer;
}

.trace-bar__more:hover {
  color: var(--scia-primary);
}

.trace-bar__chev {
  transition: transform 0.15s ease;
}

/* ---------------- 抽屉 ---------------- */
.trace-mask {
  position: fixed;
  inset: 0;
  z-index: 2000;
  background: rgba(29, 33, 41, 0.24);
}

.trace-drawer {
  position: fixed;
  top: 64px;
  right: 0;
  bottom: 0;
  z-index: 2001;
  display: flex;
  flex-direction: column;
  width: 320px;
  background: var(--scia-surface);
  border-left: 1px solid var(--scia-border);
  box-shadow: var(--scia-shadow-pop);
}

.trace-drawer__head {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  padding: var(--scia-space-2) var(--scia-space-3);
  border-bottom: 1px solid var(--scia-border);
}

.trace-tabs {
  display: flex;
  gap: 2px;
  flex: 1;
  min-width: 0;
}

.trace-tab {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 8px;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  background: none;
  border: none;
  border-radius: 6px;
  cursor: pointer;
}

.trace-tab--on {
  color: var(--scia-primary);
  background: var(--scia-selected-bg);
  font-weight: 600;
}

.trace-tab__badge {
  padding: 0 4px;
  font-size: 11px;
  line-height: 14px;
  color: var(--scia-text-muted);
  background: var(--scia-hover-fill);
  border-radius: 6px;
}

.trace-tab__badge--warn {
  color: var(--scia-tone-amber-dark);
  background: var(--scia-tone-amber-a12);
}

.trace-drawer__close {
  width: 24px;
  height: 24px;
  font-size: 16px;
  line-height: 1;
  color: var(--scia-text-muted);
  background: none;
  border: none;
  border-radius: 6px;
  cursor: pointer;
}

.trace-drawer__close:hover {
  background: var(--scia-hover-fill);
}

.trace-drawer__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--scia-space-3);
}

.trace-empty {
  margin: 0;
  padding: var(--scia-space-4) var(--scia-space-2);
  font-size: var(--scia-fs-xs);
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.trace-list {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.trace-item {
  padding: var(--scia-space-3);
  background: var(--scia-surface-subtle);
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
}

.trace-item--slim {
  padding: 8px var(--scia-space-3);
}

.trace-item--done {
  opacity: 0.66;
}

.trace-item__quote {
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: 1.65;
  color: var(--scia-text-body);
}

.trace-item__comment {
  margin: 6px 0 0;
  padding: 5px 8px;
  font-size: var(--scia-fs-xs);
  line-height: 1.6;
  color: var(--scia-text-title);
  background: var(--scia-selected-bg);
  border-left: 2px solid var(--scia-primary);
  border-radius: 0 6px 6px 0;
}

.trace-item__comment-label {
  margin-right: 4px;
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-primary);
}

.trace-item__from {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 4px;
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  color: var(--scia-text-title);
}

.trace-item__tag {
  padding: 0 4px;
  font-size: 11px;
  font-weight: 500;
  line-height: 14px;
  color: var(--scia-text-muted);
  background: var(--scia-hover-fill);
  border-radius: 6px;
}

.trace-item__meta {
  display: flex;
  gap: 4px;
  margin: 6px 0 0;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.trace-item__src {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 180px;
}

.trace-item__acts {
  display: flex;
  /* 320px 抽屉里五个动作横排会挤，允许换行而不是把字压成两行 */
  flex-wrap: wrap;
  gap: 4px var(--scia-space-3);
  margin-top: 6px;
}

.trace-link {
  padding: 0;
  font-size: 11px;
  color: var(--scia-primary);
  background: none;
  border: none;
  cursor: pointer;
}

.trace-link--danger {
  color: var(--scia-text-muted);
}

/* ---- 摘录的去处对话框 ---- */
.use-quote {
  margin: 0 0 12px;
  padding: 8px 10px;
  border-left: 2px solid var(--scia-primary);
  border-radius: 0 6px 6px 0;
  background: var(--scia-surface-subtle);
  font-size: 12px;
  line-height: 1.8;
  color: var(--scia-text-title);
  /* 摘录可能很长：给个上限，别把对话框撑成一屏 */
  max-height: 96px;
  overflow: auto;
}

.use-state {
  margin: 0 0 8px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.use-hint {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.trace-link:hover {
  text-decoration: underline;
}

/* ---- 意见锚定 ---- */
.anchor {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--scia-border);
}

.anchor__tag {
  display: inline-block;
  margin-right: 8px;
  padding: 1px 6px;
  font-size: 11px;
  color: var(--scia-primary);
  background: var(--scia-selected-bg);
  border-radius: 6px;
}

.anchor__pick {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}

.anchor__opt {
  padding: 2px 8px;
  font-size: 11px;
  color: var(--scia-text-body);
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: 6px;
  cursor: pointer;
}

.anchor__opt:hover {
  color: var(--scia-primary);
  border-color: var(--scia-primary);
}

.anchor__plan {
  margin: 6px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.trace-day + .trace-day {
  margin-top: var(--scia-space-4);
}

.trace-day__label {
  margin: 0 0 6px;
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-text-muted);
  letter-spacing: 0.3px;
}
</style>
