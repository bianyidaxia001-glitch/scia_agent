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
import type { AnnotationKind } from "@/utils/annotation";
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
  /**
   * 当前主题的记号色（B5-18）。
   *
   * ## 为什么是 prop 而不是在这里 import 色板
   *
   * 这里的两个色块组（标注色、改单柱）原本都 import `utils/annotation.ts` 的
   * `ANNOTATION_COLORS` —— 那是一份**写死的 5 色**（红/橙/蓝/绿/黑），
   * 与「配色方案」毫无关系。于是选「森绿蓝」之后改一根柱子，能选的颜色里
   * 只有蓝绿勉强协调，红橙是另一套语言。两处颜色互不相干正是 B5-18 要修的。
   *
   * 改成 prop 后，色板由父组件从 `THEMES` 取，换主题时这里自动跟着变。
   */
  themeAnnotation: { name: string; value: string }[];
  /** 当前主题名（提示条里显示「配色：学术蓝」这类） */
  themeLabel: string;
  /** 标注模式是否已打开（B5-17）：关着时左缘竖轨整块不渲染 */
  annOpen: boolean;
  /** 参数面板是否展开（V4-2）：只影响按钮的按下态（宽屏 = 第三列在不在；窄屏 = 浮层开没开） */
  paramOpen: boolean;
}>();

const emit = defineEmits<{
  (e: "export"): void;
  (e: "open-upload"): void;
  (e: "save-draft"): void;
  (e: "load-draft"): void;
  /** 把当前这张图加入拼图（B5-14）。父组件负责导出 dataURL 并写 store。 */
  (e: "add-to-composite"): void;
  /** 把当前这张图存进图库（B5-30）。父组件负责导出 dataURL 并 POST。 */
  (e: "save-to-library"): void;
  (e: "reset"): void;
  /** 进出标注模式（B5-17）：进去才渲染左缘竖轨 */
  (e: "toggle-ann"): void;
  /** 开关右侧参数面板（V4-2） */
  (e: "toggle-param"): void;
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

/** 「更多」下拉的命令分发：六个动作由父组件处理，
 *  这里只把 command 翻成事件，避免模板里写六个 v-on。 */
function onMoreCommand(cmd: string): void {
  if (cmd === "composite") {
    emit("add-to-composite");
    return;
  }
  if (cmd === "library") {
    emit("save-to-library");
    return;
  }
  if (cmd === "upload") {
    emit("open-upload");
    return;
  }
  if (cmd === "save-draft") {
    emit("save-draft");
    return;
  }
  if (cmd === "load-draft") {
    emit("load-draft");
    return;
  }
  emit("reset");
}
</script>

<template>
      <!-- 首屏工具条（B5-17 重排）：只留 6 个入口。
           原来的 5 个按钮 + 标注轨 9 个 + 改图条 17 个同时可见，是「95 控件」的大头。
           现在：常驻的只有「导出 / 撤销 / 重做 / 标注 / 样式 / 更多」，
           标注轨与改图条按需出现（见下方 v-if）。 -->
      <div class="figure__toolbar">
        <button type="button" class="btn btn--primary" @click="emit('export')">导出 PNG</button>

        <span class="figure__toolbar-sep" />

        <!-- 撤销重做常驻：它是「改错了」唯一的即时出口，
             收进下拉等于让人多点一次才能回退。 -->
        <button
          type="button"
          class="btn btn--icon"
          :disabled="!canUndo"
          title="撤销上一步改动（Ctrl+Z）"
          aria-label="撤销"
          @click="emit('undo')"
        >
          ↶
        </button>
        <button
          type="button"
          class="btn btn--icon"
          :disabled="!canRedo"
          title="重做（Ctrl+Shift+Z）"
          aria-label="重做"
          @click="emit('redo')"
        >
          ↷
        </button>

        <span class="figure__toolbar-spacer" />

        <span class="figure__toolbar-hint">
          <template v-if="fromTitle">来自实验「{{ fromTitle }}」 · </template>
          {{ exportHint }} px
        </span>

        <!-- 标注：进入模式后才显示左缘竖轨。用 aria-pressed 表达「已进入」，
             颜色只做辅助 —— 只靠高亮的话，色觉差异的用户看不出状态。 -->
        <button
          type="button"
          class="btn"
          :class="{ 'btn--on': annOpen }"
          :aria-pressed="annOpen"
          title="在图上加文字 / 箭头 / 方框，导出时一起合并"
          @click="emit('toggle-ann')"
        >
          标注<template v-if="annotationsCount > 0">（{{ annotationsCount }}）</template>
        </button>

        <!-- 参数：右侧常驻参数面板（V4-2 · Origin 式）。宽屏占第三列、窄屏贴右浮层；
             点一下收起 / 展开 —— 收起后画布拿回那 244px。 -->
        <button
          type="button"
          class="btn"
          :class="{ 'btn--on': paramOpen }"
          :aria-pressed="paramOpen"
          title="右侧参数面板：图型 / 坐标轴 / 字号 / 配色 / 图例（点一下收起 / 展开）"
          @click="emit('toggle-param')"
        >
          参数
        </button>

        <!-- 其余「用完就走」的动作收进更多：加入拼图 / 存入图库 / 回传 / 草稿 -->
        <el-dropdown trigger="click" @command="onMoreCommand">
          <button type="button" class="btn">更多 ▾</button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="composite">加入拼图</el-dropdown-item>
              <el-dropdown-item command="library">存入图库</el-dropdown-item>
              <el-dropdown-item command="upload" divided>回传实验记录</el-dropdown-item>
              <el-dropdown-item command="save-draft" divided>存草稿</el-dropdown-item>
              <el-dropdown-item command="load-draft">读草稿</el-dropdown-item>
              <el-dropdown-item command="reset" divided>重置图表</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>

      <!-- 标注工具：点「标注」后才出现，浮在画布左缘的竖轨。
           常驻时它占 40px 宽 × 9 个控件，而多数人画完一张图只进一次标注模式。 -->
      <div
        v-if="annOpen"
        class="figure__anntool"
        title="选个工具在图上画，导出的 PNG 会带上；画完再点一次「标注」收起"
        @keydown="emit('ann-keydown', $event)"
        tabindex="0"
      >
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
            v-for="c in themeAnnotation"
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

      <!-- 元素级编辑条：改单柱色 / 摆图例。
           **按需出现**（B5-17）：只有选中某根柱子、或已经改过色时才显示。
           一直铺着一条 17 个控件的横条，会让「还没选柱子」的人以为
           这页有一半功能是灰的、点不动的。 -->
      <div v-if="pickedBar || overrideCount > 0" class="figure__edittool">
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
              v-for="c in themeAnnotation"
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

        <!-- 撤销/重做已移到顶部工具条（B5-17）：
             它们不只作用于「改柱子」——画标注、套样式都走同一条历史，
             藏在这条只在选中柱子时出现的横条里会自相矛盾。 -->
        <div v-if="overrideCount > 0" class="figure__edittool-group">
          <button type="button" class="btn btn--tiny" @click="emit('clear-overrides')">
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
/* ---- 顶部一行 ---- */
.figure__toolbar {
  grid-column: 1 / -1;
  grid-row: 1;
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--rule-strong);
}

.figure__toolbar-spacer {
  margin-left: auto;
}

/* 分组竖线（B5-17）：把「导出」与「撤销/重做」分开。
   两组操作的性质差得远 —— 前者是交付，后者是编辑纠错。 */
.figure__toolbar-sep {
  width: 1px;
  height: 18px;
  background: var(--rule);
  margin: 0 2px;
}

/* 图标按钮（撤销 / 重做）：方形，与文字按钮同高。
   用 ↶ ↷ 而不是「撤销」「重做」四个字，是因为它们有成熟的通用符号，
   而顶部一行要留给主操作。aria-label 保证读屏名字不丢。 */
.btn--icon {
  width: 28px;
  padding: 5px 0;
  text-align: center;
  font-size: 13.5px;
  line-height: 1;
}

.btn:disabled {
  /* ink-300 实测对比度 1.6:1 —— 两个箭头几乎看不见，读作「这里坏了」。
     ink-400 + 0.6 不透明度：仍明显弱于可用态（那是 ink-600），但看得出是个按钮。 */
  color: var(--ink-400);
  border-color: var(--rule);
  cursor: not-allowed;
  background: transparent;
}

/* 按下态（标注 / 样式）：墨框 + 极浅底。
   不用主色填充 —— v2 里主色只给「当前选中」，而这两个是「面板开着」。 */
.btn--on {
  border-color: var(--ink-900);
  color: var(--ink-900);
  background: var(--hover-wash);
}


.figure__toolbar-hint {
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
  color: var(--ink-400);
  margin-left: 2px;
}


/* 按钮：直角、纸白、悬停只变边线（与全站一致）。
   不再用蓝底主色 —— v2 里「主按钮」是墨底。 */
.btn {
  border: 1px solid var(--rule);
  background: transparent;
  border-radius: 0;
  padding: 5px 11px;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-600);
  cursor: pointer;
  transition: border-color 0.14s ease, color 0.14s ease, background-color 0.14s ease;
}

.btn:hover {
  border-color: var(--ink-900);
  color: var(--ink-900);
}

.btn--primary {
  background: var(--ink-900);
  border-color: var(--ink-900);
  color: var(--paper-0);
}

.btn--primary:hover {
  /* 2026-12-03：深色面 hover 改提亮（ink-hover 只有 1.09:1，看不见）。
   *
   * ⚠️ 这里原来有**两条同名规则**，后一条写 `--scia-primary-dark`，
   * 把前一条整个覆盖掉 —— 于是「导出 PNG」这类按钮的 hover 一直是
   * 几乎不可见的 #0a0b0e。两次改动分别落在两条上，只有后一条生效，
   * 是那种「文档里记着改过、界面上却没用」的典型。
   */
  background: var(--ink-lift);
  border-color: var(--ink-lift);
  color: var(--paper-0);
}


.figure__anntool {
  /* 竖轨（2026-12-02）：画布左侧独立一列，纵向排列。
     不浮在画布上方 —— 画布按比例居中，纸面比画布区窄，
     浮层会落在纸外的灰底上，读作「悬空的东西」。
     改成 grid 的一列之后它和画布并排，位置由纸面自己决定。
   *
   * `align-self: start`（B5-17 补）：原来它被 grid 拉伸到与画布同高，
   * 里面 9 个控件排完之后下面是一大片空白色框 —— 看着像「工具没加载完」。
   * 现在高度只到内容，工具条就是工具条。 */
  grid-column: 1;
  grid-row: 2;
  align-self: start;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
  padding: 8px 0;
  background: var(--paper-card);
  border: 1px solid var(--rule);
  border-radius: 0;
  outline: none;
}


.figure__anntool-label {
  font-size: var(--fs-micro);
  letter-spacing: 0.08em;
  color: var(--ink-400);
  flex: 0 0 auto;
}


.figure__anntool-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 32px;
  padding: 2px;
  background: var(--paper-1, #f7f7f4);
  /* 6px，不是 8px —— 外层容器 .figure__anntool 是 8px，内层凹槽必须**比外层小一档**
     才显得"陷进去"。内外同为 8 会让这块灰底在体系上"消失"（四角与白条同弧度），
     分段容器就只剩颜色差异、没有形态差异。
     内层按钮 .annbtn 也是 6px：两者同值是对的，靠 2px 灰边托出分组。 */
  border-radius: var(--r-0, 0);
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
  justify-content: center;
  height: 24px;
  width: 28px;
  padding: 0;
  font-size: var(--fs-micro);
  line-height: 1.1;
  color: var(--ink-600);
  background: transparent;
  border: none;
  border-radius: 0;
  cursor: pointer;
}


/* ---- hover：只给「未选中」的按钮 ----
 *
 * ## 为什么必须排除 .annbtn--on
 *
 * 伪类也算一级特异性：
 *   `.annbtn[data-v]:hover`   = (0,3,0)
 *   `.annbtn--on[data-v]`     = (0,2,0)
 * 通用 hover 赢，于是选中态被整个接管 —— 实测（2026-12-03）：
 *   选中    白字 / 墨底 #16181d          → 17.8:1
 *   选中+hover  墨字 / 透明（=纸白）      → **1.0:1，按钮看着消失了**
 *
 * 上一版还叠了第二个原因：这里原本用 `--scia-primary-a08`，
 * 而它在 legacy-bridge 里被定义成 `transparent`（v1 蓝色半透明体系作废时统一置空）。
 * 所以 hover 不是「变浅」而是「彻底没有底」。
 *
 * 换成 `--hover-wash`（墨的 7.5% 透明度）后，在纸底上叠出 #e6e6e4，
 * 与页底对比约 1.16 —— 刚好看得出来，又不至于在 32px 竖轨里做成一个色块。
 * -------------------------------------------------------------------- */
.annbtn:not(.annbtn--on):hover {
  color: var(--ink-900);
  background: var(--hover-wash);
}


/* ---- 选中态 ----
 *
 * 清掉了两处重复声明（`color` 写两次、`background` 写两次，
 * 后写的覆盖前面的，前一行是死代码）。
 *
 * hover 时不再换底色，只把墨再压深一档 —— 选中态的形状不能变，
 * 只能变「深浅」。这是「已选中」这个状态的唯一表达方式：
 * 它在任何时刻都必须是一个实心块。
 * -------------------------------------------------------------------- */
.annbtn--on {
  color: var(--paper-0);
  background: var(--ink-900);
}

.annbtn--on:hover {
  /* 2026-12-03：提亮一档（#2d2f33），白字仍有 13.8:1，看得见变化。 */
  color: var(--paper-0);
  background: var(--ink-lift);
}


.figure__anntool-colors {
  display: grid;
  grid-template-columns: repeat(2, 13px);
  gap: 5px;
  justify-content: center;
  padding: 4px 0 2px;
  border-top: 1px solid var(--rule);
}

.anncolor {
  width: 13px;
  height: 13px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 50%;
  cursor: pointer;
  box-shadow: 0 0 0 1px rgba(29, 33, 41, 0.10);
}

/* 2026-12-03：色块原来完全没有 hover。13×13 的小圆点本来就不显眼，
   不给反馈就完全不像能点的东西。
 *
 * 用「外环变粗」而不是换色：换色会和色块本身的颜色打架
 * （它可能就是要在几个近似色里挑），外环是唯一的无歧义信号。
 * -------------------------------------------------------------------- */
.anncolor:hover {
  box-shadow: 0 0 0 2px var(--ink-400);
}

.anncolor--on {
  border-color: var(--paper-0);
  box-shadow: 0 0 0 2px var(--ink-900);
}

.anncolor--on:hover {
  box-shadow: 0 0 0 2px var(--ink-900), 0 0 0 3px var(--ink-400);
}

/* 竖轨放不下整句提示：收成 9px 的一行说明，只在有内容时出现 */
.figure__anntool-hint {
  display: none;
}

.figure__anntool .btn--tiny {
  width: 28px;
  padding: 3px 0;
  font-size: var(--fs-micro);
  line-height: 1.2;
  border-color: var(--rule);
}

.figure__edittool {
  /* 改图条（2026-12-02）：画布下方独立一行，通栏。
     与标注轨同理，不做浮层 —— 浮在纸外的灰底上会读作悬空。
     一行 32px，比原来独占 36px 的一整条工具行省，也比浮层稳。 */
  grid-column: 1 / -1;
  grid-row: 3;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 5px 12px;
  background: var(--paper-card);
  border: 1px solid var(--rule);
  border-radius: 0;
}


.figure__edittool-label {
  font-size: var(--fs-micro);
  letter-spacing: 0.08em;
  color: var(--ink-400);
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
  font-size: var(--fs-micro);
  color: var(--ink-400);
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.edittip,
.edittip--btn {
  color: var(--ink-400);
  font-size: var(--fs-micro);
}


.edittip {
  font-size: 11.5px;
  color: var(--scia-text-weak);
  white-space: nowrap;
}


.edittip--btn {
  padding: 2px 7px;
  font-size: 11.5px;
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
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


/* 图例九宫格（2026-12-03）
 *
 * 原来 hover 用 `--scia-primary-halo`、拖拽经过用 `--scia-primary-a35` ——
 * 这两个在 legacy-bridge 里都被定义成 `transparent`（v1 蓝色光晕体系作废时置空）。
 * 于是 9 个格子有 9 个完全无反馈：鼠标扫过去什么也不发生，拖拽也没有落点提示。
 *
 * 三层必须能区分开：
 *   hover       指针在哪      → 一层墨渍
 *   拖拽经过     会放到哪      → 更深一档
 *   已放置       图例现在在这   → 墨底（白点）
 * -------------------------------------------------------------------- */
.legendgrid__cell:hover {
  background: var(--hover-wash);
  border-color: var(--ink-400);
}


.legendgrid__cell--hover {
  background: var(--active-wash);
  border-color: var(--ink-600);
}


.legendgrid__cell--on {
  background: var(--ink-900, #16181d);
  border-color: var(--ink-900, #16181d);
}

/* 已放置的格子 hover：不能变浅，只把边框提亮 */
.legendgrid__cell--on:hover {
  background: var(--ink-lift);
  border-color: var(--ink-900);
}


.btn--tiny {
  padding: 3px 10px;
  font-size: 11.5px;
}
</style>
