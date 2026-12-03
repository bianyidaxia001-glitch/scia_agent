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
import { PALETTES } from "@/constants/figure";
import type { ChartKind, LegendPos, Ratio } from "@/types/figure";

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

defineProps<{
  /** 当前图型：柱宽只对 bar 出现、线宽只对 line/radar 出现 */
  kind: ChartKind;
  /** 轴名提示（饼图/雷达图说明「用不到坐标轴」） */
  axisHint: string;
}>();
</script>

<template>
    <aside class="figure__panel figure__panel--style">
      <div class="figure__panel-head">
        <span class="figure__panel-title">样式</span>
      </div>
      <div class="figure__style">
        <label class="field">
          <span class="field__label">标题</span>
          <input v-model="title" class="tbl__input" type="text" maxlength="48" />
        </label>
        <label class="field">
          <span class="field__label">副标题</span>
          <input v-model="subtitle" class="tbl__input" type="text" maxlength="64" />
        </label>
        <label class="field">
          <span class="field__label">X 轴名</span>
          <input v-model="xName" class="tbl__input" type="text" maxlength="28" :disabled="kind === 'pie' || kind === 'radar'" />
        </label>
        <label class="field">
          <span class="field__label">Y 轴名</span>
          <input v-model="yName" class="tbl__input" type="text" maxlength="28" :disabled="kind === 'pie' || kind === 'radar'" />
        </label>
        <p class="field__hint">{{ axisHint }}</p>

        <div class="field-row">
          <label class="field field--half">
            <span class="field__label">标题字号 {{ titleSize }}</span>
            <el-slider v-model="titleSize" :min="12" :max="28" :step="1" size="small" />
          </label>
          <label class="field field--half">
            <span class="field__label">轴字号 {{ axisFontSize }}</span>
            <el-slider v-model="axisFontSize" :min="9" :max="18" :step="1" size="small" />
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
              @click="paletteIndex = index"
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

        <label class="field">
          <span class="field__label">图例位置</span>
          <el-radio-group v-model="legendPos" size="small">
            <el-radio-button value="top">上</el-radio-button>
            <el-radio-button value="bottom">下</el-radio-button>
            <el-radio-button value="right">右</el-radio-button>
            <el-radio-button value="none">无</el-radio-button>
          </el-radio-group>
        </label>

        <label class="field field--inline">
          <el-switch v-model="showLabel" size="small" />
          <span class="field__label">显示数值标签</span>
        </label>
        <label class="field field--inline">
          <el-switch v-model="showGridY" size="small" />
          <span class="field__label">横向网格线</span>
        </label>
        <label class="field field--inline">
          <el-switch v-model="showGridX" size="small" />
          <span class="field__label">纵向网格线</span>
        </label>

        <label v-if="kind === 'bar'" class="field">
          <span class="field__label">柱宽 {{ barWidth }} px</span>
          <el-slider v-model="barWidth" :min="6" :max="48" :step="2" size="small" />
        </label>
        <template v-if="kind === 'line' || kind === 'radar'">
          <label class="field">
            <span class="field__label">线宽 {{ lineWidth }} px</span>
            <el-slider v-model="lineWidth" :min="1" :max="6" :step="1" size="small" />
          </label>
        </template>
        <template v-if="kind === 'line'">
          <label class="field field--inline">
            <el-switch v-model="smooth" size="small" />
            <span class="field__label">平滑曲线</span>
          </label>
          <label class="field field--inline">
            <el-switch v-model="area" size="small" />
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
.figure__panel {
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.figure__panel-head {
  padding: 8px 12px 6px;
  border-bottom: 1px solid var(--scia-border);
  display: flex;
  align-items: center;
}

.figure__panel-title {
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  color: var(--scia-text-title);
}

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
