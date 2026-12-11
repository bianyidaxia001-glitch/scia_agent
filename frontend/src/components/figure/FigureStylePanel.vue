<script setup lang="ts">
/**
 * 科研绘图的右侧样式面板（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * 全部是「改一个值 → 图重画」的开关，没有业务逻辑，所以用 `defineModel` 直连：
 * 父组件写 `v-model:title="title"`，这里拿到的就是那个 ref 本身，双向同步由框架负责。
 *
 * 为什么不用「一个大 props 对象 + emit」：17 个字段逐个 emit 要写 17 段
 * `emit("update:xxx", v)`，比 17 个 defineModel 啰嗦一倍，而且漏一个就静默不同步。
 *
 * 只读的两个：`kind`（决定哪些控件出现）与 `axisHint`（饼图/雷达图用不到坐标轴的提示）。
 */
import { computed, ref } from "vue";

import { PALETTES, STYLE_PRESETS } from "@/constants/figure";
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
  /** 当前图型：柱宽只对 bar 出现、线宽只对 line/radar 出现 */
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
}>();

/** 当前套用的是哪套预设（高亮用）。一套都不匹配时为 `null`。 */
const activePresetKey = computed<string | null>(() => {
  const hit = STYLE_PRESETS.find((item) => sameStyle(item.style, props.currentStyle));
  return hit?.key ?? null;
});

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
      <!-- 面板自己不画标题（B5-17）。它现在住在 el-drawer 里，抽屉头已经写了
           「样式」—— 两层标题连着出现，看着像重复渲染。
           组件仍保留 .figure__panel 这个类：抽屉里的 flex/滚动规则挂在它上面。 -->
      <div class="figure__style">
        <!-- 样式预设（B5-13）：导师要的是「按 XX 期刊格式重画」，
             不是「把字号调到 10」。放在最顶部，因为它是「一次换全套」的入口，
             散落在各项之间会让人以为它只管某一项。 -->
        <div class="field">
          <span class="field__label">期刊预设</span>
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
        </div>

        <div class="field">
          <span class="field__label">
            我的样式
            <span v-if="customStyles && customStyles.length > 0" class="field__count">
              {{ customStyles.length }}
            </span>
          </span>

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
            **标题与轴名不会被存进去，也不会被预设覆盖。**
            同名再存一次＝更新那一套<template v-if="templateLimit">
              ；最多 {{ templateLimit }} 套</template
            >。
          </p>
        </div>

        <label class="field">
          <span class="field__label">标题</span>
          <input v-model="title" class="tbl__input" type="text" maxlength="48" @change="emit('commit')" />
        </label>
        <label class="field">
          <span class="field__label">副标题</span>
          <input v-model="subtitle" class="tbl__input" type="text" maxlength="64" @change="emit('commit')" />
        </label>
        <label class="field">
          <span class="field__label">X 轴名</span>
          <input v-model="xName" class="tbl__input" type="text" maxlength="28" :disabled="kind === 'pie' || kind === 'radar'" @change="emit('commit')" />
        </label>
        <label class="field">
          <span class="field__label">Y 轴名</span>
          <input v-model="yName" class="tbl__input" type="text" maxlength="28" :disabled="kind === 'pie' || kind === 'radar'" @change="emit('commit')" />
        </label>
        <p class="field__hint">{{ axisHint }}</p>

        <div class="field-row">
          <label class="field field--half">
            <span class="field__label">标题字号 {{ titleSize }}</span>
            <el-slider v-model="titleSize" :min="12" :max="28" :step="1" size="small" @change="emit('commit')" />
          </label>
          <label class="field field--half">
            <span class="field__label">轴字号 {{ axisFontSize }}</span>
            <el-slider v-model="axisFontSize" :min="9" :max="18" :step="1" size="small" @change="emit('commit')" />
          </label>
        </div>

        <label class="field">
          <span class="field__label">配色</span>
          <div class="palettes">
            <button
              v-for="(item, index) in PALETTES"
              :key="item.name"
              type="button"
              class="palette"
              :class="{ 'palette--active': paletteIndex === index }"
              :title="item.name"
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
        </label>

        <!-- 当前主题的记号色（B5-18）：把它显示在这里，是为了让用户看见
             「数据色 + 记号色」是**一套**。之前记号色只在工具条里，用户不会
             把它与配色联系起来，于是「换配色」和「换标注色」看起来是两件事。 -->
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

        <label class="field">
          <span class="field__label">图例位置</span>
          <el-radio-group v-model="legendPos" size="small" @change="emit('commit')">
            <el-radio-button value="top">上</el-radio-button>
            <el-radio-button value="bottom">下</el-radio-button>
            <el-radio-button value="right">右</el-radio-button>
            <el-radio-button value="none">无</el-radio-button>
          </el-radio-group>
        </label>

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

        <label v-if="kind === 'bar'" class="field">
          <span class="field__label">柱宽 {{ barWidth }} px</span>
          <el-slider v-model="barWidth" :min="6" :max="48" :step="2" size="small" @change="emit('commit')" />
        </label>
        <template v-if="kind === 'line' || kind === 'radar'">
          <label class="field">
            <span class="field__label">线宽 {{ lineWidth }} px</span>
            <el-slider v-model="lineWidth" :min="1" :max="6" :step="1" size="small" @change="emit('commit')" />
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

        <label class="field">
          <span class="field__label">画布比例</span>
          <el-radio-group v-model="ratio" size="small">
            <el-radio-button value="16:9">16:9</el-radio-button>
            <el-radio-button value="4:3">4:3</el-radio-button>
            <el-radio-button value="1:1">1:1</el-radio-button>
            <el-radio-button value="3:4">3:4</el-radio-button>
          </el-radio-group>
        </label>
      </div>
    </aside>
</template>

<style scoped>
/* 与左栏共用的一小段（`.figure__panel` / 标题行）。
   scoped 下父组件的样式不会作用于子组件元素（子组件没有父的 data-v），
   所以这里必须复制一份。重复约 30 行，换来的是样式隔离不被破坏。 */
/* ---- 样式预设（B5-13）----
   按钮不用 .el-button：这一组是「选择器」不是「动作」，一排描边按钮
   在视觉上更像主操作，会把人从下面的字段上带开 */
.presets {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
}

.preset {
  height: 24px;
  padding: 0 var(--sp-2);
  border: 1px solid var(--scia-border);
  border-radius: 0;
  background: transparent;
  color: var(--scia-text-body, var(--ink-600));
  font-family: var(--ff-sans);
  font-size: var(--fs-micro);
  cursor: pointer;
}

.preset:hover {
  background: var(--hover-wash);
  color: var(--ink-900);
}

.preset--active {
  border-color: var(--ink-900);
  background: var(--paper-2);
  color: var(--ink-900);
  font-weight: var(--fw-bold);
}

/* 记号色小圆点：与配色那排 `.palette__dot` 视觉上分开 ——
   配色是可点的（选择器），这排只读（当前主题的说明） */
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
  font-size: var(--fs-micro);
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
  font-size: var(--fs-label);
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
  border: 1px solid var(--scia-border);
  border-radius: 0;
  background: transparent;
  color: var(--ink-600);
  font-family: var(--ff-sans);
  font-size: var(--fs-micro);
  cursor: pointer;
}

.custom-save__btn:hover:not(:disabled) {
  border-color: var(--ink-900);
  color: var(--ink-900);
}

.custom-save__btn:disabled {
  color: var(--ink-400);
  cursor: default;
}

.field__count {
  margin-left: var(--sp-1);
  color: var(--ink-400);
  font-family: var(--ff-num);
}

.figure__panel {
  /* 抽屉里要「吃满高度」才让下面的 .figure__style 有可滚区域（B5-17）。
     不再写 background/border —— 那属于「三栏时代」的卡片外观，
     现在它是浮层内容，边框由抽屉自己给。 */
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

/* `.figure__panel-head` / `.figure__panel-title` 已随面板标题一起删除（B5-17）。 */

/* 以下为右栏专属，从 figure-view.css 逐行搬来 */
.figure__style {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 10px 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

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

.palettes {
  display: flex;
  gap: 6px;
}

.palette {
  display: flex;
  gap: 2px;
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: var(--r-0, 0);
  padding: 4px 5px;
  cursor: pointer;
}

/* 2026-12-03：原来没有 hover —— 4 个配色方案是这一栏唯一的可点元素，
   鼠标扫过去毫无反馈，用户不知道能点。 */
.palette:hover {
  border-color: var(--ink-600);
  background: var(--hover-wash);
}

.palette--active {
  border-color: var(--scia-primary);
  background: var(--active-wash);
}

/* 选中态 hover（2026-12-03）
 *
 * 第一版只写「边框压深 + 同底色」—— 但基础态的边框已经是 ink-900，
 * 于是完全没有变化，实测仍是 HOVER-NONE。
 * 改用内侧加 1px 线（视觉上边框变粗），不改盒模型尺寸。
 */
.palette--active:hover {
  border-color: var(--ink-900);
  background: var(--active-wash);
  box-shadow: inset 0 0 0 1px var(--ink-900);
}

.palette__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  display: inline-block;
}

/* 输入框样式与左栏表格共用（`.tbl__input` 定义在父组件的 figure-view.css 里）。
   scoped 下子组件取不到父的 data-v，所以复制一份 —— 首次拆分漏了这三条，
   表现是「右栏输入框变成浏览器默认样式」（白底方框、字号偏大），
   逐像素比对才发现（差 44185 像素，全在这一栏）。 */
.tbl__input {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid transparent;
  border-radius: var(--r-0, 0);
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
}

/* Element Plus 内部元素在 scoped 下必须 :deep 才够得着 */
.figure__panel--style :deep(.el-slider) {
  padding: 0 4px;
}

.figure__panel--style :deep(.el-radio-group) {
  flex-wrap: wrap;
}

@media (max-width: 900px) {
  .figure__panel {
    max-height: 320px;
  }
}
</style>
