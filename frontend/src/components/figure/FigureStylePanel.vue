<script setup lang="ts">
/**
 * 科研绘图的右侧参数面板（2026-11-22 从 `FigureView.vue` 拆出；2026-12-20 V4-2 改成 Origin 式常驻参数面板）。
 *
 * ## 为什么从「抽屉里一长条」改成「分组 + 折叠」
 *
 * 旧版样式抽屉一打开是一列 17 个控件（预设 / 标题 / 轴名 / 滑块 / 配色 / 图例 / 开关 / 比例…），
 * 没有分组标题 —— 想调字号得先在一堆控件里找。Origin 的 Plot Details 是把参数按
 * 「图型 / 坐标轴 / 字号 / 配色 / 图例」分块放的：**同一类的改一个地方，找得到再谈改得快**。
 *
 * 每组是一段可折叠的 `section`（默认全展开；折叠是为了让用户自己腾地方，不是藏功能）。
 *
 * ## 为什么用 `defineModel` 直连
 *
 * 全部是「改一个值 → 图重画」的开关，没有业务逻辑：父组件写 `v-model:title="title"`，
 * 这里拿到的就是那个 ref 本身，双向同步由框架负责。17 个字段逐个 emit 要写 17 段
 * `emit("update:xxx", v)`，比 17 个 defineModel 啰嗦一倍，而且漏一个就静默不同步。
 *
 * 只读的：`kind`（决定哪些控件出现，也是「图型」下拉的当前值）、`axisHint`（饼图/雷达图用不到坐标轴的提示）。
 */
import { computed, ref } from "vue";

import { KIND_GROUPS, KINDS, PALETTES, STYLE_PRESETS } from "@/constants/figure";
import type { ChartKind, FigureStyle, LegendPos, Ratio } from "@/types/figure";
import { sameStyle, type CustomStyle } from "@/utils/figureStyle";

const title = defineModel<string>("title", { required: true });
const subtitle = defineModel<string>("subtitle", { required: true });
const xName = defineModel<string>("xName", { required: true });
const yName = defineModel<string>("yName", { required: true });
const titleSize = defineModel<number>("titleSize", { required: true });
const axisFontSize = defineModel<number>("axisFontSize", { required: true });
const paletteIndex = defineModel<number>("paletteIndex", { required: true });
const legendPos = defineModel<LegendPos>("legendPos", { required: true });
const showLabel = defineModel<boolean>("showLabel", { required: true });
const showGridX = defineModel<boolean>("showGridX", { required: true });
const showGridY = defineModel<boolean>("showGridY", { required: true });
const barWidth = defineModel<number>("barWidth", { required: true });
const lineWidth = defineModel<number>("lineWidth", { required: true });
const smooth = defineModel<boolean>("smooth", { required: true });
const area = defineModel<boolean>("area", { required: true });
const ratio = defineModel<Ratio>("ratio", { required: true });

const props = defineProps<{
  /** 当前图型：柱宽只对 bar 出现、线宽只对 line/radar 出现；也是「图型」下拉的当前值 */
  kind: ChartKind;
  /** 轴名提示（饼图/雷达图说明「用不到坐标轴」） */
  axisHint: string;
  /**
   * 当前样式（B5-13）。由父组件按 12 个 ref 打包传来 ——
   * 面板自己不去读那些 ref，只负责判「哪个预设高亮」。
   */
  currentStyle: FigureStyle;
  /** 用户存下来的自定义样式（D2：从服务端拉） */
  customStyles?: CustomStyle[];
  /** 模板正在拉取 */
  templatesLoading?: boolean;
  /** 模板读失败的原因（非空时显示一行说明，并提醒「本机那份还在」） */
  templatesError?: string;
  /** 正在保存（防连点，同时给按钮 loading） */
  savingTemplate?: boolean;
  /** 正在删除的模板 id（只灰掉那一行） */
  deletingTemplateId?: string;
  /**
   * 最多能存几套。
   *
   * 由父组件传入而不是在这里写死：真实上限在**后端**（`MAX_TEMPLATES`），
   * 前端这个值只用于「存之前先提醒」。真超了后端会返 409，文案覆盖这里。
   */
  templateLimit?: number;
  /** 当前主题的记号色（B5-18），让「数据色 + 记号色」作为一套被看见 */
  themeAnnotation?: { name: string; value: string }[];
}>();

/**
 * 提交一次历史快照（B5-16）。
 *
 * ## 为什么必须由面板 emit，而不是父组件 watch 这些 model
 *
 * watch 分不清「拖滑块的中间态」与「松手后的最终值」—— 拖字号滑块会连发
 * 二十次变更，watch 就记二十条历史，把用户真正想撤的那一步挤出去。
 *
 * 所以：`v-model` 负责实时重绘（拖的时候图就跟着变，这是要的），
 * `@change` 负责在**松手时**记一条历史。两者分工，一次拖动只有一条历史。
 */
const emit = defineEmits<{
  (e: "commit"): void;
  /**
   * 套用/保存/删除样式（B5-13）。
   *
   * 三件事都交给父组件做，面板只发意图：那 12 个样式字段是父组件的 ref，
   * 面板没有写权限（`defineModel` 只覆盖 17 个单值，不含「整体替换」）。
   * 面板保持无状态还有一个好处：它能在单测里直接断言「点了哪个按钮、
   * 收到了哪个 key」，不必搭一套 ref。
   */
  (e: "apply-preset", key: string): void;
  (e: "apply-custom", id: string): void;
  (e: "save-custom", name: string): void;
  (e: "delete-custom", id: string): void;
  /** 在面板里换图型（V4-2「图型」下拉）—— 与左栏 01 的 10 个按钮同一件事，父组件一个 handler */
  (e: "pick-kind", kind: ChartKind): void;
}>();

/* ---------------- 分组折叠 ----------------
 * 默认全展开；折叠状态只活在这个组件里（不落盘 —— 下次打开还是「一眼看全」）。
 */
type ParamSection =
  | "kind"
  | "axis"
  | "font"
  | "color"
  | "legend"
  | "grid"
  | "shape"
  | "preset"
  | "mine";

const closed = ref<Partial<Record<ParamSection, boolean>>>({});

function isOpen(key: ParamSection): boolean {
  return closed.value[key] !== true;
}

function toggleSection(key: ParamSection): void {
  closed.value[key] = isOpen(key);
}

/* ---------------- 图型下拉（V4-2） ---------------- */

/** 10 种图型按 3 组排（与左栏 01 同一个 KINDS，不会两处各写一份） */
const kindGroups = KIND_GROUPS.map((group) => ({
  group,
  items: KINDS.filter((k) => k.group === group),
}));

/** 当前图型的一行说明（「估计值 + 置信区间」）—— 换了图型，这里跟着说明换了什么 */
const kindHint = computed<string>(() => KINDS.find((k) => k.key === props.kind)?.hint ?? "");

function onKindChange(ev: Event): void {
  const next = (ev.target as HTMLSelectElement).value as ChartKind;
  if (next !== props.kind) emit("pick-kind", next);
}

/** 饼图/雷达图用不到坐标轴：X/Y 轴名禁用 */
const axisOff = computed<boolean>(() => props.kind === "pie" || props.kind === "radar");

/** 当前配色名（配色色块下面一句「当前配色：学术蓝」） */
const paletteName = computed<string>(() => PALETTES[paletteIndex.value]?.name ?? "");

/* ---------------- 预设 / 自定义样式 ---------------- */

/** 当前套用的是哪套预设（高亮用）。一套都不匹配时为 `null`。 */
const activePresetKey = computed<string | null>(() => {
  const hit = STYLE_PRESETS.find((item) => sameStyle(item.style, props.currentStyle));
  return hit?.key ?? null;
});

/** 当前预设的说明（「8.9cm · 正文 8pt · 无图例」） */
const activePresetHint = computed<string>(
  () => STYLE_PRESETS.find((item) => item.key === activePresetKey.value)?.hint ?? "",
);

/** 保存自定义样式的名字输入。 */
const customName = ref("");

function submitCustom(): void {
  const name = customName.value.trim();
  if (name === "") return;
  emit("save-custom", name);
  customName.value = "";
}
</script>

<template>
  <aside class="figure__panel figure__panel--style">
    <div class="figure__style">
      <!-- 图型：与左栏 01 同一份状态（都走父组件 pickKind），面板里改完图立刻换 -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('kind') ? 'true' : 'false'"
          @click="toggleSection('kind')"
        >
          <span class="param-sec__title">图型</span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('kind') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('kind')" class="param-sec__body">
          <select
            class="tbl__input param-kind"
            :value="kind"
            aria-label="图表类型"
            @change="onKindChange"
          >
            <optgroup v-for="g in kindGroups" :key="g.group" :label="g.group">
              <option v-for="item in g.items" :key="item.key" :value="item.key">
                {{ item.label }}
              </option>
            </optgroup>
          </select>
          <p class="field__hint">{{ kindHint }}</p>
        </div>
      </section>

      <!-- 标题与坐标轴 -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('axis') ? 'true' : 'false'"
          @click="toggleSection('axis')"
        >
          <span class="param-sec__title">标题与坐标轴</span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('axis') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('axis')" class="param-sec__body">
          <label class="field">
            <span class="field__label">标题</span>
            <input
              v-model="title"
              class="tbl__input"
              type="text"
              maxlength="48"
              aria-label="图表标题"
              @change="emit('commit')"
            />
          </label>
          <label class="field">
            <span class="field__label">副标题</span>
            <input
              v-model="subtitle"
              class="tbl__input"
              type="text"
              maxlength="64"
              aria-label="副标题"
              @change="emit('commit')"
            />
          </label>
          <div class="field-row">
            <label class="field field--half">
              <span class="field__label">X 轴名</span>
              <input
                v-model="xName"
                class="tbl__input"
                type="text"
                maxlength="28"
                aria-label="X 轴名"
                :disabled="axisOff"
                @change="emit('commit')"
              />
            </label>
            <label class="field field--half">
              <span class="field__label">Y 轴名</span>
              <input
                v-model="yName"
                class="tbl__input"
                type="text"
                maxlength="28"
                aria-label="Y 轴名"
                :disabled="axisOff"
                @change="emit('commit')"
              />
            </label>
          </div>
          <p v-if="axisHint" class="field__hint">{{ axisHint }}</p>
        </div>
      </section>

      <!-- 字号：拖的时候图跟着变（v-model），松手才记一条历史（@change → commit） -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('font') ? 'true' : 'false'"
          @click="toggleSection('font')"
        >
          <span class="param-sec__title">字号</span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('font') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('font')" class="param-sec__body">
          <div class="field-row">
            <label class="field field--half">
              <span class="field__label">标题 <b class="field__val">{{ titleSize }}</b></span>
              <el-slider
                v-model="titleSize"
                :min="12"
                :max="28"
                :step="1"
                size="small"
                aria-label="标题字号"
                @change="emit('commit')"
              />
            </label>
            <label class="field field--half">
              <span class="field__label">轴 <b class="field__val">{{ axisFontSize }}</b></span>
              <el-slider
                v-model="axisFontSize"
                :min="9"
                :max="18"
                :step="1"
                size="small"
                aria-label="坐标轴字号"
                @change="emit('commit')"
              />
            </label>
          </div>
        </div>
      </section>

      <!-- 配色：数据色 + 记号色是一套（B5-18），换色块两处一起换 -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('color') ? 'true' : 'false'"
          @click="toggleSection('color')"
        >
          <span class="param-sec__title">配色</span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('color') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('color')" class="param-sec__body">
          <div class="palettes" role="group" aria-label="配色方案">
            <button
              v-for="(item, index) in PALETTES"
              :key="item.name"
              type="button"
              class="palette"
              :class="{ 'palette--active': paletteIndex === index }"
              :title="item.name"
              :aria-label="`配色：${item.name}`"
              :aria-pressed="paletteIndex === index ? 'true' : 'false'"
              @click="paletteIndex = index; emit('commit')"
            >
              <i
                v-for="color in item.colors"
                :key="color"
                class="palette__dot"
                :style="{ background: color }"
              />
            </button>
          </div>
          <p class="field__hint">当前配色：{{ paletteName }}</p>

          <!-- 当前主题的记号色（B5-18）：数据色 + 记号色是**一套**，换配色这组一起换 -->
          <div v-if="themeAnnotation && themeAnnotation.length > 0" class="field">
            <span class="field__label">本套记号色（标注 / 强调）</span>
            <div class="theme-annos">
              <i
                v-for="c in themeAnnotation"
                :key="c.value"
                class="theme-annos__dot"
                :style="{ background: c.value }"
                :title="c.name"
              />
            </div>
            <p class="field__hint">换上面任意一套配色，这组记号色一起换</p>
          </div>
        </div>
      </section>

      <!-- 图例 -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('legend') ? 'true' : 'false'"
          @click="toggleSection('legend')"
        >
          <span class="param-sec__title">图例</span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('legend') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('legend')" class="param-sec__body">
          <div class="field">
            <span class="field__label">位置</span>
            <el-radio-group v-model="legendPos" size="small" aria-label="图例位置" @change="emit('commit')">
              <el-radio-button value="top">上</el-radio-button>
              <el-radio-button value="bottom">下</el-radio-button>
              <el-radio-button value="right">右</el-radio-button>
              <el-radio-button value="none">无</el-radio-button>
            </el-radio-group>
          </div>
        </div>
      </section>

      <!-- 网格与数值标签 -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('grid') ? 'true' : 'false'"
          @click="toggleSection('grid')"
        >
          <span class="param-sec__title">网格与数值标签</span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('grid') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('grid')" class="param-sec__body">
          <label class="field field--inline">
            <el-switch v-model="showLabel" size="small" @change="emit('commit')" />
            <span class="field__label">显示数值标签</span>
          </label>
          <label class="field field--inline">
            <el-switch v-model="showGridY" size="small" @change="emit('commit')" />
            <span class="field__label">横向网格线</span>
          </label>
          <label class="field field--inline">
            <el-switch v-model="showGridX" size="small" @change="emit('commit')" />
            <span class="field__label">纵向网格线</span>
          </label>
        </div>
      </section>

      <!-- 图形与比例：柱宽 / 线宽 / 平滑 / 面积 / 画布比例 -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('shape') ? 'true' : 'false'"
          @click="toggleSection('shape')"
        >
          <span class="param-sec__title">图形与比例</span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('shape') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('shape')" class="param-sec__body">
          <label v-if="kind === 'bar'" class="field">
            <span class="field__label">柱宽 <b class="field__val">{{ barWidth }}</b> px</span>
            <el-slider
              v-model="barWidth"
              :min="6"
              :max="48"
              :step="2"
              size="small"
              aria-label="柱宽"
              @change="emit('commit')"
            />
          </label>
          <template v-if="kind === 'line' || kind === 'radar'">
            <label class="field">
              <span class="field__label">线宽 <b class="field__val">{{ lineWidth }}</b> px</span>
              <el-slider
                v-model="lineWidth"
                :min="1"
                :max="6"
                :step="1"
                size="small"
                aria-label="线宽"
                @change="emit('commit')"
              />
            </label>
          </template>
          <template v-if="kind === 'line'">
            <label class="field field--inline">
              <el-switch v-model="smooth" size="small" @change="emit('commit')" />
              <span class="field__label">平滑曲线</span>
            </label>
            <label class="field field--inline">
              <el-switch v-model="area" size="small" @change="emit('commit')" />
              <span class="field__label">面积填充</span>
            </label>
          </template>
          <div class="field">
            <span class="field__label">画布比例</span>
            <el-radio-group v-model="ratio" size="small" aria-label="画布比例">
              <el-radio-button value="16:9">16:9</el-radio-button>
              <el-radio-button value="4:3">4:3</el-radio-button>
              <el-radio-button value="1:1">1:1</el-radio-button>
              <el-radio-button value="3:4">3:4</el-radio-button>
            </el-radio-group>
          </div>
        </div>
      </section>

      <!-- 期刊预设（B5-13）：一次换全套外观；放在参数后面，因为它是「改完再一键对齐」而不是入口 -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('preset') ? 'true' : 'false'"
          @click="toggleSection('preset')"
        >
          <span class="param-sec__title">期刊预设</span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('preset') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('preset')" class="param-sec__body">
          <div class="presets">
            <button
              v-for="item in STYLE_PRESETS"
              :key="item.key"
              type="button"
              class="preset"
              :class="{ 'preset--active': activePresetKey === item.key }"
              :title="item.hint"
              @click="emit('apply-preset', item.key)"
            >
              {{ item.label }}
            </button>
          </div>
          <p v-if="activePresetKey === null" class="field__hint">
            当前是自定义调法；点上面任意一个可整套切换
          </p>
          <p v-else class="field__hint">{{ activePresetHint }}</p>
        </div>
      </section>

      <!-- 我的样式（D2：服务端存的） -->
      <section class="param-sec">
        <button
          type="button"
          class="param-sec__head"
          :aria-expanded="isOpen('mine') ? 'true' : 'false'"
          @click="toggleSection('mine')"
        >
          <span class="param-sec__title">
            我的样式
            <span v-if="customStyles && customStyles.length > 0" class="field__count">
              {{ customStyles.length }}
            </span>
          </span>
          <span class="param-sec__caret" :class="{ 'is-open': isOpen('mine') }" aria-hidden="true">▾</span>
        </button>
        <div v-show="isOpen('mine')" class="param-sec__body">
          <!-- 读失败：明说「只在你这台机器上」，否则用户会以为样式被弄丢了 -->
          <p v-if="templatesError" class="field__hint field__hint--warn">
            {{ templatesError }}。下面列出的是<b>本机存的那份</b>，
            换设备看不到；网络恢复后重新打开这一页会自动同步。
          </p>

          <p v-if="templatesLoading" class="field__hint">正在读取样式模板…</p>

          <ul v-else-if="customStyles && customStyles.length > 0" class="customs">
            <li v-for="item in customStyles" :key="item.id" class="custom">
              <button type="button" class="custom__apply" @click="emit('apply-custom', item.id)">
                {{ item.name }}
              </button>
              <button
                type="button"
                class="custom__del"
                :disabled="deletingTemplateId === item.id"
                title="删除这套样式"
                @click="emit('delete-custom', item.id)"
              >
                {{ deletingTemplateId === item.id ? "…" : "×" }}
              </button>
            </li>
          </ul>
          <p v-else-if="!templatesLoading" class="field__hint">
            还没有存过样式。调好外观后起个名字点「存下」，换设备登录也在。
          </p>

          <form class="custom-save" @submit.prevent="submitCustom">
            <input
              v-model="customName"
              class="tbl__input"
              type="text"
              maxlength="40"
              placeholder="给当前调法起个名字"
              aria-label="自定义样式名称"
            />
            <button
              type="submit"
              class="custom-save__btn"
              :disabled="customName.trim() === '' || savingTemplate"
            >
              {{ savingTemplate ? "保存中…" : "存下" }}
            </button>
          </form>
          <p class="field__hint">
            存的是「外观」：字号、配色、图例、柱宽、线宽、比例、网格。
            <b>标题与轴名不会被存进去，也不会被预设覆盖。</b>
            同名再存一次＝更新那一套<template v-if="templateLimit">
              ；最多 {{ templateLimit }} 套</template
            >。
          </p>
        </div>
      </section>
    </div>
  </aside>
</template>

<style scoped>
/* 参数面板本体：吃满所在容器（宽屏 = .figure 第三列里的 .figure__param；窄屏 = 浮层） */
.figure__panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
}

.figure__style {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 2px 4px 16px 0;
  display: flex;
  flex-direction: column;
}

/* ---- 分组（Origin 式）----
 * 每组 = 一行可点标题（▾ 折叠）+ 一组控件。相邻两组之间一条细线；
 * 组与组之间靠线分，不靠盒子（不加边框/底色，面板本身就是容器）。 */
.param-sec {
  flex: 0 0 auto;
  padding: 6px 0 9px;
}

.param-sec + .param-sec {
  border-top: 1px solid var(--ux-line);
}

.param-sec__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 2px 0;
  border: 0;
  background: transparent;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.param-sec__title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ux-text-1);
  letter-spacing: 0.02em;
}

.param-sec__head:hover .param-sec__title {
  color: var(--ux-accent);
}

.param-sec__caret {
  flex: 0 0 auto;
  font-size: 11px;
  line-height: 1;
  color: var(--ux-text-3);
  transition: transform 0.15s ease;
}

.param-sec__caret:not(.is-open) {
  transform: rotate(-90deg);
}

.param-sec__body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 6px;
}

/* ---- 字段 ---- */
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.field--inline {
  flex-direction: row;
  align-items: center;
  gap: 8px;
}

.field-row {
  display: flex;
  gap: 10px;
}

.field--half {
  flex: 1;
  min-width: 0;
}

.field__label {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* 滑块旁边的当前值（「标题 16」）：等宽数字，拖的时候只变数字不跳字宽 */
.field__val {
  margin-left: 2px;
  font-family: var(--ff-num, inherit);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--ux-text-1);
}

.field__hint {
  margin: -2px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

/* 读失败说明。用「警示」而不是「错误」的力度 ——
   功能本身还能用（本机那份仍在），只是「换设备看不到」。
   颜色取 token，不写 hex（`verify:color` 阈值 0）。 */
.field__hint--warn {
  color: var(--scia-warning-text, var(--scia-text-body));
}

/* ---- 图型下拉（原生 select，跟 .tbl__input 同一套外观）---- */
.param-kind {
  width: 100%;
  height: 26px;
  padding: 0 4px;
  cursor: pointer;
}

/* 原生 select 默认没有 hover 反馈。
   为什么用边框而不是底色（实测两次）：它平时是半透明的 --scia-hover-fill（alpha 0.075），
   verify:interact 算「背景对比」时会把自身半透明底再叠一次（合成两级），
   任何浅色 hover 底算出来都只有 1.02～1.08（< 1.15 → 判 WEAK）；
   而 .tbl__input 本来就有 1px transparent 边框，悬停把它点亮成 line-strong：
   变化可见、克制，审计也认（只改边框 → 不进入 WEAK 分支）。 */
.param-kind:hover {
  border-color: var(--ux-line-strong);
}

/* ---- 配色 ---- */
.palettes {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.palette {
  display: flex;
  gap: 2px;
  border: 1px solid var(--ux-line);
  background: var(--ux-bg-2);
  border-radius: 4px;
  padding: 4px 5px;
  cursor: pointer;
}

.palette:hover {
  border-color: var(--ux-text-2);
  /* 原来用 --ux-bg-1：与白底对比只有 1.10，肉眼几乎分不出（verify:interact 判 WEAK） */
  background: var(--ux-accent-soft-hover);
}

.palette--active {
  border-color: var(--ux-accent);
  background: var(--ux-accent-soft);
}

/* 选中态 hover：内侧加 1px 线（视觉上边框变粗，不改盒模型尺寸） */
.palette--active:hover {
  border-color: var(--ux-accent);
  background: var(--ux-accent-soft-strong);
  box-shadow: inset 0 0 0 1px var(--ux-accent);
}

.palette__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  display: inline-block;
}

/* 记号色小圆点：只读（当前主题的说明），不是选择器 */
.theme-annos {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
}

.theme-annos__dot {
  width: 12px;
  height: 12px;
  border: 1px solid var(--rule);
  border-radius: 50%;
}

/* ---- 期刊预设（B5-13）：选择器不是动作，不用 el-button ---- */
.presets {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.preset {
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--ux-line);
  border-radius: 4px;
  background: var(--ux-bg-2);
  color: var(--ux-text-2);
  font-family: var(--ff-sans);
  font-size: 11.5px;
  cursor: pointer;
}

.preset:hover {
  border-color: var(--ux-text-2);
  color: var(--ux-text-1);
  background: var(--ux-bg-1);
}

.preset--active {
  border-color: var(--ux-accent);
  background: var(--ux-accent-soft);
  color: var(--ux-accent);
  font-weight: 600;
}

/* ---- 我的样式列表 ---- */
.field__count {
  margin-left: var(--sp-1);
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-weight: 400;
}

.customs {
  margin: 0 0 var(--sp-1);
  padding: 0;
  list-style: none;
}

.custom {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
}

.custom__apply {
  flex: 1;
  min-width: 0;
  padding: 2px var(--sp-1);
  border: 0;
  background: transparent;
  color: var(--ink-600);
  font-family: var(--ff-sans);
  font-size: 11.5px;
  text-align: left;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.custom__apply:hover {
  background: var(--hover-wash);
  color: var(--ink-900);
}

.custom__del {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ink-400);
  font-size: 11.5px;
  line-height: 1;
  cursor: pointer;
}

.custom__del:hover {
  color: var(--seal);
}

.custom-save {
  display: flex;
  gap: var(--sp-1);
}

.custom-save__btn {
  flex: 0 0 auto;
  height: 26px;
  padding: 0 var(--sp-2);
  border: 1px solid var(--ux-line);
  border-radius: 4px;
  background: var(--ux-bg-2);
  color: var(--ux-text-2);
  font-family: var(--ff-sans);
  font-size: 11.5px;
  cursor: pointer;
}

.custom-save__btn:hover:not(:disabled) {
  border-color: var(--ux-accent);
  color: var(--ux-accent);
}

.custom-save__btn:disabled {
  color: var(--ux-text-3);
  cursor: default;
}

/* 输入框：与左栏数据表共用同一套外观（.tbl__input 定义在左栏组件里，
   scoped 下子组件取不到父的 data-v，所以这里保留这一份） */
.tbl__input {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid transparent;
  border-radius: 4px;
  padding: 4px 6px;
  font-size: 11.5px;
  color: var(--scia-text-title);
  background: var(--scia-hover-fill);
  font-family: inherit;
  outline: none;
}

.tbl__input:focus {
  border-color: var(--scia-primary);
  background: var(--scia-surface);
}

.tbl__input:disabled {
  background: transparent;
  color: var(--scia-text-disabled);
  cursor: not-allowed;
}

/* Element Plus 内部元素在 scoped 下必须 :deep 才够得着 */
.figure__panel--style :deep(.el-slider) {
  padding: 0 4px;
}

.figure__panel--style :deep(.el-radio-group) {
  flex-wrap: wrap;
}
</style>
