<script setup lang="ts">
/**
 * 科研绘图的左侧面板：场景模板 + 图表类型 + 数据表（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * ## 为什么 props 传值、方法用 emit
 *
 * 这一栏做的事都是「点一下、改一个数」，状态仍归父组件所有 ——
 * 拆出去只为了让父组件从 146 行模板里解放出来，不是要搬状态。
 *
 * `mergeBlockReason` 是唯一用**函数 props** 而不是 emit 的：它要**返回值**
 * （空串 = 可合并，否则是可读的拒绝原因），emit 是单向广播，拿不到返回值。
 *
 * ## 表头为什么要动态算
 *
 * 系数类图把三列解释成「估计值 / 置信下界 / 置信上界」，表头必须跟着变 ——
 * 否则用户不知道第二、三列该填什么，填错会画出「下界大于上界」的怪图。
 */
import { SCENARIOS } from "@/constants/chart-scenarios";
import { KIND_GROUPS, KINDS, isCiKind } from "@/constants/figure";
import type { ChartKind, DataRow, SeriesCfg, ValueKey } from "@/types/figure";
import { ROW_KEYS } from "@/utils/figureEdit";

const props = defineProps<{
  kind: ChartKind;
  rows: DataRow[];
  series: SeriesCfg[];
  /** 当前选中的场景（只用于按钮高亮，用户手改任何一项后会被清空） */
  activeScenario: string;
  /** 有没有可拆的合并层 */
  canSplit: boolean;
  /** 已合并层数，只用于「拆分」按钮的悬停提示 */
  mergeCount: number;
  /** 合并受阻原因（空串 = 可合并）。需要返回值，所以用函数 props 而不是 emit */
  mergeBlockReason: (index: number) => string;
}>();

const emit = defineEmits<{
  (e: "pick-scenario", id: string): void;
  (e: "pick-kind", kind: ChartKind): void;
  (e: "add-row"): void;
  (e: "open-import"): void;
  (e: "do-split"): void;
  /** 单元格改完提交一次历史快照（撤销栈的入口） */
  (e: "commit"): void;
  (e: "remove-row", index: number): void;
  (e: "merge-into", index: number): void;
  (e: "set-category", row: DataRow, value: string): void;
  (e: "set-cell", row: DataRow, key: ValueKey, value: string): void;
}>();

/** 三列的键。用 figureEdit 里那份，避免两处各写一份 ["a","b","c"] 慢慢错开。 */
const VALUE_KEYS: ValueKey[] = ROW_KEYS as ValueKey[];

/** 数据表列名：系数类图换语义、省域分布只用第一列、其余用系列自己的名字。 */
function columnLabel(index: number): string {
  if (isCiKind(props.kind)) {
    if (index === 0) return "估计值";
    if (index === 1) return "置信下界";
    if (index === 2) return "置信上界";
    return `系列 ${index + 1}`;
  }
  // 省域分布只用第一列（数值），后两列没有语义。
  // 显示「—」而不是「系列 2」，否则用户会以为那两列也必须填。
  if (props.kind === "mapbubble" && index > 0) return "—";

  /* 其余图型用系列自己的名字。早先这里硬返回「系列 N」，结果场景预设里配好的
     「销售毛利率」只在图例里有、表头里没有 —— 用户在表里看到「系列 2」，
     根本不知道该列填的是净利率还是 ROE，只能去图例反查。 */
  const name = props.series[index]?.name?.trim();
  return name ? name : `系列 ${index + 1}`;
}
</script>

<template>
    <aside class="figure__panel">
      <!-- 场景预设放在图型之上：用户想的是「我要画财务分析的图」，
           不是「我要画折线图」。先选业务，再选形状。 -->
      <div class="figure__panel-head">
        <span class="figure__panel-title">场景模板</span>
        <span class="figure__panel-hint">一键配好标题与数据</span>
      </div>
      <div class="scene-row">
        <button
          v-for="item in SCENARIOS"
          :key="item.id"
          type="button"
          class="scene"
          :class="{ 'scene--active': activeScenario === item.id }"
          :title="item.hint"
          @click="emit('pick-scenario', item.id)"
        >
          {{ item.name }}
        </button>
      </div>

      <div class="figure__panel-head">
        <span class="figure__panel-title">图表类型</span>
      </div>
      <div class="figure__kinds">
        <!-- 按组渲染：9 种图型平铺成一列会看不出「哪几个是原来的」。
             分组还能提示用户：实证组需要「估计值 + 上下界」的填法。 -->
        <template v-for="group in KIND_GROUPS" :key="group">
          <div class="kind-group-label">{{ group }}</div>
          <div class="kind-group-body">
            <button
              v-for="item in KINDS.filter((k) => k.group === group)"
              :key="item.key"
              type="button"
              class="kind"
              :class="{ 'kind--active': kind === item.key }"
              :data-kind="item.key"
              :title="item.hint"
              @click="emit('pick-kind', item.key)"
            >
              {{ item.label }}
            </button>
          </div>
        </template>
      </div>

      <div class="figure__panel-head figure__panel-head--split">
        <span class="figure__panel-title">数据（{{ rows.length }} 行）</span>
        <div class="figure__panel-tools">
          <button type="button" class="mini" @click="emit('add-row')">加行</button>
          <button type="button" class="mini" @click="emit('open-import')">取实验数</button>
          <!-- 只有合并过才出现：没合并时它是个永远点不动的死按钮，占位还让人困惑 -->
          <button
            v-if="canSplit"
            type="button"
            class="mini"
            :title="`拆回合并前的两列（已合并 ${mergeCount} 层，可逐层还原）`"
            @click="emit('do-split')"
          >
            拆分
          </button>
        </div>
      </div>

      <div class="figure__table-wrap">
        <table class="tbl">
          <thead>
            <tr>
              <th class="tbl__cat">
                {{ isCiKind(kind) ? "变量" : kind === "mapbubble" ? "省份" : "类别" }}
              </th>
              <th v-for="(item, index) in series" :key="index" class="tbl__num">
                <span :class="{ 'tbl__off': !item.show }">
                  {{ columnLabel(index) }}
                </span>
              </th>
              <th class="tbl__del" />
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, rowIndex) in rows" :key="rowIndex">
              <td>
                <input
                  class="tbl__input"
                  type="text"
                  :value="row.category"
                  placeholder="如 260"
                  @input="emit('set-category', row, ($event.target as HTMLInputElement).value)"
                  @change="emit('commit')"
                />
              </td>
              <td v-for="key in VALUE_KEYS" :key="key">
                <input
                  class="tbl__input tbl__input--num"
                  type="number"
                  step="any"
                  :value="row[key] ?? ''"
                  placeholder="—"
                  @input="emit('set-cell', row, key, ($event.target as HTMLInputElement).value)"
                  @change="emit('commit')"
                />
              </td>
              <td>
                <button
                  type="button"
                  class="tbl__del-btn"
                  title="删掉这一行"
                  @click="emit('remove-row', rowIndex)"
                >
                  ×
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="figure__series">
        <!-- 用 div 而不是 label：里面多了个按钮，label 会把"点按钮"也算成"点这一行" -->
        <div v-for="(item, index) in series" :key="index" class="series-row">
          <el-checkbox v-model="item.show" size="small" @change="emit('commit')" />
          <input
            class="tbl__input"
            type="text"
            :value="item.name"
            maxlength="24"
            @input="item.name = ($event.target as HTMLInputElement).value"
            @change="emit('commit')"
          />
          <button
            v-if="index > 0"
            type="button"
            class="series-merge"
            :disabled="mergeBlockReason(index) !== ''"
            :title="
              mergeBlockReason(index) === ''
                ? '把这一列逐点加进上一列（可撤销、可拆分）'
                : mergeBlockReason(index)
            "
            @click="emit('merge-into', index)"
          >
            ⇤
          </button>
        </div>
      </div>
    </aside>
</template>

<style scoped>
/* 与右栏共用的一小段（`.figure__panel` / 标题行）。scoped 下父组件的样式
   不会作用于子组件元素（子组件没有父的 data-v），所以必须复制一份。 */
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

.figure__panel-head--split {
  justify-content: space-between;
}

/* 以下为左栏专属，从 figure-view.css 逐行搬来 */
.scene-row {
  display: flex;
  gap: 4px;
  padding: 8px 12px;
}

.scene {
  flex: 1 1 0;
  min-width: 0;
  padding: 6px 4px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface);
  font-size: 11.5px;
  color: var(--scia-text-secondary, var(--scia-text-body));
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: background 0.15s, border-color 0.15s, color 0.15s;
}

.scene:hover {
  /* 2026-12-03：原来读 --scia-fill(=paper-1) —— 与面板底同色，实测 1.06:1。
     场景切换是这一栏的第一步操作，必须有明确反馈。 */
  background: var(--hover-wash);
  border-color: var(--ink-400);
}

.scene--active {
  background: var(--scia-primary-soft);
  border-color: var(--scia-primary-border);
  color: var(--scia-primary-dark);
  font-weight: 600;
}

.figure__panel-hint {
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.figure__panel-title {
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  color: var(--scia-text-title);
}

.figure__panel-tools {
  display: flex;
  gap: 6px;
}

.mini {
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  color: var(--scia-text-body);
  padding: 3px 8px;
  cursor: pointer;
  transition: all 0.16s var(--scia-ease);
}

.mini:hover {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

/* 外层改成纵向流：里面按组排，每组一个 3 列网格。
   原来是单一 3 列网格，9 种图型会挤成三行且看不出分组。 */
.figure__kinds {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 12px;
  /* 压扁之后 10 种图型约 225px。上限设 236 是安全阀：
     再高说明字体/边距被改大了，那时宁可让它滚，也不要把数据表挤没。
     （2026-11-17 实测：不设上限、按钮 33px 时数据表只有 76px） */
  max-height: 236px;
  overflow-y: auto;
}

.kind-group-label {
  margin-top: 0;
  font-size: 11px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  letter-spacing: 0.4px;
}

.kind-group-label:first-child {
  margin-top: 0;
}

.kind-group-body {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
  margin-bottom: 4px;
}

.kind {
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: var(--r-0, 0);
  /* 4px 上下：按钮 27px 高，仍高于 24px 的点击下限。
     原来 7px 时整块 286px，把数据表挤到只剩表头。 */
  padding: 4px 2px;
  font-size: 11.5px;
  color: var(--scia-text-body);
  cursor: pointer;
  transition: all 0.16s var(--scia-ease);
}

.kind:hover {
  /* 2026-12-03：原来只变边框与文字色。文字从 ink-600 到 ink-900 是可见的，
     但 10 个按钮排成两行时，只有边框与字色变化会让整片区域显得"没动"。
     补一层底色，扫视时能立刻定位到指针在哪一个上。 */
  border-color: var(--scia-primary);
  color: var(--scia-primary);
  background: var(--hover-wash);
}

.kind--active {
  border-color: var(--scia-primary);
  background: var(--active-wash);
  color: var(--scia-primary);
  font-weight: 600;
}

/* 选中项 hover（2026-12-03）
 *
 * 第一版写成「背景与边框都和基础态相同」，等于没有变化 ——
 * 实测仍是 HOVER-NONE。选中项的 hover 只能靠**边框加粗**来表达：
 * 底色与字色都已经到顶，再深会让它看起来像另一个状态。
 * inset 0 0 0 1px 是「在 1px 边框内侧再加 1px」，视觉上是 2px 边框，
 * 但不会改变盒模型尺寸（用 border-width 会让 10 个按钮互相错位）。
 */
.kind--active:hover {
  background: var(--active-wash);
  border-color: var(--ink-900);
  color: var(--ink-900);
  box-shadow: inset 0 0 0 1px var(--ink-900);
}

.figure__table-wrap {
  flex: 1;
  /* 至少留 4 行：5 行数据全看得见才不用来回滚 */
  min-height: 120px;
  overflow: auto;
  padding: 0 12px;
}

.tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}

.tbl th {
  position: sticky;
  top: 0;
  background: var(--scia-surface);
  font-weight: 500;
  color: var(--scia-text-muted);
  text-align: center;
  padding: 4px 3px;
  border-bottom: 1px solid var(--scia-border);
  z-index: 1;
  /* 系列名可能是「净资产收益率」这种 6 字词。
     不换行会被挤成竖排一个字一行，反而更看不懂。 */
  white-space: normal;
  line-height: 1.25;
  word-break: keep-all;
}

.tbl__num {
  width: 56px;
}

.tbl__del {
  width: 20px;
}

.tbl td {
  padding: 2px 2px;
}

.tbl__off {
  color: var(--scia-text-disabled);
  text-decoration: line-through;
}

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

.tbl__input--num {
  text-align: right;
  -moz-appearance: textfield;
}

.tbl__input--num::-webkit-outer-spin-button,
.tbl__input--num::-webkit-inner-spin-button {
  -webkit-appearance: none;
  margin: 0;
}

.tbl__del-btn {
  border: none;
  background: transparent;
  color: var(--scia-text-disabled);
  font-size: 13.5px;
  line-height: 1;
  cursor: pointer;
  padding: 2px 4px;
  border-radius: var(--r-0, 0);
}

.tbl__del-btn:hover {
  /* 2026-12-03：--scia-tone-red-bg 在 v2 桥接里是 transparent，
     所以原来 hover 只有文字变红、没有底。而这个 × 是**删除行**的操作，
     又是全站唯一没有任何悬停提示的破坏性按钮（实测 22×18，很小）。 */
  color: var(--seal);
  /* 2026-12-03：这个 × 只有 22×18，底色再浅也难被看见，
     所以用「描边 + 底」两个信号：细红框标示命中区，浅红底标示状态。
     不用 10% 印章红铺满 —— 那会把红字对比压到 4.0（跌破 AA）。 */
  background: var(--seal-soft);
  box-shadow: inset 0 0 0 1px var(--seal);
}

.figure__series {
  border-top: 1px solid var(--scia-border);
  padding: 6px 12px 8px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.series-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

/* 合并按钮：18px 见方，塞在系列名输入框右边。
   做成小按钮而不是独立一行，是因为左栏高度已被图表类型吃掉 286px。 */
.series-merge {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  background: var(--scia-surface);
  color: var(--scia-text-weak);
  font-size: 11.5px;
  line-height: 1;
  cursor: pointer;
}

.series-merge:hover:not(:disabled) {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.series-merge:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

/* 合并按钮：18px 见方，塞在系列名输入框右边。
   做成小按钮而不是独立一行，是因为左栏高度已被图表类型吃掉 286px。 */
.series-merge {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  background: var(--scia-surface);
  color: var(--scia-text-weak);
  font-size: 11.5px;
  line-height: 1;
  cursor: pointer;
}

.series-merge:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

</style>
