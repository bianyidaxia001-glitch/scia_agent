<script setup lang="ts">
/**
 * 文献右详情面板（B3-1，2026-12-04）。
 *
 * ## 替代了什么
 *
 * 原来的「编辑文献」是个弹窗，只能改 title / abstract / tags / visibility ——
 * DOI 认错、年份错了、卷期页没有的时候，用户唯一的办法是**删了重导**，
 * 而重导还可能被自己判成重复。
 *
 * 现在：点行 → 右侧常驻面板，全字段可改，**失焦即存**。
 *
 * ## 为什么「失焦即存」而不是「改完点保存」
 *
 * 弹窗形态下用户知道「要保存」，面板形态下他不知道。两个选择：
 * ① 面板底部常驻一个「保存」按钮 —— 但用户改完直接点另一行看下一篇时，
 *    改动就悄悄丢了（而面板不会拦他）；
 * ② 失焦即存 —— 每个字段独立提交，改完就走，不需要记住任何规则。
 * 选 ②，代价是「没有整体撤销」，但字段级回滚已经足够（保存失败会退回原值并提示）。
 *
 * ## 为什么单字段提交
 *
 * 见 `utils/documentDraft.ts` 的 `buildFieldPatch`：全量提交会让「改标题」
 * 把同时进行的其它修改盖掉，也会把没值的字段写成 null。
 *
 * ## 2026-12-19（M1-2 三栏）：从覆盖层改成真正的第三列
 *
 * 原来面板是 `position: absolute` 盖在表格上方，理由是「不改表格宽度、
 * 避免 `densityOf` 切换列组合时抖一下」。
 * 好用化改造定的是 Zotero 口径：左集合树 / 中列表 / 右详情 ——
 * 详情必须是**常驻的一栏**，不是盖上来的浮层（浮层会挡住列表，用户没法
 * 一边看列表一边改字段）。
 *
 * 现在的约定：
 *   - 面板 `position: static`，宽度由父级 grid 的第三列给（LibraryView `.lib-detail`）；
 *   - 中栏变窄后 `densityOf` 的 dense 档接管列组合（只留 选择 / 标题 / 年份 / 操作），
 *     不是「打开面板那一下」才抖 —— 是整个三栏模式下的固定形态；
 *   - 关闭按钮仍发 `close`，由父组件决定收起第三列（`detailOpen = false`）。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";

import { apiListAttachments, apiUpdateDocument } from "@/api/library";
import { ApiRequestError } from "@/api/http";
import { useAuthStore } from "@/stores/auth";
import TagInput from "@/components/TagInput.vue";
import {
  buildFieldPatch,
  draftFrom,
  isFieldDirty,
  type DocumentDraft,
  type EditableField,
} from "@/utils/documentDraft";
import { SOURCE_LABELS, VISIBILITY_HINTS, resolveDocumentScope } from "@/constants/labels";
import { formatDateTime } from "@/utils/format";
import type { DocumentItem, DocumentVisibility } from "@/types/api";

const props = defineProps<{
  /** 选中的文献；null 时不渲染内容（父组件用 v-if 控制） */
  document: DocumentItem | null;
}>();

const emit = defineEmits<{
  (e: "close"): void;
  /** 某个字段保存成功，带回服务端的最新文献 */
  (e: "saved", doc: DocumentItem): void;
  (e: "attachments", doc: DocumentItem): void;
  (e: "remove", doc: DocumentItem): void;
  /** 打开原文阅读器 */
  (e: "reader", doc: DocumentItem): void;
}>();

const draft = reactive<DocumentDraft>(draftFrom(null));
/** 正在保存的字段名（只用于那一个字段显示「保存中」） */
const savingField = ref<EditableField | "">("");
/** 附件摘要：只在面板里显示「N 个附件 · 有/无原文」，管理动作交给抽屉 */
const attachmentInfo = ref<{ count: number; hasFulltext: boolean } | null>(null);

const auth = useAuthStore();

// 「可见范围」这一列在列表里叫「组内共管 / 仅作者可见」，取决于**看的人是谁**，
// 所以必须传当前用户 id，不能传文献的 owner_id（那样永远显示成自己传的）
const scope = computed(() =>
  props.document === null
    ? null
    : resolveDocumentScope(props.document, auth.user?.id),
);

const sourceLabel = computed(() => {
  const key = props.document?.source ?? props.document?.source_type ?? "";
  return SOURCE_LABELS[key as keyof typeof SOURCE_LABELS] ?? key ?? "—";
});

async function loadAttachmentInfo(id: string): Promise<void> {
  attachmentInfo.value = null;
  try {
    const data = await apiListAttachments(id);
    attachmentInfo.value = { count: data.items.length, hasFulltext: data.has_fulltext };
  } catch {
    // 附件数只是面板上的一个读数，拉不到就不显示 —— 但**不能显示 0**，
    // 「0 个附件」会让用户以为文件丢了
    attachmentInfo.value = null;
  }
}

function reset(): void {
  Object.assign(draft, draftFrom(props.document));
  if (props.document !== null) {
    void loadAttachmentInfo(props.document.id);
  }
}

// 换一篇就重置：靠 `id` 而不是整个对象 —— 保存后父组件会 `Object.assign`
// 同一个对象，若监听整个对象会触发重置，把用户正在输入的**其它**字段冲掉
watch(() => props.document?.id, reset, { immediate: true });

/** 把一个字段退回服务端的值（保存失败 / 校验不过时用）。 */
function revertField(field: EditableField): void {
  const fresh = draftFrom(props.document);
  if (field === "tags") {
    draft.tags = fresh.tags;
    return;
  }
  // `draft[field]` 在 TS 里是 string | string[]，逐字段赋值最清楚
  draft[field] = fresh[field] as never;
}

/**
 * 提交一个字段。没改动就什么都不做（避免「点一下也发 PATCH」）。
 */
async function commit(field: EditableField): Promise<void> {
  const current = props.document;
  if (current === null || savingField.value !== "" || !canEdit.value) {
    return;
  }
  if (!isFieldDirty(current, draft, field)) {
    return;
  }
  const built = buildFieldPatch(draft, field);
  if (!built.ok) {
    ElMessage.warning(built.message);
    revertField(field);
    return;
  }
  savingField.value = field;
  try {
    const updated = await apiUpdateDocument(current.id, built.payload);
    emit("saved", updated);
  } catch (error) {
    // 失败必须回滚：否则输入框里留着「看起来存好了」的值，刷新一下就变回去，
    // 用户会以为系统丢了数据
    revertField(field);
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "保存失败，已恢复原值",
    );
  } finally {
    savingField.value = "";
  }
}

/** Esc 关闭。面板盖在表格上，不给键盘出口的话只能去点那个小 ×。 */
function onKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") {
    emit("close");
  }
}

onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));

/**
 * 能不能改。
 *
 * 列表里会混进**别人共享的**文献（团队可见 / 公开）。那种文献点开面板后
 * 每个字段都像能改，改了才 403 —— 用户会以为是系统坏了。
 * 不能改就显式禁用 + 说清原因，而不是让他试一次才知道。
 *
 * 口径与后端 `library.get_modifiable` 一致：上传者本人或管理员。
 */
const canEdit = computed(() => {
  const current = props.document;
  const me = auth.user;
  if (current === null || me === null) {
    return false;
  }
  return current.owner_id === me.id || me.role === "admin";
});

const visibilityOptions: { label: string; value: DocumentVisibility }[] = [
  { label: "仅自己", value: "private" },
  { label: "本校成员可见", value: "team" },
  { label: "本校公开", value: "public" },
];
</script>

<template>
  <aside v-if="document" class="doc-detail" aria-label="文献详情">
    <header class="doc-detail__head">
      <div>
        <p class="doc-detail__eyebrow">详情</p>
        <p class="doc-detail__meta">
          <span>{{ sourceLabel }}</span>
          <span class="doc-detail__sep">·</span>
          <span>{{ scope?.label ?? "—" }}</span>
          <span class="doc-detail__sep">·</span>
          <span>录入 {{ formatDateTime(document.created_at) }}</span>
        </p>
      </div>
      <button type="button" class="doc-detail__close" aria-label="关闭详情（Esc）" @click="emit('close')">
        ×
      </button>
    </header>

    <div class="doc-detail__body">
      <!-- 标题：单行 input，失焦保存。用 textarea 会让「改一个字回车」变成换行 -->
      <label class="doc-field">
        <span class="doc-field__label">
          标题
          <span v-if="savingField === 'title'" class="doc-field__saving">保存中…</span>
        </span>
        <el-input
          v-model="draft.title"
          maxlength="512"
          aria-label="标题"
          :disabled="!canEdit"
          @blur="commit('title')"
          @keyup.enter="($event.target as HTMLInputElement).blur()"
        />
      </label>

      <label class="doc-field">
        <span class="doc-field__label">
          作者
          <span v-if="savingField === 'authors'" class="doc-field__saving">保存中…</span>
        </span>
        <el-input
          v-model="draft.authors"
          aria-label="作者，逗号分隔"
          :disabled="!canEdit"
          placeholder="张三, 李四"
          @blur="commit('authors')"
          @keyup.enter="($event.target as HTMLInputElement).blur()"
        />
      </label>

      <div class="doc-field-row">
        <label class="doc-field">
          <span class="doc-field__label">
            年份
            <span v-if="savingField === 'year'" class="doc-field__saving">保存中…</span>
          </span>
          <el-input
            v-model="draft.year"
            aria-label="年份"
            :disabled="!canEdit"
            placeholder="2024"
            @blur="commit('year')"
            @keyup.enter="($event.target as HTMLInputElement).blur()"
          />
        </label>
        <label class="doc-field">
          <span class="doc-field__label">卷</span>
          <el-input
            v-model="draft.volume"
            aria-label="卷"
            :disabled="!canEdit"
            placeholder="12"
            @blur="commit('volume')"
            @keyup.enter="($event.target as HTMLInputElement).blur()"
          />
        </label>
        <label class="doc-field">
          <span class="doc-field__label">期</span>
          <el-input
            v-model="draft.issue"
            aria-label="期"
            :disabled="!canEdit"
            placeholder="3"
            @blur="commit('issue')"
            @keyup.enter="($event.target as HTMLInputElement).blur()"
          />
        </label>
        <label class="doc-field">
          <span class="doc-field__label">页码</span>
          <el-input
            v-model="draft.pages"
            aria-label="页码"
            :disabled="!canEdit"
            placeholder="45-52"
            @blur="commit('pages')"
            @keyup.enter="($event.target as HTMLInputElement).blur()"
          />
        </label>
      </div>

      <label class="doc-field">
        <span class="doc-field__label">
          期刊 / 会议
          <span v-if="savingField === 'venue'" class="doc-field__saving">保存中…</span>
        </span>
        <el-input
          v-model="draft.venue"
          aria-label="期刊或会议"
          :disabled="!canEdit"
          @blur="commit('venue')"
        />
      </label>

      <label class="doc-field">
        <span class="doc-field__label">
          DOI
          <span v-if="savingField === 'doi'" class="doc-field__saving">保存中…</span>
        </span>
        <el-input
          v-model="draft.doi"
          aria-label="DOI"
          :disabled="!canEdit"
          placeholder="10.xxxx/xxxxx"
          @blur="commit('doi')"
        />
      </label>

      <label class="doc-field">
        <span class="doc-field__label">
          摘要
          <span v-if="savingField === 'abstract'" class="doc-field__saving">保存中…</span>
        </span>
        <el-input
          v-model="draft.abstract"
          type="textarea"
          :rows="5"
          aria-label="摘要"
          :disabled="!canEdit"
          @blur="commit('abstract')"
        />
      </label>

      <label class="doc-field">
        <span class="doc-field__label">标签</span>
        <TagInput
          v-model="draft.tags"
          aria-label="标签"
          :disabled="!canEdit"
          placeholder="输入后回车添加"
          @update:model-value="commit('tags')"
        />
      </label>

      <label class="doc-field">
        <span class="doc-field__label">可见范围</span>
        <el-select
          v-model="draft.visibility"
          aria-label="可见范围"
          :disabled="!canEdit"
          style="width: 100%"
          @change="commit('visibility')"
        >
          <el-option v-for="item in visibilityOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <!-- A4：选完得知道这一档**意味着谁**能看。下拉里放不下说明文字，
             所以放在控件下面一行 —— 它随选择变化，不是固定提示。 -->
        <span class="doc-field__hint">{{ VISIBILITY_HINTS[draft.visibility] }}</span>
      </label>

      <!-- A4「数据与权限」：验收点 ③ 的第二处落点。
           上传弹层讲过一遍，这里要能再查 —— 用户改可见范围时才是真正在想
           "这东西给谁看"的时刻，而那时他多半已经不记得上传时看过什么。 -->
      <div class="doc-field doc-field--stack">
        <span class="doc-field__label">数据与权限</span>
        <ul class="doc-scope-list">
          <li>存于本系统服务器（本机数据库 + 本地文件），不自动上传第三方。</li>
          <li v-if="document.visibility === 'team'">
            「本校成员可见」= <b>本校所有已注册用户</b>。外校看不到（机构隔离）。
          </li>
          <li v-else-if="document.visibility === 'public'">公开 = 未登录访客也能看到。</li>
          <li v-else>「仅自己」= 只有你能看到。</li>
          <li v-if="canEdit">删除会同时移除磁盘原件与全部派生数据（分块、抽取、笔记、标注），不可恢复。</li>
          <li v-else>只有上传者本人能删除这条文献。</li>
        </ul>
      </div>

      <!-- 附件（B3-5）：面板只给读数与入口，真正的列表/上传/删除在抽屉里。
           两处都维护一份附件列表 = 两套加载与失败态，而它们必然会不一致。 -->
      <div class="doc-field">
        <span class="doc-field__label">附件</span>
        <div class="doc-detail__attach">
          <span v-if="attachmentInfo === null" class="doc-detail__attach-text">—</span>
          <span v-else class="doc-detail__attach-text">
            {{ attachmentInfo.count }} 个附件<template v-if="attachmentInfo.hasFulltext">（含原文）</template>
          </span>
          <el-button size="small" @click="emit('attachments', document)">管理附件</el-button>
        </div>
      </div>

      <p v-if="!canEdit" class="doc-detail__warn">
        这是别人共享的文献，只能查看。要改元数据请让上传者改，或另存一条自己的。
      </p>

      <p v-if="document.metadata_confidence !== null && document.metadata_confidence < 0.6" class="doc-detail__warn">
        这条的元数据是自动抽取的，置信度 {{ Math.round((document.metadata_confidence ?? 0) * 100) }}%，
        请核对标题、作者与年份。
      </p>
    </div>

    <footer class="doc-detail__foot">
      <el-button size="small" @click="emit('reader', document)">
        {{ document.file_name ? "打开原文" : "打开阅读器" }}
      </el-button>
      <el-button
        size="small"
        type="danger"
        plain
        :disabled="!canEdit"
        @click="emit('remove', document)"
      >
        删除
      </el-button>
      <span class="doc-detail__hint">
        {{ canEdit ? "改完直接点别处即可，已自动保存" : "只读" }}
      </span>
    </footer>
  </aside>
</template>

<style scoped>
/* 右栏里的常驻面板（M1-2，2026-12-19）：
   原来是 position:absolute 的覆盖层，现在由父级 grid 的第三列给宽度。
   `height: 100%` 让头部/底部固定、中间内容区自己滚（.doc-detail__body 的 overflow-y）。 */
.doc-detail {
  position: static;
  display: flex;
  flex-direction: column;
  width: auto;
  height: 100%;
  min-height: 0;
  background: transparent;
}

.doc-detail__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 16px 10px;
  border-bottom: 1px solid var(--rule, var(--scia-border));
}

.doc-detail__eyebrow {
  margin: 0;
  font-size: 11px;
  letter-spacing: 0.16em;
  color: var(--ink-400, var(--scia-text-muted));
}

.doc-detail__meta {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-400, var(--scia-text-muted));
}

.doc-detail__sep {
  margin: 0 4px;
}

.doc-detail__close {
  flex: 0 0 auto;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: 17px;
  line-height: 1;
  color: var(--ink-400, var(--scia-text-muted));
  cursor: pointer;
}

.doc-detail__close:hover {
  color: var(--ink-900, var(--scia-text-title));
}

/* 内容区自己滚：面板高度锁在面里，字段再多也不撑破页面 */
.doc-detail__body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 16px 16px;
}

.doc-field {
  display: block;
  margin-bottom: 10px;
}

.doc-field__label {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-bottom: 3px;
  font-size: 11px;
  color: var(--ink-400, var(--scia-text-muted));
}

.doc-field__saving {
  color: var(--ink-900, var(--scia-text-title));
}

/* 年份 / 卷 / 期 / 页码一行四个：它们都是短数字，竖排会让面板长一倍 */
.doc-field-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.doc-detail__attach {
  display: flex;
  align-items: center;
  gap: 8px;
}

.doc-detail__attach-text {
  font-size: 11.5px;
  color: var(--ink-700, var(--scia-text));
}

.doc-detail__warn {
  margin: 4px 0 0;
  padding: 6px 8px;
  border-left: 3px solid var(--ink-900, var(--scia-text-title));
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-700, var(--scia-text));
}

.doc-detail__foot {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 16px 12px;
  border-top: 1px solid var(--rule, var(--scia-border));
}

.doc-detail__hint {
  margin-left: auto;
  font-size: 11px;
  color: var(--ink-400, var(--scia-text-muted));
}

/* A4：可见范围下方那行"这一档意味着谁能看"。跟着选择变，不是固定提示。 */
.doc-field__hint {
  display: block;
  margin-top: 3px;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-400, var(--scia-text-muted));
}

/* 「数据与权限」一块：列表形式，比一整段更容易扫读 */
.doc-field--stack {
  padding-top: 8px;
  border-top: 1px solid var(--rule, var(--scia-border));
}

.doc-scope-list {
  margin: 0;
  padding-left: 14px;
  font-size: 11px;
  line-height: 1.7;
  color: var(--ink-400, var(--scia-text-muted));
}

.doc-scope-list b {
  color: var(--ink-900, var(--scia-text-title));
  font-weight: 500;
}
</style>
