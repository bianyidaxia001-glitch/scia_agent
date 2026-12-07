<script setup lang="ts">
/**
 * 图库选择器（B5-30）。
 *
 * ## 谁在用
 *
 * 目前是拼图页「从图库选图」。设计上给「成果页 / PPT 插图」预留 ——
 * 那两处（B5-27 / B5-32）要的就是同一件事：从图库里挑几张。
 *
 * ## 为什么一定要有真实调用方才建这个组件
 *
 * 这个项目的头号缺陷类型是「做了但接不上」：后端起得、测试绿、
 * 编译过，但前端没入口。一个没有调用方的选择器正是那种东西 ——
 * 它能被写出来、能被单测，但只有在真的接上拼图页之后，
 * 「选了之后能不能拿到图」才成立。
 *
 * ## 缩略图为什么要走 blob
 *
 * 鉴权是 Bearer token（项目约定，不是 cookie），`<img src="/api/v1/...">`
 * 带不上请求头 —— 直接写 URL 会 401，而浏览器只显示一个破图标。
 * 所以逐张 `apiFetchFigureBlob` + `createObjectURL`，**卸载时必须 revoke**：
 * 一页 24 张不释放会占几十 MB。
 */
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";

import { apiFetchFigureBlob, apiListFigures, type LibraryFigure } from "@/api/figures";
import { messageOf } from "@/utils/paperError";

const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    /** 最多能选几张。拼图页传「剩余可放的数量」 */
    max?: number;
    /** 已经在别处用过的 id（拼图里已有的），列表里置灰避免重复选 */
    excludedIds?: string[];
  }>(),
  { max: 10, excludedIds: () => [] },
);

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  /** 确认选择：返回图库条目（父组件自己去取字节） */
  (e: "confirm", figures: LibraryFigure[]): void;
}>();

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit("update:modelValue", value),
});

const loading = ref(false);
const errorText = ref("");
const items = ref<LibraryFigure[]>([]);
const total = ref(0);
const keyword = ref("");
const page = ref(1);
const pageSize = 24;
const picked = ref<string[]>([]);

/**
 * 缩略图 URL 表。键是 figure id。
 *
 * 用 `Map` 存而不是在 item 上加字段：item 是接口返回的对象，
 * 往里塞前端状态（`item.thumbUrl = ...`）会让「接口数据」与「视图状态」混在一起，
 * 刷新时容易忘清。
 */
const thumbs = ref<Record<string, string>>({});

async function loadThumbs(rows: LibraryFigure[]): Promise<void> {
  // 先清掉**这一页之外**的旧 URL：翻页/搜索后旧 blob 没人引用，
  // 留着就是泄漏。当前页的在下面按需填入
  const keep = new Set(rows.map((item) => item.id));
  for (const [id, url] of Object.entries(thumbs.value)) {
    if (!keep.has(id)) {
      URL.revokeObjectURL(url);
      delete thumbs.value[id];
    }
  }
  await Promise.all(
    rows.map(async (row) => {
      if (thumbs.value[row.id]) return;
      try {
        const blob = await apiFetchFigureBlob(row.id);
        thumbs.value[row.id] = URL.createObjectURL(blob);
      } catch {
        // 单张取不到（文件缺失等）不该让整页失败：留空缩略图，
        // 列表里仍能选它（用户至少知道「这张在库里但取不到」）
      }
    }),
  );
}

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  try {
    const result = await apiListFigures({
      q: keyword.value.trim() || undefined,
      page: page.value,
      page_size: pageSize,
    });
    items.value = result.items;
    total.value = result.total;
    await loadThumbs(result.items);
  } catch (error) {
    errorText.value = messageOf(error, "加载图库失败");
    items.value = [];
    total.value = 0;
  } finally {
    loading.value = false;
  }
}

/**
 * 打开时加载 / 重置选择。**不要在关闭时清** —— 关闭动画期间会闪一下空白。
 *
 * `immediate: true`：父组件用 `v-if` 条件渲染本组件、且初始就是打开状态时，
 * 没有 `immediate` 就永远不加载（表现为「打开对话框一片空白，关掉再开才正常」）。
 * 守卫里的 `if (!open) return` 让「挂载时是关闭态」这条路径自动跳过。
 */
watch(
  visible,
  (open) => {
    if (!open) return;
    keyword.value = "";
    page.value = 1;
    picked.value = [];
    void load();
  },
  { immediate: true },
);

const excluded = computed(() => new Set(props.excludedIds));

function toggle(id: string): void {
  if (excluded.value.has(id)) return;
  const index = picked.value.indexOf(id);
  if (index >= 0) {
    picked.value.splice(index, 1);
    return;
  }
  if (picked.value.length >= props.max) {
    // 超限给明确提示，而不是静默不响应（用户会以为点坏了）
    ElMessage.warning(`最多再选 ${props.max} 张`);
    return;
  }
  picked.value.push(id);
}

function confirm(): void {
  const chosen = items.value.filter((item) => picked.value.includes(item.id));
  if (chosen.length === 0) {
    ElMessage.warning("还没选图");
    return;
  }
  emit("confirm", chosen);
  visible.value = false;
}

/** 组件卸载时释放全部 blob URL。 */
function releaseAll(): void {
  for (const url of Object.values(thumbs.value)) URL.revokeObjectURL(url);
  thumbs.value = {};
}

defineExpose({ releaseAll });
</script>

<template>
  <el-dialog
    v-model="visible"
    title="从图库选图"
    width="min(94%, 860px)"
    @closed="releaseAll"
  >
    <div class="lib-pick__bar">
      <el-input
        v-model="keyword"
        size="small"
        placeholder="搜标题或备注"
        clearable
        class="lib-pick__search"
        @keyup.enter="page = 1; load()"
        @clear="page = 1; load()"
      />
      <span class="lib-pick__count">共 {{ total }} 张</span>
      <span class="lib-pick__picked">已选 {{ picked.length }} / {{ max }}</span>
    </div>

    <p v-if="errorText" class="lib-pick__error">{{ errorText }}</p>

    <div v-if="loading" class="lib-pick__loading">加载中…</div>
    <p v-else-if="items.length === 0" class="lib-pick__empty">
      图库还是空的。到「数据图表」或「拼图」页把图存进来，就能在这里选。
    </p>
    <ul v-else class="lib-pick__grid">
      <li
        v-for="item in items"
        :key="item.id"
        class="lib-pick__item"
        :class="{
          'is-picked': picked.includes(item.id),
          'is-off': excluded.has(item.id),
        }"
        :title="excluded.has(item.id) ? '已经在用了' : item.title"
        @click="toggle(item.id)"
      >
        <div class="lib-pick__thumb">
          <img v-if="thumbs[item.id]" :src="thumbs[item.id]" :alt="item.title" />
          <span v-else class="lib-pick__nothumb">无预览</span>
        </div>
        <span class="lib-pick__title">{{ item.title }}</span>
        <span class="lib-pick__meta">{{ item.width ?? "?" }}×{{ item.height ?? "?" }}</span>
      </li>
    </ul>

    <div v-if="total > pageSize" class="lib-pick__pager">
      <el-button size="small" :disabled="page <= 1" @click="page -= 1; load()">上一页</el-button>
      <span>{{ page }} / {{ Math.ceil(total / pageSize) }}</span>
      <el-button
        size="small"
        :disabled="page >= Math.ceil(total / pageSize)"
        @click="page += 1; load()"
      >
        下一页
      </el-button>
    </div>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :disabled="picked.length === 0" @click="confirm">
        加入（{{ picked.length }}）
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.lib-pick__bar {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-bottom: var(--sp-3);
}

/* EP 的 .el-input 带 width:100%，且它按需引入的 CSS 在 index.css 之后插入
   → 同特异性下它赢。必须抬特异性，否则输入框吃掉整行、后面的计数被挤出视口 */
.lib-pick__search {
  max-width: 280px;
}

:deep(.lib-pick__search.el-input) {
  width: 280px;
}

.lib-pick__count,
.lib-pick__picked {
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.lib-pick__picked {
  margin-left: auto;
  color: var(--ink-600);
}

.lib-pick__error {
  margin: 0 0 var(--sp-2);
  padding: var(--sp-2);
  border-left: 2px solid var(--seal);
  background: var(--seal-soft);
  color: var(--seal);
  font-size: var(--fs-label);
}

.lib-pick__loading,
.lib-pick__empty {
  margin: var(--sp-6) 0;
  color: var(--ink-400);
  font-size: var(--fs-label);
  text-align: center;
}

.lib-pick__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: var(--sp-2);
  margin: 0;
  padding: 0;
  max-height: 46vh;
  overflow-y: auto;
  list-style: none;
}

.lib-pick__item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--sp-1);
  border: 1px solid var(--rule);
  cursor: pointer;
}

.lib-pick__item:hover {
  border-color: var(--ink-600);
}

.lib-pick__item.is-picked {
  border-color: var(--ink-900);
  background: var(--paper-2);
}

.lib-pick__item.is-off {
  opacity: 0.4;
  cursor: default;
}

.lib-pick__thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  aspect-ratio: 4 / 3;
  background: var(--paper-1);
  overflow: hidden;
}

.lib-pick__thumb img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.lib-pick__nothumb {
  color: var(--ink-400);
  font-size: var(--fs-micro);
}

.lib-pick__title {
  overflow: hidden;
  color: var(--ink-900);
  font-size: var(--fs-micro);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lib-pick__meta {
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.lib-pick__pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--sp-3);
  margin-top: var(--sp-3);
  color: var(--ink-600);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}
</style>
