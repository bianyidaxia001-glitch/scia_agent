<script setup lang="ts">
/**
 * 文献集合树（M1-2，2026-12-19）。
 *
 * ## 它是什么
 *
 * 文献库左栏的那棵「集合」树（Zotero 式）：一级节点「全部文献」+ 后端返回的
 * 嵌套集合（`GET /library/collections`）。点一个节点 → 中栏按 `collection_id` 过滤。
 *
 * ## 为什么状态放在组件里（自己拉、自己增删改）
 *
 * 集合只被这一棵树用：文献列表只认 `query.collection_id`（一个字符串），
 * 不需要知道集合的 name / 层级；右栏详情、筛选条都不碰集合。
 * 把树放进父组件早先是 M1-1 的打算，实测只有「全部文献」的计数要外部给
 * （`total` prop）—— 那是 stats 接口的数字，树自己算不出来。
 *
 * ## 为什么用「折叠集」而不是每节点一个 expanded 布尔
 *
 * 后端返回的节点是普通对象，往上挂响应式字段既脏又容易被刷新覆盖。
 * 组件里只记「谁被收起」（默认空 = 全展开），摊平逻辑在
 * `utils/collectionTree.ts`（有单测）。
 *
 * ## 增删改的口径
 *
 * - 删集合**不删文献**（Zotero 口径，后端也只删关联）—— 确认框里要写明，
 *   否则用户不敢删；
 * - 新建后自动选中新集合：否则新建完画面没变化，看起来像没成功；
 * - 删掉的正好是当前选中的集合（或它的祖先）→ 回到「全部文献」。
 */
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import {
  apiCreateCollection,
  apiDeleteCollection,
  apiListCollections,
  apiUpdateCollection,
  type CollectionNode,
} from "@/api/collections";
import { ApiRequestError } from "@/api/http";
import { collectCollectionIds, flattenCollections } from "@/utils/collectionTree";

import type { DragPayload } from "@/utils/libraryDrag";
import { judgeCollectionDrop, type CollectionDropTarget } from "@/utils/collectionTree";

const props = defineProps<{
  /** 当前选中的集合 id；空串 = 全部文献 */
  activeId: string;
  /** 「全部文献」旁边的条数（来自文献库 stats，树自己算不出来） */
  total: number;
  /** 正在被拖动的文献（M1-3）：来自文献库表格行；null = 没在拖 */
  dragging: DragPayload | null;
}>();

const emit = defineEmits<{
  (e: "select", id: string): void;
  /** 增删改之后 —— 列表里的计数可能变了，父组件可以顺手刷新 */
  (e: "changed"): void;
  /** 文献被拖到某个集合上（M1-3）：父组件负责调「加入集合」接口 */
  (e: "add-documents", id: string, name: string): void;
  /** 文献被拖到「全部文献」上（且当前在某个集合里）：父组件负责调「移出集合」 */
  (e: "remove-documents", id: string): void;
  /** 树加载完（M1-4）：把摊平后的集合清单交给父组件（右键「加入集合 ▸」子菜单要用） */
  (e: "loaded", items: { id: string; name: string; depth: number }[]): void;
}>();

/* ---------------- 拖拽落点（M1-3） ----------------
 *
 * 判定在 `utils/collectionTree.ts` 的 judgeCollectionDrop（有单测）：
 *   · 拖到集合节点 → add（加入；Zotero 口径，不退出旧集合）
 *   · 集合视图里拖到「全部文献」→ remove（移出当前集合）
 *   · 「全部文献」视图里拖到「全部文献」→ noop（给一句原因）
 *
 * 与「研究方向」的拖拽（C4）同一个规范约束：dragover 阶段读不到 dataTransfer 的
 * 内容，所以「能不能落」靠父组件传下来的 `dragging`（dragstart 时记下的）判断。
 * 被拒绝的落点也要 preventDefault（否则 drop 不触发、提示出不来），
 * 用 dropEffect="none" 表达「不接受」。 */
const dropHover = ref<string | null>(null);

function onNodeDragOver(event: DragEvent, target: CollectionDropTarget): void {
  const verdict = judgeCollectionDrop(props.dragging !== null, target, props.activeId);
  event.preventDefault();
  if (event.dataTransfer !== null) {
    event.dataTransfer.dropEffect = verdict.kind === "noop" ? "none" : "copy";
  }
  dropHover.value = verdict.kind === "noop" ? null : target.kind === "all" ? "__all__" : target.id;
}

function onNodeDragLeave(target: CollectionDropTarget): void {
  const key = target.kind === "all" ? "__all__" : target.id;
  if (dropHover.value === key) dropHover.value = null;
}

function onNodeDrop(event: DragEvent, target: CollectionDropTarget): void {
  event.preventDefault();
  dropHover.value = null;
  const verdict = judgeCollectionDrop(props.dragging !== null, target, props.activeId);
  if (verdict.kind === "noop") {
    ElMessage.info(verdict.reason);
    return;
  }
  if (verdict.kind === "add") {
    emit("add-documents", verdict.collectionId, target.kind === "collection" ? target.name : "");
  } else {
    emit("remove-documents", verdict.collectionId);
  }
}

const nodes = ref<CollectionNode[]>([]);
const loading = ref(false);
const loadError = ref("");
/** 收起的节点 id（默认空 = 全展开，新加的集合天然可见） */
const collapsed = ref<Set<string>>(new Set());
const rows = computed(() => flattenCollections(nodes.value, collapsed.value));

function messageOf(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

async function reload(): Promise<void> {
  loading.value = true;
  loadError.value = "";
  try {
    const data = await apiListCollections();
    nodes.value = data.items;
    // 展开状态的摊平清单交给父组件（右键子菜单用）——
    // 用空折叠集：子菜单要列全部集合，不能因为左栏收起了一层就少几项
    emit(
      "loaded",
      flattenCollections(data.items, new Set()).map((row) => ({
        id: row.node.id,
        name: row.node.name,
        depth: row.depth,
      })),
    );
    // 选中的集合已经不在了（被删 / 换账号）→ 回到全部文献，别停在一个不存在的过滤上
    if (props.activeId !== "" && !collectCollectionIds(nodes.value).has(props.activeId)) {
      emit("select", "");
    }
  } catch (error) {
    loadError.value = messageOf(error, "集合加载失败");
    nodes.value = [];
    emit("loaded", []);
  } finally {
    loading.value = false;
  }
}

function toggle(id: string): void {
  const next = new Set(collapsed.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  collapsed.value = next;
}

/** 新建集合（`parentId=null` 建在根上）。成功后自动选中它。 */
async function createCollection(parentId: string | null): Promise<void> {
  let name = "";
  try {
    const result = await ElMessageBox.prompt(
      parentId === null ? "集合名（可稍后修改）" : "子集合名（可稍后修改）",
      parentId === null ? "新建集合" : "新建子集合",
      {
        confirmButtonText: "创建",
        cancelButtonText: "取消",
        inputPlaceholder: "如：票据市场一体化",
        inputValidator: (value: string) => (value ?? "").trim() !== "" || "集合名不能为空",
      },
    );
    name = String(result.value ?? "").trim();
  } catch {
    return;
  }
  if (name === "") return;
  try {
    const created = await apiCreateCollection({ name, parent_id: parentId });
    await reload();
    emit("changed");
    emit("select", created.id);
  } catch (error) {
    ElMessage.error(messageOf(error, "新建集合失败"));
  }
}

async function renameCollection(node: CollectionNode): Promise<void> {
  let name = "";
  try {
    const result = await ElMessageBox.prompt("新的集合名", "重命名集合", {
      confirmButtonText: "保存",
      cancelButtonText: "取消",
      inputValue: node.name,
      inputValidator: (value: string) => (value ?? "").trim() !== "" || "集合名不能为空",
    });
    name = String(result.value ?? "").trim();
  } catch {
    return;
  }
  if (name === "" || name === node.name) return;
  try {
    await apiUpdateCollection(node.id, { name });
    await reload();
    emit("changed");
  } catch (error) {
    ElMessage.error(messageOf(error, "重命名失败"));
  }
}

async function deleteCollection(node: CollectionNode): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除集合「${node.name}」？子集合会一起删掉；里面的文献不会被删除，仍在「全部文献」里。`,
      "删除集合",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteCollection(node.id);
    ElMessage.success("已删除集合（文献未删除）");
    await reload();
    emit("changed");
  } catch (error) {
    ElMessage.error(messageOf(error, "删除集合失败"));
  }
}

function onAction(command: string, node: CollectionNode): void {
  if (command === "rename") void renameCollection(node);
  else if (command === "child") void createCollection(node.id);
  else if (command === "delete") void deleteCollection(node);
}

onMounted(() => {
  void reload();
});

defineExpose({ reload });
</script>

<template>
  <div class="ctree" aria-label="文献集合">
    <div class="ctree__head">
      <span class="ctree__title">集合</span>
      <button
        type="button"
        class="ctree__add"
        title="新建集合"
        aria-label="新建集合"
        @click="createCollection(null)"
      >
        ＋
      </button>
    </div>

    <!-- 「全部文献」不是集合里的一条，是树根：任何集合视图都要能一步回到它。
         拖拽（M1-3）：在某个集合视图里，把文献拖到它上面 = 移出当前集合。 -->
    <button
      type="button"
      class="ctree__all"
      :class="{ 'is-active': activeId === '', 'is-drop-target': dropHover === '__all__' }"
      :aria-pressed="activeId === ''"
      @click="emit('select', '')"
      @dragover="onNodeDragOver($event, { kind: 'all' })"
      @dragleave="onNodeDragLeave({ kind: 'all' })"
      @drop.prevent="onNodeDrop($event, { kind: 'all' })"
    >
      <span class="ctree__name">全部文献</span>
      <span class="ctree__count">{{ total }}</span>
    </button>

    <p v-if="loadError !== ''" class="ctree__hint ctree__hint--error">{{ loadError }}</p>
    <p v-else-if="!loading && nodes.length === 0" class="ctree__hint">
      还没有集合。点 ＋ 新建，把文献按课题分组（删集合不会删文献）。
    </p>

    <ul v-if="rows.length > 0" class="ctree__list">
      <li v-for="row in rows" :key="row.node.id" class="ctree__node">
        <div
          class="ctree__row"
          :class="{
            'is-active': activeId === row.node.id,
            'is-drop-target': dropHover === row.node.id,
          }"
          :data-collection-id="row.node.id"
          :style="{ paddingLeft: `${row.depth * 12}px` }"
          @dragover="onNodeDragOver($event, { kind: 'collection', id: row.node.id, name: row.node.name })"
          @dragleave="onNodeDragLeave({ kind: 'collection', id: row.node.id, name: row.node.name })"
          @drop.prevent="onNodeDrop($event, { kind: 'collection', id: row.node.id, name: row.node.name })"
        >
          <button
            v-if="row.hasChildren"
            type="button"
            class="ctree__caret"
            :aria-expanded="row.expanded"
            :aria-label="`${row.expanded ? '收起' : '展开'}子集合：${row.node.name}`"
            @click.stop="toggle(row.node.id)"
          >
            {{ row.expanded ? "▾" : "▸" }}
          </button>
          <span v-else class="ctree__caret ctree__caret--leaf" aria-hidden="true" />

          <button
            type="button"
            class="ctree__item"
            :class="{ 'is-active': activeId === row.node.id }"
            :aria-pressed="activeId === row.node.id"
            :title="`只看集合「${row.node.name}」`"
            @click="emit('select', row.node.id)"
          >
            <span class="ctree__name">{{ row.node.name }}</span>
            <span class="ctree__count">{{ row.node.document_count }}</span>
          </button>

          <el-dropdown trigger="click" @command="(cmd: string) => onAction(cmd, row.node)">
            <button
              type="button"
              class="ctree__more"
              :aria-label="`管理集合：${row.node.name}`"
              title="重命名 / 新建子集合 / 删除"
            >
              ⋯
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename">重命名</el-dropdown-item>
                <el-dropdown-item command="child">新建子集合</el-dropdown-item>
                <el-dropdown-item command="delete" divided>删除</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.ctree {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.ctree__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
  padding-bottom: 7px;
  border-bottom: 1px solid var(--rule-warm, var(--ux-line));
}

.ctree__title {
  font-size: var(--ux-fs-11);
  letter-spacing: 0.14em;
  color: var(--ux-text-3);
}

.ctree__add {
  width: 20px;
  height: 20px;
  padding: 0;
  border: 0;
  border-radius: var(--ux-r-2);
  background: transparent;
  font-size: var(--ux-fs-14);
  line-height: 1;
  color: var(--ux-text-2);
  cursor: pointer;
}

.ctree__add:hover {
  background: var(--ux-accent-soft);
  color: var(--ux-accent);
}

.ctree__all,
.ctree__item {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 auto;
  min-width: 0;
  padding: 5px 6px;
  border: 0;
  border-radius: var(--ux-r-2);
  background: transparent;
  font-size: var(--ux-fs-13);
  color: var(--ux-text-1);
  text-align: left;
  cursor: pointer;
}

.ctree__all {
  width: 100%;
}

.ctree__all:hover {
  background: var(--ux-bg-1);
}

.ctree__all.is-active,
.ctree__item.is-active {
  background: var(--ux-accent-soft);
  color: var(--ux-accent);
  font-weight: 600;
}

/* 选中态也要有 hover：`.is-active` 与 `.ctree__all:hover` 同特异性、且在它后面，
   会把 hover 底色盖回 accent-soft（「全部文献」选中时悬停看不出变化）。
   用内描边而不是把底色调深 —— 底色调深一档后 `--ux-accent` 文字对比会从 4.5 掉到 3.7
   （verify:interact 判 STATE-FADED，选中项文字变难读）。与 `.palette--active:hover` 同一手法。 */
.ctree__all.is-active:hover,
.ctree__item.is-active:hover {
  box-shadow: inset 0 0 0 1px var(--ux-accent);
}

/* 拖拽悬停的落点（M1-3）：虚线框 + 浅底 —— 是「松手就加到这里」的承诺 */
.ctree__all.is-drop-target,
.ctree__row.is-drop-target {
  outline: 1px dashed var(--ux-accent);
  outline-offset: -1px;
  background: var(--ux-accent-soft);
}

.ctree__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ctree__count {
  flex: 0 0 auto;
  font-size: var(--ux-fs-11);
  color: var(--ux-text-3);
  font-variant-numeric: tabular-nums;
}

.ctree__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.ctree__row {
  display: flex;
  align-items: center;
  gap: 2px;
  border-radius: var(--ux-r-2);
}

.ctree__row:hover {
  background: var(--ux-bg-1);
}

.ctree__row.is-active {
  background: var(--ux-accent-soft);
}

.ctree__row .ctree__item {
  padding-left: 4px;
}

.ctree__row .ctree__item:hover {
  background: transparent;
}

.ctree__caret {
  flex: 0 0 auto;
  width: 16px;
  height: 22px;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: var(--ux-fs-11);
  color: var(--ux-text-3);
  cursor: pointer;
}

.ctree__caret--leaf {
  display: inline-block;
  pointer-events: none;
}

.ctree__more {
  flex: 0 0 auto;
  width: 20px;
  height: 22px;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: var(--ux-fs-13);
  line-height: 1;
  color: var(--ux-text-3);
  cursor: pointer;
  opacity: 0;
}

/* 悬停或键盘聚焦时才露出「⋯」：常驻会让 4 个集合多出 4 个噪音按钮 */
.ctree__row:hover .ctree__more,
.ctree__more:focus-visible {
  opacity: 1;
}

.ctree__hint {
  margin: 4px 0 0;
  font-size: var(--ux-fs-11);
  line-height: 1.6;
  color: var(--ux-text-3);
}

.ctree__hint--error {
  color: var(--ux-danger);
}
</style>
