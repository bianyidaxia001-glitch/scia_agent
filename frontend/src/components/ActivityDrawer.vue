<script setup lang="ts">
/**
 * 我的操作历史抽屉（C2）。
 *
 * ## 它解决什么
 *
 * 撤销窗口只有 5 秒。超过之后「我刚才批量把文献挪到哪了」「那篇论文我到底删没删」
 * 就无处可查 —— 用户只能凭记忆。审计日志里有全部记录，但那个页面只给管理员看，
 * 而且没有"只看我的"。
 *
 * ## 三条设计约束
 *
 * 1. **只显示自己的**。后端 `actor_id` 是硬条件、没有 admin 分支
 *    （见 `services/activity.py`）。前端不做任何额外过滤 —— 两处过滤会漂移。
 * 2. **默认滤掉登录与检索**。实测演示库 54% 是登录、25% 是 `rag.search`，
 *    不滤的话第一屏全是噪音，面板等于废掉。给一个开关让人主动打开。
 * 3. **失败与被拒要显眼，并且显示原因**。「以为删掉了其实被拒」是最需要回看的情况。
 *
 * ## 为什么用抽屉而不是弹窗
 *
 * 历史是"边看边操作"的场景：看到"10 分钟前删了《X》"，可能想立刻去文献库找回来。
 * 抽屉不遮住主区，点链接跳转后还能拉回来继续看。
 */
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";

import { apiMyActivity } from "@/api/activity";
import { ApiRequestError } from "@/api/http";
import { AUDIT_ACTION_LABELS } from "@/constants/labels";
import type { ActivityItem } from "@/types/api";
import { detailSummary, groupByDay, resultMeta, summaryText, targetRoute } from "@/utils/activity";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean] }>();

const router = useRouter();

const PAGE_SIZE = 30;

const loading = ref(false);
const error = ref("");
const items = ref<ActivityItem[]>([]);
const total = ref(0);
const notSuccess = ref(0);
const page = ref(1);
const includeNoise = ref(false);

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (value) => emit("update:modelValue", value),
});

const groups = computed(() => groupByDay(items.value));
const summary = computed(() => summaryText(total.value, notSuccess.value));
const hasMore = computed(() => items.value.length < total.value);

async function load(reset = false) {
  if (reset) page.value = 1;
  loading.value = true;
  error.value = "";
  try {
    const data = await apiMyActivity({
      page: page.value,
      pageSize: PAGE_SIZE,
      includeNoise: includeNoise.value,
    });
    items.value = reset ? data.items : [...items.value, ...data.items];
    total.value = data.total;
    notSuccess.value = data.not_success;
  } catch (e: unknown) {
    error.value = e instanceof ApiRequestError ? e.message : "加载失败，请稍后重试";
  } finally {
    loading.value = false;
  }
}

function loadMore() {
  page.value += 1;
  void load();
}

/** 动作中文名。缺映射时退回动作码 —— 一眼能看出漏了哪一条。 */
function actionLabel(action: string): string {
  return AUDIT_ACTION_LABELS[action] ?? action;
}

/** 能不能点：只有"有单条详情页"的类型给链接。 */
function routeOf(item: ActivityItem): string | null {
  return targetRoute(item.target_type);
}

function go(item: ActivityItem): void {
  const route = routeOf(item);
  if (!route) return;
  visible.value = false;
  void router.push(route);
}

function toggleNoise(): void {
  includeNoise.value = !includeNoise.value;
  void load(true);
}

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return;
    // 每次打开重新从第一页拉：撤销窗口只有 5 秒，历史必须是最新的
    void load(true);
  },
);
</script>

<template>
  <el-drawer v-model="visible" title="我的操作历史" size="440px" class="activity">
    <div class="activity__head">
      <p v-if="summary" class="activity__summary">{{ summary }}</p>
      <el-button size="small" text type="primary" @click="toggleNoise">
        {{ includeNoise ? "只看改动的" : "也看登录与检索" }}
      </el-button>
    </div>

    <div v-if="error" class="activity__error">{{ error }}</div>

    <EmptyState
      v-else-if="!loading && items.length === 0"
      tone="inbox"
      description="还没有操作记录"
      hint="你做的每一件事（录入、编辑、删除、导出）都会记在这里，保留 5 秒内可撤销。"
    />

    <div v-else class="activity__list">
      <section v-for="group in groups" :key="group.key" class="activity__group">
        <h3 class="activity__day">{{ group.label }}</h3>
        <ul class="activity__items">
          <li v-for="item in group.items" :key="item.id" class="activity__item">
            <span class="activity__dot" :class="`activity__dot--${resultMeta(item.result).tone}`" />
            <div class="activity__body">
              <div class="activity__line">
                <span class="activity__action">{{ actionLabel(item.action) }}</span>
                <!-- 只在非成功时显示标签：成功是绝大多数，全都标「成功」等于没标 -->
                <el-tag
                  v-if="item.result !== 'success'"
                  size="small"
                  type="danger"
                  class="activity__result"
                >
                  {{ resultMeta(item.result).label }}
                </el-tag>
                <span class="activity__time">{{ formatDateTime(item.created_at).slice(11, 16) }}</span>
              </div>

              <p v-if="detailSummary(item.detail)" class="activity__detail">
                {{ detailSummary(item.detail) }}
              </p>

              <!-- 失败/被拒必须给原因，否则用户不知道下一步该做什么 -->
              <p v-if="item.reason" class="activity__reason">
                {{ item.reason }}
              </p>

              <button
                v-if="routeOf(item)"
                type="button"
                class="activity__link"
                @click="go(item)"
              >
                去{{ routeOf(item) === "/library" ? "文献库" : "对应页面" }} →
              </button>
            </div>
          </li>
        </ul>
      </section>

      <div v-if="hasMore" class="activity__more">
        <el-button size="small" :loading="loading" @click="loadMore">
          加载更多（已显示 {{ items.length }} / {{ total }}）
        </el-button>
      </div>
    </div>
  </el-drawer>
</template>

<style>
/* 非 scoped：el-drawer 被 teleport 到 body，scoped 的 [data-v] 跟不过去
   （同一个坑在 DuplicateScanDialog / GlobalSearchPalette 里踩过两次）。
   选择器全部以 `.activity` 开头。 */
.activity .el-drawer__body {
  display: flex;
  flex-direction: column;
  padding: 0 var(--scia-space-4) var(--scia-space-4);
  overflow: hidden;
}

.activity__head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-2);
  padding: var(--scia-space-3) 0;
}

.activity__summary {
  margin: 0;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.activity__error {
  padding: var(--scia-space-3);
  border-radius: var(--scia-radius);
  background: var(--el-fill-color-light);
  color: var(--el-color-danger);
  font-size: var(--scia-fs-xs);
}

.activity__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.activity__group {
  margin-bottom: var(--scia-space-3);
}

/* 日期分隔：整行一条细线 + 小字，比"卡片分组"轻，一天几十条时读起来不累 */
.activity__day {
  position: sticky;
  top: 0;
  z-index: 1;
  margin: 0 0 var(--scia-space-1);
  padding: var(--scia-space-1) 0;
  background: var(--scia-surface, #ffffff);
  font-size: var(--scia-fs-2xs);
  font-weight: 500;
  color: var(--scia-text-muted);
}

.activity__items {
  list-style: none;
  margin: 0;
  padding: 0;
}

.activity__item {
  display: flex;
  align-items: flex-start;
  gap: var(--scia-space-2);
  padding: var(--scia-space-2) 0;
  border-bottom: 1px dashed var(--el-border-color-lighter);
}

.activity__item:last-child {
  border-bottom: none;
}

/* 圆点只表达"成功/没成功"两态 —— 不给每种动作分配颜色（那会变成彩虹） */
.activity__dot {
  flex: none;
  width: 6px;
  height: 6px;
  margin-top: 7px;
  border-radius: 50%;
}

.activity__dot--ok {
  background: var(--scia-tone-green-fg);
}

.activity__dot--bad {
  background: var(--scia-tone-red-fg);
}

.activity__body {
  flex: 1;
  min-width: 0;
}

.activity__line {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
}

.activity__action {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-title);
}

.activity__result {
  flex: none;
}

.activity__time {
  margin-left: auto;
  flex: none;
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.activity__detail {
  margin: 2px 0 0;
  font-size: var(--scia-fs-2xs);
  line-height: 1.55;
  color: var(--scia-text-body);
  overflow-wrap: anywhere;
}

.activity__reason {
  margin: 2px 0 0;
  font-size: var(--scia-fs-2xs);
  line-height: 1.55;
  color: var(--scia-tone-red-fg);
}

.activity__link {
  margin-top: var(--scia-space-1);
  padding: 0;
  border: none;
  background: none;
  color: var(--scia-primary);
  font-size: var(--scia-fs-2xs);
  cursor: pointer;
}

.activity__link:hover {
  text-decoration: underline;
}

.activity__more {
  padding: var(--scia-space-3) 0;
  text-align: center;
}
</style>
