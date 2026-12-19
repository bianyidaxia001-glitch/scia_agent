<script setup lang="ts">
/**
 * 文献行右键菜单（B3-3，2026-12-04）。
 *
 * ## 为什么 teleport 到 body
 *
 * 菜单挂在 `el-table` 的行上，而表格容器是 `overflow: hidden`（要横向滚动所以必须裁）。
 * 不 teleport 的话，靠右下角的行一右键，菜单下半截就被裁掉 —— 而用户根本不知道
 * 「下面还有两项」。
 *
 * ## 关于「teleport 后 scoped 样式失效」
 *
 * 计划表那句对 **Vue 3 SFC** 不成立：scoped 编译成 `.cls[data-v-hash]`，
 * 而 `data-v-hash` 是**写在元素上**的，teleport 只搬 DOM 节点、不改属性，
 * 所以样式照样命中（本组件实测如此）。
 *
 * 真正会失效的是另一种写法：**父组件的 scoped 选择器去够子组件内部元素** ——
 * 父组件的 `data-v` 不会加到子组件自己的模板节点上。所以这里坚持两条：
 * 菜单的全部样式写在**本组件内**；不依赖父组件传 class 进来。
 *
 * ## 键盘
 *
 * 右键菜单是纯鼠标入口，键盘用户没有等价物 —— 行内「⋯」已经覆盖了同样的动作，
 * 但菜单本身仍然要能 Esc 关闭、上下键移动、回车执行，否则焦点进去就出不来。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

import { placeMenu } from "@/utils/contextMenu";
import type { DocumentItem } from "@/types/api";

/** 菜单项。`danger` 只是配色，与「能不能点」无关。 */
export interface ContextAction {
  key: string;
  label: string;
  hint?: string;
  /** 不可用时整项置灰，并显示原因（默认用 hint） */
  disabled?: boolean;
  danger?: boolean;
}

const props = defineProps<{
  visible: boolean;
  x: number;
  y: number;
  doc: DocumentItem | null;
  /** 别人共享的文献只能看：删除这类动作要明确禁用而不是点了才 403 */
  canEdit: boolean;
  /** 当前是否在某个集合视图里（M1-3：是才显示「移出当前集合」） */
  inCollection?: boolean;
  /** 集合清单（M1-4：「加入集合 ▸」子菜单用；空数组 = 一个集合都没有 → 不出这一项） */
  collections?: { id: string; name: string; depth: number }[];
}>();

const emit = defineEmits<{
  (e: "close"): void;
  (e: "action", key: string): void;
}>();

const rootRef = ref<HTMLElement | null>(null);
const activeIndex = ref(0);
/** 实际渲染坐标：贴边时会被翻转，见 `clamp()` */
const pos = ref({ left: 0, top: 0 });

const actions = computed<ContextAction[]>(() => [
  { key: "reader", label: "精读打开", hint: "在阅读器里打开原文" },
  // 引用网络（B3-24）：读一篇好文章时最自然的下一问是「它引了谁」
  { key: "graph", label: "相关文献", hint: "以它为中心看引用网络" },
  // 加入集合 ▸（M1-4）：有集合时才出这一项（子菜单列全部集合）
  ...((props.collections ?? []).length > 0
    ? [{ key: "add-to-collection", label: "加入集合 ▸", hint: "把这一篇加入某个集合" }]
    : []),
  { key: "cite", label: "加入引用池", hint: "加入某篇论文的参考文献" },
  { key: "copy", label: "复制引文", hint: "GB/T 7714 一条，含 DOI" },
  { key: "tag", label: "加标签", hint: "追加一个标签，已有的不动" },
  // 移出集合（M1-3）：只在集合视图里出现；不删文献
  ...(props.inCollection
    ? [{ key: "pull-collection", label: "移出当前集合", hint: "只是从这个集合里移出，文献不删" }]
    : []),
  {
    key: "remove",
    label: "删除",
    hint: props.canEdit ? "同时删除原文文件，不可撤销" : "别人的文献不能删除",
    disabled: !props.canEdit,
    danger: true,
  },
]);

const enabledIndexes = computed(() =>
  actions.value.map((item, index) => (item.disabled ? -1 : index)).filter((i) => i >= 0),
);

/**
 * 把菜单摆到不越界的位置。
 *
 * 只做「贴边翻转」而不是「贴边平移」：翻转后菜单与光标的相对关系不变
 * （仍在左上方），而平移会让它离开光标很远，用户要点的时候还得找。
 *
 * 尺寸取 `rootRef` 的实测值 —— 高度随项目数变化，写死会错。
 * 算术本身在 `utils/contextMenu.ts`（纯函数，有单测）。
 */
async function place(): Promise<void> {
  // 先摆到光标处，量出真实尺寸再修正 —— 高度随项目数变化，写死会错
  pos.value = { left: props.x, top: props.y };
  await nextTick();
  const el = rootRef.value;
  if (el === null) return;
  const rect = el.getBoundingClientRect();
  pos.value = placeMenu(
    { x: props.x, y: props.y },
    { width: rect.width, height: rect.height },
    { width: window.innerWidth, height: window.innerHeight },
  );
}

watch(
  () => [props.visible, props.x, props.y],
  () => {
    if (!props.visible) return;
    activeIndex.value = enabledIndexes.value[0] ?? 0;
    void place();
  },
  { immediate: true },
);

watch(
  () => props.visible,
  async (open) => {
    if (!open) {
      subOpen.value = false;
      return;
    }
    subOpen.value = false;
    await nextTick();
    // 焦点进菜单：不然「按 Esc 关闭」要先点一下菜单才生效
    rootRef.value?.focus();
  },
);

function run(action: ContextAction): void {
  if (action.disabled) return;
  emit("action", action.key);
  emit("close");
}

/* ---- 「加入集合 ▸」子菜单（M1-4） ----
 *
 * 鼠标：`.ctx-menu__group:hover .ctx-menu__sub` 展开（纯 CSS，不需要 JS）。
 * 键盘：Enter / 点击父项 → `openSub()` 把焦点送进第一个子项；
 *      子项是普通 button（回车即触发），Esc 或 ← 收回子菜单。
 * 选完 → `add-collection:<id>` 交给父组件调接口。 */
const subOpen = ref(false);
const subMenuRef = ref<HTMLElement | null>(null);

function openSub(): void {
  subOpen.value = true;
  void nextTick(() => {
    subMenuRef.value?.querySelector<HTMLButtonElement>("button")?.focus();
  });
}

function pickCollection(id: string): void {
  emit("action", `add-collection:${id}`);
  emit("close");
}

function onSubKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" || event.key === "ArrowLeft") {
    event.preventDefault();
    event.stopPropagation();
    subOpen.value = false;
    rootRef.value?.focus();
  }
}

function move(step: 1 | -1): void {
  const allowed = enabledIndexes.value;
  if (allowed.length === 0) return;
  const current = allowed.indexOf(activeIndex.value);
  const next = allowed[(current + step + allowed.length) % allowed.length];
  activeIndex.value = next;
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") {
    event.preventDefault();
    emit("close");
    return;
  }
  if (event.key === "ArrowDown") {
    event.preventDefault();
    move(1);
    return;
  }
  if (event.key === "ArrowUp") {
    event.preventDefault();
    move(-1);
    return;
  }
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    const action = actions.value[activeIndex.value];
    if (action === undefined) return;
    // 「加入集合 ▸」不是动作而是入口：回车/空格 = 展开子菜单并把焦点送进去
    if (action.key === "add-to-collection") {
      openSub();
      return;
    }
    run(action);
  }
}

/**
 * 点菜单外关闭。
 *
 * 用 `mousedown` 而不是 `click`：click 要等 mouseup，而用户按住拖出菜单外
 * 松手时 click 不会触发（target 不是同一个元素），菜单就关不掉了。
 *
 * 还要拦 `contextmenu`：在另一行再右键时，先关旧菜单再开新菜单 ——
 * 否则屏幕上会同时有两个。
 */
function onDocumentPointer(event: Event): void {
  const el = rootRef.value;
  if (el !== null && event.target instanceof Node && el.contains(event.target)) {
    return;
  }
  emit("close");
}

function onViewportChange(): void {
  emit("close");
}

onMounted(() => {
  document.addEventListener("mousedown", onDocumentPointer, true);
  document.addEventListener("contextmenu", onDocumentPointer, true);
  window.addEventListener("scroll", onViewportChange, true);
  window.addEventListener("resize", onViewportChange);
});

onBeforeUnmount(() => {
  document.removeEventListener("mousedown", onDocumentPointer, true);
  document.removeEventListener("contextmenu", onDocumentPointer, true);
  window.removeEventListener("scroll", onViewportChange, true);
  window.removeEventListener("resize", onViewportChange);
});
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible && doc !== null"
      ref="rootRef"
      class="ctx-menu"
      role="menu"
      tabindex="-1"
      aria-label="文献操作"
      :style="{ left: `${pos.left}px`, top: `${pos.top}px` }"
      @keydown="onKeydown"
      @contextmenu.prevent
    >
      <p class="ctx-menu__title" :title="doc.title">{{ doc.title }}</p>
      <template v-for="(action, index) in actions" :key="action.key">
        <!-- 「加入集合 ▸」：悬停展开子菜单（纯 CSS）+ 键盘 Enter / 点击展开（openSub） -->
        <div
          v-if="action.key === 'add-to-collection'"
          class="ctx-menu__group"
          @mouseleave="subOpen = false"
        >
          <button
            type="button"
            role="menuitem"
            class="ctx-menu__item ctx-menu__item--parent"
            :class="{ 'is-active': index === activeIndex || subOpen }"
            :title="action.hint ?? ''"
            aria-haspopup="menu"
            :aria-expanded="subOpen"
            @mouseenter="activeIndex = index"
            @click="openSub()"
          >
            {{ action.label }}
          </button>
          <div
            ref="subMenuRef"
            class="ctx-menu__sub"
            :class="{ 'is-open': subOpen }"
            role="menu"
            aria-label="选择集合"
            @keydown="onSubKeydown"
          >
            <button
              v-for="c in collections ?? []"
              :key="c.id"
              type="button"
              role="menuitem"
              class="ctx-menu__subitem"
              :style="{ paddingLeft: `${12 + c.depth * 10}px` }"
              @click="pickCollection(c.id)"
            >
              {{ c.name }}
            </button>
          </div>
        </div>
        <button
          v-else
          type="button"
          role="menuitem"
          class="ctx-menu__item"
          :class="{
            'is-active': index === activeIndex,
            'is-danger': action.danger === true,
            'is-disabled': action.disabled === true,
          }"
          :disabled="action.disabled === true"
          :title="action.hint ?? ''"
          @mouseenter="!action.disabled && (activeIndex = index)"
          @click="run(action)"
        >
          {{ action.label }}
        </button>
      </template>
    </div>
  </Teleport>
</template>

<style scoped>
/* 尺寸与配色必须**写在这里**：父组件的 scoped 选择器够不到子组件内部节点
   （父组件的 data-v 只加在子组件根元素上）。这也是「teleport 后样式失效」
   这句话的真实成因 —— 不是 teleport 的问题。 */
.ctx-menu {
  position: fixed;
  z-index: var(--z-menu);
  min-width: 168px;
  max-width: 260px;
  padding: 4px 0;
  border: 1px solid var(--rule, #e2e2dc);
  background: var(--paper-0, #fff);
  box-shadow: 0 10px 28px -12px rgba(0, 0, 0, 0.4);
  outline: none;
}

.ctx-menu__title {
  margin: 0;
  padding: 6px 12px 8px;
  border-bottom: 1px solid var(--rule, #e2e2dc);
  font-size: 11px;
  line-height: 1.5;
  color: var(--ink-400, #6b7178);
  /* 标题只用来确认「我点的是哪一行」，长了就截断 —— 撑宽菜单会把右侧项挤到屏幕外 */
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ctx-menu__item {
  display: block;
  width: 100%;
  padding: 7px 12px;
  border: 0;
  background: transparent;
  font-size: 11.5px;
  line-height: 1.5;
  text-align: left;
  color: var(--ink-900, #16181d);
  cursor: pointer;
}

.ctx-menu__item.is-active:not(.is-disabled) {
  background: var(--paper-2, #efefea);
}

.ctx-menu__item.is-danger {
  color: var(--seal, #b23a28);
}

.ctx-menu__item.is-disabled {
  color: var(--ink-400, #6b7178);
  cursor: not-allowed;
}

/* ---- 「加入集合 ▸」子菜单（M1-4） ---- */
.ctx-menu__group {
  position: relative;
}

.ctx-menu__sub {
  display: none;
  position: absolute;
  left: 100%;
  top: -4px;
  z-index: 1;
  min-width: 150px;
  max-width: 240px;
  max-height: 320px;
  overflow-y: auto;
  padding: 4px 0;
  border: 1px solid var(--rule, #e2e2dc);
  background: var(--paper-0, #fff);
  box-shadow: 0 10px 28px -12px rgba(0, 0, 0, 0.4);
}

/* 鼠标悬停展开（纯 CSS）；键盘展开靠 .is-open */
.ctx-menu__group:hover .ctx-menu__sub,
.ctx-menu__sub.is-open {
  display: block;
}

.ctx-menu__subitem {
  display: block;
  width: 100%;
  padding: 6px 12px;
  border: 0;
  background: transparent;
  font-size: 11.5px;
  line-height: 1.5;
  text-align: left;
  color: var(--ink-900, #16181d);
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ctx-menu__subitem:hover,
.ctx-menu__subitem:focus-visible {
  background: var(--paper-2, #efefea);
  outline: none;
}
</style>
