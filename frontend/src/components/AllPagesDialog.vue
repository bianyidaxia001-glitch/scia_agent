<script setup lang="ts">
/**
 * 「全部页面」弹层（L1-1b，2026-12-11）。
 *
 * ## 为什么需要它
 *
 * 侧栏从 15 项收敛到 6 项之后，20 个旧页面在侧栏里看不到了。
 * 用户的判断是「留一个兜底入口」：他知道某页叫什么，就该能直达。
 *
 * ## 为什么不做成第二套导航
 *
 * 它和侧栏的视觉重量必须拉开：侧栏是**常驻**、随时可见、决定日常路径；
 * 这个是**按需打开**、带搜索、按工作台分组。打开它的人心里已经有目标了
 * （"那个叫简报的页面在哪"），所以它优化的是「定位」而不是「探索」——
 * 用列表 + 搜索，不用卡片 + 图标墙。
 *
 * ## 为什么带搜索
 *
 * 20 项排成两组，眼睛扫一遍要十几秒。输入「简」立刻剩 2 项。
 * 搜索框默认聚焦，键盘用户打开就能打字。
 *
 * ## 分组依据
 *
 * 用 `NAV_ITEMS[].absorbs`（同一份数据决定侧栏高亮），不另写一份清单 ——
 * 否则「某个页面被移到别的工作台」时，两处会不一致，而这种不一致
 * 只会在用户点开后发现「它怎么在这组」时暴露。
 */
import { computed, nextTick, ref, watch } from "vue";
import { useRouter } from "vue-router";

import { NAV_ITEMS, TOOL_PAGES } from "@/config/navigation";
import { MENU_LABELS } from "@/config/menuLabels";
import { useAuthStore } from "@/stores/auth";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ (e: "update:modelValue", value: boolean): void }>();

const router = useRouter();
const auth = useAuthStore();

const keyword = ref("");
const searchRef = ref<HTMLInputElement | null>(null);

/** 管理端与开发者工具：不属于任何工作台，单独一组。 */
const OTHER_PAGES = [
  { path: "/llm-compare", label: "大模型对比" },
  { path: "/admin/users", label: "会员审核", roles: ["admin"] },
  { path: "/admin/mentor", label: "导师工作台", roles: ["admin", "mentor"] },
  { path: "/admin/audit-logs", label: "审计日志", roles: ["admin"] },
];

interface Group {
  label: string;
  pages: { path: string; label: string }[];
}

/* ---- 分组（L2 后重写，2026-12-11）----
 *
 * ## 为什么不再按工作台列「它吸收的旧页面」
 *
 * L1 时工作台还是重定向，那就等价于"旧页面的一个入口"，列出全部 19 个是对的。
 *
 * L2 之后 13 个旧页面**已经是某个工作台的页签**（材料 4 / 构思 3 / 验证 2 / 写作 4）。
 * 再列一遍就是重复入口 —— 用户已经能从页签点到，弹层里又出现一次，
 * 会让人怀疑"这两处是不是不一样的页面"。
 *
 * ## 现在的分组
 *
 * ① **工具**：没有对应视图的 6 个（检索 / 知识库 / 领域 / 简报 / 图谱 / 配图理解）。
 *    它们仍然有用、地址仍然有效，只是不在四点主流程上。
 * ② **其他**：开发者工具与三个管理页，按角色过滤。
 *
 * 工作台本身不进弹层 —— 它们在侧栏，是常驻入口。
 */
const groups = computed<Group[]>(() => {
  const kw = keyword.value.trim();

  const tools = [
    {
      label: "工具",
      pages: TOOL_PAGES.map((path) => ({ path, label: MENU_LABELS[path] ?? path })),
    },
  ];

  const role = auth.user?.role ?? "student";
  const others = OTHER_PAGES.filter(
    (page) => page.roles === undefined || page.roles.includes(role),
  ).map((page) => ({ path: page.path, label: page.label }));

  // NAV_ITEMS 仍用于"这是不是一个工作台地址"的判断（过滤掉误入的）
  const workbenchPaths = new Set(NAV_ITEMS.map((item) => item.path));
  const business = tools.map((g) => ({
    label: g.label,
    pages: g.pages.filter((page) => !workbenchPaths.has(page.path)),
  }));

  const all = [...business, { label: "其他", pages: others }];

  if (kw === "") return all.filter((group) => group.pages.length > 0);

  // 有关键词：按名字或路径过滤，空组丢掉
  const lower = kw.toLowerCase();
  return all
    .map((group) => ({
      label: group.label,
      pages: group.pages.filter(
        (page) =>
          page.label.toLowerCase().includes(lower) || page.path.toLowerCase().includes(lower),
      ),
    }))
    .filter((group) => group.pages.length > 0);
});

/** 过滤后一共剩几项（用来在空结果时说一句人话）。 */
const total = computed(() => groups.value.reduce((sum, group) => sum + group.pages.length, 0));

function close(): void {
  emit("update:modelValue", false);
}

function go(path: string): void {
  close();
  void router.push(path);
}

/**
 * 每次打开都清空关键词。
 *
 * 不清空的话，上次搜「简」—— 下次打开只剩简报，用户会以为别的页面没了。
 *
 * ## 聚焦为什么挂在 `@opened` 而不是这里
 *
 * `el-dialog` 的内容是**懒渲染 + 过渡动画**：`modelValue` 变 true 的那一刻，
 * 弹层 DOM 还没插进来，`nextTick` 也只能等到 Vue 的更新队列 flush，
 * 而 dialog 的 body 在动画开始后才挂载 —— `searchRef` 还是 null，
 * `focus()` 静默失败（实测：`document.activeElement` 仍是 body）。
 *
 * `@opened` 是 EP 在入场动画结束时发的事件，那时输入框一定存在。
 */
watch(
  () => props.modelValue,
  (open) => {
    if (open) keyword.value = "";
  },
);

/** 动画结束后聚焦搜索框 —— 键盘用户打开就能打字。 */
function focusSearch(): void {
  void nextTick(() => searchRef.value?.focus());
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="全部页面"
    width="min(92%, 620px)"
    align-center
    @update:model-value="emit('update:modelValue', $event)"
    @opened="focusSearch"
  >
    <p class="allpages__hint">
      侧栏只留 6 项常走的入口。这里能直达所有页面，不用记它在哪一组。
    </p>

    <input
      ref="searchRef"
      v-model="keyword"
      type="text"
      class="allpages__search"
      placeholder="按名字找（如「简报」）"
      aria-label="按名字筛选页面"
    />

    <div v-if="total === 0" class="allpages__empty">
      没有匹配「{{ keyword }}」的页面。换个说法试试，或者清空重看全部。
    </div>

    <div v-else class="allpages__groups">
      <div v-for="group in groups" :key="group.label" class="allpages__group">
        <p class="allpages__group-label">{{ group.label }}</p>
        <div class="allpages__grid">
          <button
            v-for="page in group.pages"
            :key="page.path"
            type="button"
            class="allpages__item"
            :title="page.path"
            @click="go(page.path)"
          >
            {{ page.label }}
          </button>
        </div>
      </div>
    </div>

    <template #footer>
      <span class="allpages__foot">共 {{ total }} 个页面</span>
      <button type="button" class="allpages__close" @click="close">关闭</button>
    </template>
  </el-dialog>
</template>

<style scoped>
.allpages__hint {
  margin: 0 0 12px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-400);
}

/* 输入框不用 el-input：这里只要一个朴素方框，EP 的组件会带一层
   wrapper + 6 个类名，为一行输入付这份复杂度不值。
   聚焦时用主色描边 —— 它是这个弹层唯一需要打字的控件。 */
.allpages__search {
  width: 100%;
  padding: 7px 10px;
  margin-bottom: 16px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-4);
  background: var(--paper-0);
  font-family: inherit;
  font-size: 11.5px;
  color: var(--ink-900);
}

.allpages__search:focus {
  outline: none;
  border-color: var(--scia-primary);
}

.allpages__search::placeholder {
  color: var(--ink-400);
}

.allpages__empty {
  padding: 24px 0;
  font-size: 11.5px;
  color: var(--ink-400);
  text-align: center;
}

.allpages__groups {
  max-height: 52vh;
  overflow-y: auto;
}

.allpages__group + .allpages__group {
  margin-top: 16px;
}

.allpages__group-label {
  margin: 0 0 7px;
  font-size: 11px;
  letter-spacing: 0.06em;
  color: var(--ink-400);
}

/* 2 列而不是 3 列：页名最长 6 个字（「多智能体协作」），
   3 列在 620px 里每列只有 190px，加上内边距会把长名挤成两行。 */
.allpages__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.allpages__item {
  padding: 7px 10px;
  border: 1px solid var(--rule);
  border-radius: var(--r-4);
  background: var(--paper-0);
  font-family: inherit;
  font-size: 11.5px;
  color: var(--ink-600);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.12s ease, color 0.12s ease;
}

.allpages__item:hover {
  border-color: var(--rule-strong);
  color: var(--ink-900);
}

.allpages__foot {
  float: left;
  font-size: 11px;
  line-height: 30px;
  color: var(--ink-400);
}

.allpages__close {
  padding: 5px 14px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-4);
  background: var(--paper-0);
  font-family: inherit;
  font-size: 11.5px;
  color: var(--ink-600);
  cursor: pointer;
}

.allpages__close:hover {
  background: var(--hover-wash);
  color: var(--ink-900);
}
</style>
