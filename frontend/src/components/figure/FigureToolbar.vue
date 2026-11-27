<script setup lang="ts">
/**
 * 科研绘图的三条工具条（2026-11-22 从 `FigureView.vue` 拆出）：
 * 导出/存取、标注工具、元素级编辑（改单柱色 / 摆图例 / 撤销重做）。
 *
 * **画布不在这里**：`stageRef` / `canvasRef` / `annCanvasRef` 必须留在父组件，
 * 因为 `useECharts` 和标注层都要直接操作 DOM 元素 —— 隔一层组件去拿 ref，
 * 时序（子组件挂载晚于 setup）会变成新的坑。
 *
 * 状态全在父组件，这里只做「显示当前值 + 广播操作」。
 */
import { ANNOTATION_COLORS, type AnnotationKind } from "@/utils/annotation";
import { LEGEND_SNAP, type LegendPos as LegendFreePos } from "@/utils/figureEdit";

defineProps<{
  /** 从实验页跳过来时带的记录标题，只在工具条提示一句 */
  fromTitle: string;
  /** 导出尺寸（px），让「画布比例」有可见反馈 */
  exportHint: string;
  annTool: AnnotationKind | "pointer";
  annColor: string;
  /** 已有标注数，>0 时才显示「清空标注」 */
  annotationsCount: number;
  /** 是否正在输入标注文字（提示语换成「回车确认」） */
  hasTextInput: boolean;
  pickedBar: { series: number; data: number } | null;
  legendFree: LegendFreePos | null;
  draggingLegend: boolean;
  legendHover: { left: number; top: number } | null;
  canUndo: boolean;
  canRedo: boolean;
  /** 被单独改过色的柱子数 */
  overrideCount: number;
}>();

const emit = defineEmits<{
  (e: "export"): void;
  (e: "open-upload"): void;
  (e: "save-draft"): void;
  (e: "load-draft"): void;
  (e: "reset"): void;
  (e: "set-ann-tool", tool: AnnotationKind | "pointer"): void;
  (e: "set-ann-color", color: string): void;
  (e: "clear-annotations"): void;
  /** Delete 键删选中标注（工具条有 tabindex，能收到键盘事件） */
  (e: "ann-keydown", ev: KeyboardEvent): void;
  (e: "paint-bar", color: string | null): void;
  (e: "place-legend", left: number, top: number): void;
  (e: "legend-drag-start", left: number, top: number, ev: PointerEvent): void;
  (e: "legend-drag-enter", left: number, top: number): void;
  (e: "legend-drag-end"): void;
  (e: "reset-legend"): void;
  (e: "undo"): void;
  (e: "redo"): void;
  (e: "clear-overrides"): void;
}>();
</script>

<template>
      <div class="figure__toolbar">
        <div class="figure__toolbar-group">
          <button type="button" class="btn btn--primary" @click="emit('export')">导出 PNG</button>
          <button type="button" class="btn" @click="emit('open-upload')">回传实验记录</button>
        </div>
        <span class="figure__toolbar-hint">
          <template v-if="fromTitle">来自实验「{{ fromTitle }}」 · </template>导出尺寸
          {{ exportHint }} px
        </span>
        <div class="figure__toolbar-group">
          <button type="button" class="btn" @click="emit('save-draft')">存草稿</button>
          <button type="button" class="btn" @click="emit('load-draft')">读草稿</button>
          <button type="button" class="btn" @click="emit('reset')">重置</button>
        </div>
      </div>

      <!-- 标注工具条。单独一行而不是塞进上面：上面那行是「导出/存取」，
           这一行是「在图上画」—— 两类动作混一起容易点错。
           学长说的「手搓」就落在这里。 -->
      <div class="figure__anntool" @keydown="emit('ann-keydown', $event)" tabindex="0">
        <span class="figure__anntool-label">标注</span>
        <div class="figure__anntool-group">
          <button
            type="button"
            class="annbtn"
            :class="{ 'annbtn--on': annTool === 'pointer' }"
            title="点选已有标注，选中后按 Delete 删除"
            @click="emit('set-ann-tool', 'pointer')"
          >
            选择
          </button>
          <button
            type="button"
            class="annbtn"
            :class="{ 'annbtn--on': annTool === 'text' }"
            title="在图上点一下写字"
            @click="emit('set-ann-tool', 'text')"
          >
            文字
          </button>
          <button
            type="button"
            class="annbtn"
            :class="{ 'annbtn--on': annTool === 'arrow' }"
            title="按住拖一条箭头"
            @click="emit('set-ann-tool', 'arrow')"
          >
            箭头
          </button>
          <button
            type="button"
            class="annbtn"
            :class="{ 'annbtn--on': annTool === 'rect' }"
            title="按住拖一个方框，圈出重点区域"
            @click="emit('set-ann-tool', 'rect')"
          >
            方框
          </button>
        </div>

        <div class="figure__anntool-colors">
          <button
            v-for="c in ANNOTATION_COLORS"
            :key="c.value"
            type="button"
            class="anncolor"
            :class="{ 'anncolor--on': annColor === c.value }"
            :style="{ background: c.value }"
            :title="c.name"
            @click="emit('set-ann-color', c.value)"
          />
        </div>

        <span class="figure__anntool-hint">
          <template v-if="hasTextInput">输入后回车确认，Esc 取消</template>
          <template v-else-if="annotationsCount > 0">
            已有 {{ annotationsCount }} 条，导出时会合并进 PNG
          </template>
          <template v-else>选个工具在图上画，导出的 PNG 会带上</template>
        </span>

        <button
          v-if="annotationsCount > 0"
          type="button"
          class="btn btn--tiny"
          @click="emit('clear-annotations')"
        >
          清空标注
        </button>
      </div>

      <!-- 元素级编辑条：改单柱色 / 摆图例 / 撤销重做。
           和标注条分开：标注是「叠一层」，这条改的是「图本身」——
           两类操作混在一行容易点错，也说不清「撤销」撤的是哪个。 -->
      <div class="figure__edittool">
        <span class="figure__edittool-label">改图</span>

        <!-- 单柱改色：点柱子选中，再点色块 -->
        <div class="figure__edittool-group">
          <span class="edittip">
            <template v-if="pickedBar">
              已选中 系列 {{ pickedBar.series + 1 }} 第 {{ pickedBar.data + 1 }} 根
            </template>
            <template v-else>点图上的柱子即可选中</template>
          </span>
          <div class="figure__edittool-colors" :class="{ 'is-off': !pickedBar }">
            <button
              v-for="c in ANNOTATION_COLORS"
              :key="`bar-${c.value}`"
              type="button"
              class="anncolor"
              :title="`把选中的柱子改成${c.name}色`"
              :style="{ background: c.value }"
              :disabled="!pickedBar"
              @click="emit('paint-bar', c.value)"
            />
            <button
              type="button"
              class="edittip edittip--btn"
              :disabled="!pickedBar"
              title="把这根柱子恢复成系列默认色"
              @click="emit('paint-bar', null)"
            >
              还原
            </button>
          </div>
        </div>

        <span class="figure__edittool-sep" />

        <!-- 图例位置：九宫格吸附 -->
        <div class="figure__edittool-group">
          <span class="edittip">图例</span>
          <div class="legendgrid">
            <button
              v-for="slot in LEGEND_SNAP"
              :key="slot.key"
              type="button"
              class="legendgrid__cell"
              :class="{
                'legendgrid__cell--on':
                  legendFree && legendFree.left === slot.left && legendFree.top === slot.top,
                'legendgrid__cell--hover':
                  draggingLegend &&
                  legendHover &&
                  legendHover.left === slot.left &&
                  legendHover.top === slot.top,
              }"
              :title="`图例放到${slot.label}（也可以按住拖过几个格子再松手）`"
              @click="emit('place-legend', slot.left, slot.top)"
              @pointerdown="emit('legend-drag-start', slot.left, slot.top, $event)"
              @pointerenter="emit('legend-drag-enter', slot.left, slot.top)"
              @pointerup="emit('legend-drag-end')"
            />
          </div>
          <button
            v-if="legendFree"
            type="button"
            class="edittip edittip--btn"
            @click="emit('reset-legend')"
          >
            复位
          </button>
        </div>

        <span class="figure__edittool-sep" />

        <!-- 撤销重做 + 清理 -->
        <div class="figure__edittool-group">
          <button
            type="button"
            class="btn btn--tiny"
            :disabled="!canUndo"
            title="撤销上一步改动（Ctrl+Z）"
            @click="emit('undo')"
          >
            撤销
          </button>
          <button
            type="button"
            class="btn btn--tiny"
            :disabled="!canRedo"
            title="重做（Ctrl+Shift+Z）"
            @click="emit('redo')"
          >
            重做
          </button>
          <button
            v-if="overrideCount > 0"
            type="button"
            class="btn btn--tiny"
            @click="emit('clear-overrides')"
          >
            恢复配色
          </button>
        </div>

        <span class="figure__edittool-hint">
          <template v-if="overrideCount > 0">
            已改 {{ overrideCount }} 根柱子
          </template>
          <template v-else>选中的柱子可单独改色，改错按撤销</template>
        </span>
      </div>
</template>

<style scoped>
.figure__toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}


.figure__toolbar-group {
  display: flex;
  gap: 6px;
}


.figure__toolbar-hint {
  font-size: 12px;
  color: var(--scia-text-muted);
  margin-left: 2px;
}


.figure__toolbar-group:last-child {
  margin-left: auto;
}


.btn {
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: 8px;
  padding: 5px 12px;
  font-size: 12px;
  color: var(--scia-text-body);
  cursor: pointer;
  transition: all 0.16s var(--scia-ease);
}


.btn:hover {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}


.btn--primary {
  background: var(--scia-primary);
  border-color: var(--scia-primary);
  color: #fff;
}


.btn--primary:hover {
  background: var(--scia-primary-dark);
  border-color: var(--scia-primary-dark);
  color: #fff;
}


.figure__anntool {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  margin-bottom: 8px;
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: 8px;
  outline: none;
}


.figure__anntool-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-weak);
  flex: 0 0 auto;
}


.figure__anntool-group {
  display: flex;
  gap: 2px;
  padding: 2px;
  background: var(--scia-sidebar);
  /* 6px，不是 8px —— 外层容器 .figure__anntool 是 8px，内层凹槽必须**比外层小一档**
     才显得"陷进去"。内外同为 8 会让这块灰底在体系上"消失"（四角与白条同弧度），
     分段容器就只剩颜色差异、没有形态差异。
     内层按钮 .annbtn 也是 6px：两者同值是对的，靠 2px 灰边托出分组。 */
  border-radius: 6px;
}


.annbtn {
  /* 定高 24px：与 EP 的 `el-button size="small"` 同档，同时满足 WCAG 2.2 AA 2.5.8
     （目标尺寸 ≥24×24）。原来靠 `padding: 3px 10px` 撑出 23.5px —— 差 0.5px 既不够
     无障碍下限，也和同屏其它小按钮差那么一点点，看起来"没对齐又说不清哪不对"（P2-⑮）。
     改用定高 + flex 居中，不再随字号/行高漂移。

     `line-height: 1` 是必须的：`normal` 会让行盒比字号高，中文字形墨迹盒在行盒里
     偏下 —— 实测上下留白 6.5 : 3.5，肉眼能看出文字略低。设成 1 后与 `.meta-badge`
     同款（那边实测 2 : 2 完全居中）。 */
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 10px;
  font-size: 12px;
  line-height: 1;
  color: var(--scia-text);
  background: transparent;
  border: none;
  border-radius: 6px;
  cursor: pointer;
}


.annbtn:hover {
  background: var(--scia-primary-a08);
}


.annbtn--on {
  color: #fff;
  background: var(--scia-primary, #2563eb);
}


.figure__anntool-colors {
  display: flex;
  gap: 5px;
  flex: 0 0 auto;
}


.anncolor {
  width: 16px;
  height: 16px;
  padding: 0;
  border: 2px solid transparent;
  border-radius: 50%;
  cursor: pointer;
  box-shadow: 0 0 0 1px rgba(29, 33, 41, 0.14);
}


.anncolor--on {
  border-color: #fff;
  box-shadow: 0 0 0 2px currentColor, 0 0 0 1px rgba(29, 33, 41, 0.2);
}


.figure__anntool-hint {
  font-size: 12px;
  color: var(--scia-text-weak);
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}


/* 元素级编辑条：改单柱色 / 摆图例 / 撤销重做 */
.figure__edittool {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  margin-bottom: 8px;
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: 8px;
}


.figure__edittool-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-weak);
  flex: 0 0 auto;
}


.figure__edittool-group {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}


.figure__edittool-colors {
  display: flex;
  align-items: center;
  gap: 4px;
}

/* 没选中柱子时整组色块变淡 —— 表示「点了也没用」。
   注意这是**复合选择器**：按「最后一段选择器名」归类时会判成 `is-off`，
   容易漏在父组件的 CSS 里（漏了的表现是色块保持饱和色，
   缩略图看不出来，逐像素比对才现形：差 1647 像素）。 */
.figure__edittool-colors.is-off {
  opacity: 0.4;
}


.figure__edittool-sep {
  width: 1px;
  height: 18px;
  background: var(--scia-border);
  flex: 0 0 auto;
}


.figure__edittool-hint {
  font-size: 12px;
  color: var(--scia-text-weak);
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}


.edittip {
  font-size: 12px;
  color: var(--scia-text-weak);
  white-space: nowrap;
}


.edittip--btn {
  padding: 2px 7px;
  font-size: 12px;
  border: 1px solid var(--scia-border);
  border-radius: 6px;
  background: var(--scia-surface);
  color: var(--scia-text);
  cursor: pointer;
}


.edittip--btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}


/* 图例九宫格：点一下定位，也可以按住划过几个格子再松手（拖） */
.legendgrid {
  display: grid;
  grid-template-columns: repeat(3, 11px);
  grid-template-rows: repeat(3, 11px);
  gap: 2px;
  touch-action: none;
}


.legendgrid__cell {
  padding: 0;
  border: 1px solid var(--scia-border);
  border-radius: 0;
  background: var(--scia-surface-sunken);
  cursor: pointer;
}


.legendgrid__cell:hover {
  background: var(--scia-primary-halo);
}


.legendgrid__cell--hover {
  background: var(--scia-primary-a35);
}


.legendgrid__cell--on {
  background: var(--scia-primary, #2563eb);
  border-color: var(--scia-primary, #2563eb);
}


.btn--tiny {
  padding: 3px 10px;
  font-size: 12px;
}
</style>
