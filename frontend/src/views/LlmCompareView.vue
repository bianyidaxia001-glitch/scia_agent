<script setup lang="ts">
/**
 * 大模型对比（B3/B4/B6）。
 *
 * ## 这页要回答的问题
 *
 * 学长原话：「两个对比一下，因为本地的没有 token 消耗，不花钱」。
 * 所以一张表要说清三件事：花多少 token、等多久、算不算钱。
 *
 * ## 为什么把「答案正文」也并排显示
 *
 * 只给数字容易被问「那质量呢」。把回答摆在一起，读者自己就能看出
 * 便宜的那个是不是只答了半句 —— 比任何自动评分都可信。
 */
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";

import { ApiRequestError } from "@/api/http";
import {
  apiCompareModels,
  apiListProviders,
  type CompareItem,
  type CompareResponse,
  type ProviderInfo,
} from "@/api/llm";

import EmptyState from "@/components/EmptyState.vue";
import PromptComparePanel from "@/components/llm/PromptComparePanel.vue";

const loadingProviders = ref(false);
/** 两种对比模式：比模型 / 比提示词（S4-1） */
const mode = ref<"models" | "prompts">("models");
const providers = ref<ProviderInfo[]>([]);
const providersMessage = ref("");
const howToFix = ref<string | null>(null);

const selected = ref<string[]>([]);
const prompt = ref("");
const running = ref(false);
const result = ref<CompareResponse | null>(null);

const PRESETS: Array<{ label: string; text: string }> = [
  { label: "概念解释", text: "用一句话解释双重差分法，并说明它为什么能识别因果效应。" },
  {
    label: "文献点评",
    text: "一篇论文用票据市场统一作为准自然实验，检验其对企业信息披露质量的影响。这个识别策略的主要威胁是什么？",
  },
  {
    label: "写作润色",
    text: "把这句话改得更学术：「这个政策出来之后，企业的违规行为少了很多。」",
  },
];

async function loadProviders(): Promise<void> {
  loadingProviders.value = true;
  try {
    const data = await apiListProviders();
    providers.value = data.items;
    providersMessage.value = data.message;
    howToFix.value = data.how_to_fix;
    // 默认全选：这页的目的就是"都跑一遍看差异"
    selected.value = data.items.map((item) => item.id);
  } catch (error) {
    providersMessage.value =
      error instanceof ApiRequestError ? error.message : "读取模型列表失败";
  } finally {
    loadingProviders.value = false;
  }
}

async function run(): Promise<void> {
  if (!prompt.value.trim()) {
    ElMessage.warning("先写一个问题");
    return;
  }
  if (selected.value.length === 0) {
    ElMessage.warning("至少选一个模型");
    return;
  }
  running.value = true;
  result.value = null;
  try {
    result.value = await apiCompareModels({
      prompt: prompt.value.trim(),
      provider_ids: selected.value,
      temperature: 0,
    });
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "对比失败，请稍后重试"
    );
  } finally {
    running.value = false;
  }
}

/* ---------------- 派生指标 ---------------- */

/** 成功的结果按耗时排序，最快在前 —— 「快多少」是这页的第一读点。 */
const ranked = computed<CompareItem[]>(() => {
  const items = result.value?.items ?? [];
  return [...items].sort((a, b) => {
    if (a.ok !== b.ok) return a.ok ? -1 : 1;
    return a.latency_ms - b.latency_ms;
  });
});

const baseline = computed<CompareItem | null>(() => {
  const ok = ranked.value.filter((item) => item.ok);
  return ok.length > 0 ? ok[0] : null;
});

/** 相对最快那次的倍数。只对成功项有意义。 */
function ratioOf(item: CompareItem, field: "latency_ms" | "total_tokens"): string {
  const base = baseline.value;
  if (!base || !item.ok || item === base) return "—";
  const baseValue = base[field];
  const value = item[field];
  if (baseValue === null || baseValue === undefined || baseValue === 0) return "—";
  if (value === null || value === undefined) return "—";
  return `${(value / baseValue).toFixed(1)}×`;
}

/** token 数可能缺失（端点不回 usage），显示「—」而不是 0。 */
function fmt(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : String(value);
}

function fmtLatency(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`;
}

/** 把技术性错误码翻成能照做的下一步。 */
function hintOf(item: CompareItem): string {
  if (item.ok) return "";
  if (item.error_kind === "not_configured") {
    return "该模型还没配好。检查 .env 里这个 provider 的三行配置是否齐全。";
  }
  if (item.error_kind === "network") {
    return "端点连不上。本地模型要确认已启动（ollama list 能看到模型）；云端要确认网络与 Key 有效。";
  }
  return "上游返回的内容解析不了，通常是模型名写错或该模型不支持当前请求格式。";
}

onMounted(loadProviders);
</script>

<template>
  <div class="llm-page">
    <!-- 页头走 Page Shell（P2-1 · 3a）。eyebrow 用「工具」——
         这页与 AgentsView 属扩展工具，不在今日/文献/研究/产出 四段主流程里。 -->
    <header class="page-head">
      <div class="page-head__text">
        <p class="page-eyebrow">工具</p>
        <h1>大模型对比</h1>
        <p class="page-sub">同一问题并排对比多个模型</p>
      </div>
    </header>

    <!-- 概览条：模型数 + 能不能切 + 有没有视觉 -->
    <section class="ov-strip">
      <div class="ov-strip__stats">
        <div class="ov-item">
          <em>{{ providers.length }}</em>
          <label>个模型</label>
        </div>
        <div class="ov-item">
          <em>{{ providers.filter((p) => p.is_local).length }}</em>
          <label>个本地</label>
        </div>
        <div class="ov-item">
          <em>{{ result?.items.filter((i) => i.ok).length ?? 0 }}</em>
          <label>本次成功</label>
        </div>
      </div>
      <span class="ov-strip__msg">{{ providersMessage }}</span>
    </section>

    <div v-if="howToFix" class="warn-banner">
      <strong>模型还没配置：</strong>{{ providersMessage }}
      <div class="warn-banner__fix">配置方式：<code>{{ howToFix }}</code></div>
    </div>

    <div class="llm-workspace">
      <div class="llm-main">
        <div class="mode-switch">
          <el-radio-group v-model="mode" size="small">
            <el-radio-button value="models">多模型对比</el-radio-button>
            <el-radio-button value="prompts">双提示词对比</el-radio-button>
          </el-radio-group>
          <span class="mode-switch__hint">
            提示词对比固定同一个模型，只让「写什么提示词」这一个变量变
          </span>
        </div>

        <PromptComparePanel v-if="mode === 'prompts'" :providers="providers" />

        <template v-else>
        <section class="card">
          <header class="card__head">
            <h2>提问</h2>
            <div class="presets">
              <button
                v-for="preset in PRESETS"
                :key="preset.label"
                type="button"
                class="preset"
                @click="prompt = preset.text"
              >
                {{ preset.label }}
              </button>
            </div>
          </header>
          <el-input
            v-model="prompt"
            type="textarea"
            :rows="4"
            maxlength="4000"
            show-word-limit
            resize="none"
            placeholder="写一道两个模型都能答的题，这样对比才有意义"
          />
          <div class="run-row">
            <el-checkbox-group v-model="selected" size="small">
              <el-checkbox v-for="p in providers" :key="p.id" :value="p.id">
                {{ p.label }}
                <span v-if="p.is_local" class="tag-local">本地</span>
              </el-checkbox>
            </el-checkbox-group>
            <el-button type="primary" :loading="running" @click="run">开始对比</el-button>
          </div>
        </section>

        <section v-if="result" class="card">
          <header class="card__head">
            <h2>对比结果</h2>
            <span class="card__hint">{{ result.message }}</span>
          </header>

          <table class="cmp-table">
            <thead>
              <tr>
                <th>模型</th>
                <th class="num">耗时</th>
                <th class="num">相对</th>
                <th class="num">prompt</th>
                <th class="num">输出</th>
                <th class="num">合计 token</th>
                <th class="num">相对</th>
                <th>费用</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in ranked" :key="item.provider_id" :class="{ 'row--fail': !item.ok }">
                <td>
                  <div class="model-cell">
                    <span class="model-name">{{ item.label }}</span>
                    <span class="model-id">{{ item.model }}</span>
                  </div>
                </td>
                <td class="num">{{ item.ok ? fmtLatency(item.latency_ms) : "—" }}</td>
                <td class="num">{{ ratioOf(item, "latency_ms") }}</td>
                <td class="num">{{ fmt(item.prompt_tokens) }}</td>
                <td class="num">{{ fmt(item.completion_tokens) }}</td>
                <td class="num strong">{{ fmt(item.total_tokens) }}</td>
                <td class="num">{{ ratioOf(item, "total_tokens") }}</td>
                <td>
                  <el-tag v-if="item.is_local" size="small" type="success">不花钱</el-tag>
                  <el-tag v-else size="small" type="warning">按 token 计费</el-tag>
                </td>
              </tr>
            </tbody>
          </table>

          <!-- 失败项单独说明：只显示成功的会让读者以为「另一个没跑」 -->
          <div v-if="!result.any_ok" class="all-fail">
            <p class="all-fail__title">所有模型都没成功。逐条原因：</p>
            <ul>
              <li v-for="item in result.items" :key="item.provider_id">
                <strong>{{ item.label }}</strong>：{{ item.error }}
                <br >
                <span class="all-fail__hint">{{ hintOf(item) }}</span>
              </li>
            </ul>
            <p v-if="result.how_to_fix" class="all-fail__fix">
              下一步：<code>{{ result.how_to_fix }}</code>
            </p>
          </div>

          <div class="answers">
            <article
              v-for="item in ranked"
              :key="`ans-${item.provider_id}`"
              class="answer"
              :class="{ 'answer--fail': !item.ok }"
            >
              <header class="answer__head">
                <span class="answer__name">{{ item.label }}</span>
                <span v-if="item.ok" class="answer__meta">{{ fmt(item.total_tokens) }} token</span>
                <el-tag v-else size="small" type="danger">调用失败</el-tag>
              </header>
              <p v-if="item.ok" class="answer__text">{{ item.text }}</p>
              <div v-else class="answer__error">
                <p>{{ item.error }}</p>
                <p class="answer__hint">{{ hintOf(item) }}</p>
              </div>
            </article>
          </div>
        </section>

        <!-- fill：`.llm-main` 是 flex column，空态默认只占内容高（215px / 容器 608px = 35%）。
             加 fill 后撑满剩余空间并居中（P3-⑰）。 -->
        <EmptyState
          v-else-if="!running"
          fill
          description="还没有对比结果"
          hint="写一道题、勾选要对比的模型，点「开始对比」。token 与耗时都来自模型返回的真实用量，不是估算。"
          tone="document"
        />
        </template>
      </div>

      <!-- 右栏：模型清单常驻，看清每个是什么 -->
      <!-- 右栏内容可能超过一屏（可滚动），键盘要能聚焦进去才能滚 -->
      <aside class="llm-side" tabindex="0" aria-label="模型清单与阅读提示（可滚动）">
        <section class="side-card">
          <header class="side-card__head">
            <h3>已配置模型</h3>
          </header>
          <div v-loading="loadingProviders" class="side-list">
            <div v-for="p in providers" :key="p.id" class="side-item">
              <div class="side-item__row">
                <span class="side-item__name">{{ p.label }}</span>
                <el-tag v-if="p.is_local" size="small" type="success">本地</el-tag>
              </div>
              <span class="side-item__model">{{ p.model }}</span>
              <span class="side-item__flags">
                <span v-if="p.supports_vision">可读图</span>
                <span v-else>仅文字</span>
              </span>
            </div>
            <p v-if="providers.length === 0" class="side-empty">还没有配置任何模型</p>
          </div>
        </section>

        <section class="side-card side-card--tip">
          <header class="side-card__head">
            <h3>怎么读这张表</h3>
          </header>
          <ul class="tip-list">
            <li><strong>耗时</strong>：串行实测，会受网络影响，看相对倍数比看绝对值可靠。</li>
            <li><strong>token</strong>：来自模型返回的 usage 字段，不是按字数估算。</li>
            <li><strong>费用</strong>：本地模型不产生 token 费用，只烧电。</li>
            <li>「—」表示该端点没返回这个数，不是 0。</li>
          </ul>
        </section>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.llm-page > .page-head {
  margin-bottom: 0;
}

.llm-page {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
  height: 100%;
  min-height: 0;
  /* 宽度上限 + 居中（R1）：设了 max-width 就必须居中，
     否则宽屏下内容贴左、右侧留一大片白，看起来像页面没做完。 */
  max-width: 1440px;
  margin-inline: auto;
}

.llm-page > .ov-strip,
.llm-page > .warn-banner {
  flex: 0 0 auto;
}

.ov-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 10px 16px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface, #fff);
  box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0, 0, 0, 0.05));
}

.ov-strip__stats {
  display: flex;
  gap: 28px;
  flex-wrap: wrap;
}

.ov-item {
  display: flex;
  flex-direction: column;
  gap: 1px;
  line-height: 1.2;
}

.ov-item em {
  font-style: normal;
  font-size: 30px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
  font-variant-numeric: tabular-nums;
}

.ov-item label {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.ov-strip__msg {
  font-size: var(--scia-fs-md);
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.warn-banner {
  padding: 10px 14px;
  border-radius: var(--r-0, 0);
  background: var(--scia-tone-amber-bg);
  border: 1px solid var(--scia-tone-amber-border);
  font-size: var(--scia-fs-md);
  line-height: 1.7;
  color: var(--scia-tone-amber-dark);
}

.warn-banner__fix {
  margin-top: 4px;
}

.warn-banner__fix code {
  padding: 1px 6px;
  border-radius: var(--r-0, 0);
  background: rgba(0, 0, 0, 0.06);
  font-size: var(--scia-fs-xs, 11.5px);
}

.llm-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 236px;
  gap: 14px;
  flex: 1 1 auto;
  min-height: 0;
}

.llm-main {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
  overflow-y: auto;
  padding-right: 2px;
}

.llm-side {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
  overflow-y: auto;
}

.card {
  padding: 14px 16px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface, #fff);
  box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0, 0, 0, 0.05));
}

.card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.card__head h2 {
  margin: 0;
  font-size: var(--scia-fs-lg, 17px);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.card__hint {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.presets {
  display: flex;
  gap: 6px;
}

.preset {
  padding: 2px 8px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 999px;
  background: none;
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-secondary, var(--scia-text-body));
  cursor: pointer;
}

.preset:hover {
  border-color: var(--ink-900, #16181d);
  color: var(--ink-900, #16181d);
}

.run-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.tag-local {
  /* 2026-12-02：绿色 #15803d → 墨。
     「本地」是分类不是警报 —— v2 的判据是「颜色只表达要不要现在处理」，
     分类靠文字与位置。全站同时只允许 3 处红，不能被「本地/云端」占掉。 */
  color: var(--ink-600, #3d434b);
  font-size: var(--fs-label, 11.5px);
}

/* ---- 对比表 ---- */
.cmp-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--scia-fs-md);
}

.cmp-table th,
.cmp-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--scia-border, #eef0f3);
  text-align: left;
  vertical-align: middle;
}

.cmp-table th {
  font-size: var(--scia-fs-xs, 11.5px);
  font-weight: 500;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  background: var(--scia-bg-subtle, #f7f9fc);
}

.cmp-table .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.cmp-table .strong {
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.row--fail td {
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.model-cell {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.model-name {
  color: var(--scia-text-title, var(--scia-text-title));
}

.model-id {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

/* ---- 答案并排 ---- */
.answers {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 12px;
  margin-top: 14px;
}

/* 密度：纵向接 --scia-list-pad-card（10/7/4），横向 14px 固定。
   每行一条模型回答，切换角色时条目会一起变紧，是这一页唯一能看出三端差异的地方。 */
.answer {
  padding: var(--scia-list-pad-card, 10px) 14px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-bg-subtle, #f9fafb);
}

.answer--fail {
  border-color: var(--scia-tone-red-border);
  background: var(--scia-tone-red-bg);
}

.answer__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.answer__name {
  font-size: var(--scia-fs-md);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.answer__meta {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

.answer__text {
  margin: 0;
  font-size: var(--scia-fs-md);
  line-height: 1.75;
  color: var(--scia-text-secondary, var(--scia-text-body));
  white-space: pre-wrap;
}

.answer__error {
  font-size: var(--scia-fs-xs, 11.5px);
  line-height: 1.7;
  color: var(--scia-tone-red-strong);
}

.answer__error p {
  margin: 0 0 4px;
}

.answer__hint {
  color: var(--scia-tone-amber-dark);
}

.all-fail {
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid var(--scia-tone-red-border);
  border-radius: var(--r-0, 0);
  background: var(--scia-tone-red-bg);
  font-size: var(--scia-fs-md);
  line-height: 1.7;
  color: var(--scia-tone-red-strong);
}

.all-fail__title {
  margin: 0 0 6px;
  font-weight: 600;
}

.all-fail ul {
  margin: 0;
  padding-left: 20px;
}

.all-fail__hint {
  color: var(--scia-tone-amber-dark);
}

.all-fail__fix {
  margin: 8px 0 0;
}

.all-fail__fix code {
  padding: 1px 6px;
  border-radius: var(--r-0, 0);
  background: rgba(0, 0, 0, 0.06);
  font-size: var(--scia-fs-xs, 11.5px);
}

/* ---- 右栏 ---- */
.side-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 13px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface, #fff);
  box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0, 0, 0, 0.05));
}

.side-card--tip {
  background: var(--scia-bg-subtle, #f7f9fc);
}

.side-card__head h3 {
  margin: 0;
  font-size: var(--scia-fs-md);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.side-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.side-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--scia-border, #eef0f3);
}

.side-item:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.side-item__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.side-item__name {
  font-size: var(--scia-fs-md);
  color: var(--scia-text-title, var(--scia-text-title));
}

.side-item__model,
.side-item__flags {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.side-empty {
  margin: 0;
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.tip-list {
  margin: 0;
  padding-left: 16px;
  font-size: var(--scia-fs-xs, 11.5px);
  line-height: 1.75;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.tip-list strong {
  color: var(--scia-text-title, var(--scia-text-title));
}

@media (max-width: 1080px) {
  .llm-workspace {
    grid-template-columns: minmax(0, 1fr);
  }

  /* 窄屏收起右栏：单列下它会被挤成第二行 283px，
     把主内容区压成一截滚动窗口（390 宽实测：编辑框只露出 65px）。
     模型清单在「模型下拉」里已经能看到，右栏在这宽度下是纯冗余。 */
  .llm-side {
    display: none;
  }
}
/* 模式切换条（S4-1）：一行放下切换 + 一句为什么 */
.mode-switch {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  flex: 0 0 auto;
}

.mode-switch__hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

@media (max-width: 900px) {
  .mode-switch__hint {
    display: none;
  }
}
</style>
