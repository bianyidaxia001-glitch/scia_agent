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
import { computed, ref } from "vue";

import { SCENARIOS } from "@/constants/chart-scenarios";
import { KIND_GROUPS, KINDS, isCiKind } from "@/constants/figure";
import type { ChartKind, ColumnRole, DataRow, SeriesCfg, ValueKey } from "@/types/figure";
import { ROW_KEYS } from "@/utils/figureEdit";
import { parseTable, type ParsedTable } from "@/utils/tablePaste";
import { ERROR_BAR_HINTS, ERROR_BAR_LABELS, type ErrorBarKind } from "@/utils/stats";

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
  /** 误差棒类型（B5-9） */
  errorBar: ErrorBarKind;
  /** 显示中的数值列数（>1 时「按行汇总」才有意义） */
  valueColumnCount: number;
  /** 两联图开关（B5-15） */
  twoPanel: boolean;
}>();

const emit = defineEmits<{
  (e: "pick-scenario", id: string): void;
  (e: "pick-kind", kind: ChartKind): void;
  (e: "add-row"): void;
  (e: "open-import"): void;
  (e: "do-split"): void;
  /** 切两联图（B5-15） */
  (e: "set-two-panel", value: boolean): void;
  /** 单元格改完提交一次历史快照（撤销栈的入口） */
  (e: "commit"): void;
  (e: "remove-row", index: number): void;
  (e: "merge-into", index: number): void;
  (e: "set-category", row: DataRow, value: string): void;
  (e: "set-cell", row: DataRow, key: ValueKey, value: string): void;
  /** 粘贴 / CSV 解析出结果（B5-7 / B5-8） */
  (e: "paste-table", table: ParsedTable): void;
  /** 粘贴失败，带可读原因 */
  (e: "paste-failed", reason: string): void;
  /** 打开 CSV 文件选择（B5-8） */
  (e: "open-csv"): void;
  /** 切误差棒类型（B5-9） */
  (e: "set-error-bar", kind: ErrorBarKind): void;
}>();

/** 「自动」在 el-select 里的值。不能用空串 —— 见 `setRole` 的注释。 */
const AUTO_ROLE = "__auto__";

/** 槽位键。用 figureEdit 里那份，避免两处各写一份 ["a"…"f"] 慢慢错开。 */
const VALUE_KEYS: ValueKey[] = ROW_KEYS as ValueKey[];

/**
 * 粘贴 Excel 数据（B5-7）。
 *
 * ## 为什么只处理纯文本
 *
 * `clipboardData.getData("text/plain")` 拿到的是「制表符分列、换行分行」的
 * 纯文本 —— 这正是 Excel / WPS / Numbers / Google Sheets 复制时都会提供的格式。
 * 不去读 `text/html`：那里面是带样式的表格，解析它要处理 colspan/rowspan，
 * 而纯文本版本已经够用且各家一致。
 *
 * ## 为什么解析失败要说清原因
 *
 * 「粘了没反应」是最差的结果 —— 用户会反复试、以为剪贴板没内容。
 * 所以三种情况各有提示：没解析出数值列、只有一行、需要先点表格（后者靠 focus 样式）。
 */
function onPaste(event: ClipboardEvent): void {
  const text = event.clipboardData?.getData("text/plain") ?? "";
  if (text.trim() === "") return;
  // 阻止默认行为：否则粘贴会落进某个输入框（表格里最后一个获得焦点的格子）
  event.preventDefault();
  const table = parseTable(text);
  if (table.columns.length === 0) {
    emit("paste-failed", "没解析出数值列 —— 复制时要把数据列一起选上（第一列当类别名）");
    return;
  }
  if (table.categories.length === 0) {
    emit("paste-failed", "只读到表头，没有数据行");
    return;
  }
  emit("paste-table", table);
}

/**
 * 设置某一列的角色（B5-6）。
 *
 * 传空串 = 「自动」，把 `role` 删掉而不是写成 `undefined` ——
 * JSON 序列化时 `{role: undefined}` 会被丢掉，两种写法结果一样，
 * 但 `delete` 更明确地表达「回到未配置状态」。
 */
function setRole(index: number, role: string): void {
  const cfg = props.series[index];
  if (!cfg) return;
  // `AUTO_ROLE` 而不是空串（B5-17 实测）：Element Plus 把 `value=""` 当成「未选」，
  // 下拉框渲染的是 placeholder「请选择」—— 于是「自动」这个选项永远显示不出来，
  // 用户以为这一列的角色还没配。
  if (role === AUTO_ROLE) {
    delete cfg.role;
  } else {
    cfg.role = role as ColumnRole;
  }
  emit("commit");
}

/**
 * 表里要渲染哪些数值列（B5-17）。
 *
 * 只返回**勾选了 show 的系列**，并且带原数组下标 —— 表格的
 * `VALUE_KEYS[index]`、`columnLabel(index)`、`cellOf(row, index)` 全按原下标取数，
 * 用过滤后的序号会让「勾掉第 2 列」变成「第 2 列之后整体左移一列」，
 * 数据静默错位（B5-5 就踩过「表头与数据列各走一套」的同类坑）。
 *
 * 全勾掉时返回空数组：表格只剩类别列，看起来像坏了 —— 所以下面给了提示。
 */
const visibleColumns = computed<number[]>(() =>
  props.series.reduce<number[]>((acc, item, index) => {
    if (item.show) acc.push(index);
    return acc;
  }, []),
);

/**
 * 第 index 列的输入框值。
 *
 * 直接写 `row[key] ?? ""` 在旧数据上会得到 `undefined ?? ""` = `""`（没问题），
 * 但 `:value` 收到 `undefined` 时 Vue 会**保留 DOM 上次的值** ——
 * 切换文献/导入数据后旧数字还留在框里。统一在 JS 里收成 `number | ""` 更稳。
 */
/**
 * 误差棒的提示语。
 *
 * 三种状态各说一句，因为它们的含义完全不同，用户不看完不会知道自己在画什么：
 * - `不画` + 多列 → 「每列一个系列」
 * - 选了某种误差 → 「把几列当重复、算均值」（这一步最容易被误解）
 * - 选了误差但只有一列 → 「没法算」（单列没有重复值，除 n−1 会除零）
 */
/**
 * 两联图的可用性判断与提示（B5-15）。
 *
 * 三档：
 * - 图型不支持（饼图/雷达图没有 x 轴可共享）→ 开关不显示
 * - 支持但 y 列不足 2 个 → 开关显示为禁用 + 说清要加一列
 * - 可用 → 显示开关
 */
/**
 * 「设置」抽屉是否展开（B5-17）。
 *
 * 默认收起：误差棒 / 两联图 / 列设置三项都是「改这张表怎么读」，
 * 打开一个数据集时通常一次设完就不再动，常年铺在首屏等于占着位置。
 *
 * 为什么不放进 props 由父组件管：这块不参与撤销快照，也不跨组件通信，
 * 是纯 UI 展开状态。放父组件只会让 FigureView 多一个 ref 和两个 emit。
 */
const settingsOpen = ref(false);

type ImportCommand = "experiment" | "csv" | `scenario:${string}`;

/**
 * 「导入」下拉：把三条会**替换整张表**的入口收在一处。
 *
 * 为什么连场景模板一起收进来：场景模板本质就是「套一份示例数据」，
 * 与「从实验记录取数」「导入 CSV」是同一类动作（换掉表里的数）。
 * B5-17 之前它独占左栏顶部 5 个按钮，是首屏最大的非核心区块。
 */
function onImportCommand(command: ImportCommand): void {
  if (command === "experiment") {
    emit("open-import");
    return;
  }
  if (command === "csv") {
    emit("open-csv");
    return;
  }
  if (command.startsWith("scenario:")) {
    emit("pick-scenario", command.slice("scenario:".length));
  }
}

const twoPanelSupported = computed<boolean>(
  () => props.kind === "line" || props.kind === "bar",
);
const twoPanelHint = computed<string>(() => {
  if (!twoPanelSupported.value) {
    return "";
  }
  if (props.valueColumnCount < 2) {
    return "两联图要两个数值列：上图第一个、下图其余。现在只有一列";
  }
  if (props.twoPanel) {
    return "已开：上图第一个数值列，下图其余；hover 一边，另一边同步显示指示线";
  }
  return "上下两个图共享横轴，适合「上图主指标、下图残差/误差」";
});

const errorBarHint = computed<string>(() => {
  if (props.errorBar === "none") {
    return props.valueColumnCount > 1
      ? `每列各画一根柱（${props.valueColumnCount} 个系列）。想让几列算成「均值±误差」，在上面选一种误差棒。`
      : "只画当前这一列的值。";
  }
  if (props.valueColumnCount <= 1) {
    return "误差棒至少需要两列重复值（一行里同一个类别测了两次以上），当前只有一列 —— 先在表里多填一列。";
  }
  return `${ERROR_BAR_HINTS[props.errorBar]}。现在会把这一行的 ${props.valueColumnCount} 列当成同一组的重复测量，汇总成一根柱。`;
});

function cellOf(row: DataRow, index: number): number | "" {
  const key = VALUE_KEYS[index];
  if (!key) return "";
  const value = row[key];
  return value === null || value === undefined ? "" : value;
}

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
    <aside class="figure__panel figure__panel--data">
      <!-- 两步流（B5-17）：首屏只有「① 选类型 → ② 填数据」。
           场景模板 / 误差棒 / 两联图 / 列设置全部收进各自的下拉或折叠区，
           不是删功能 —— 需求仍在，只是不再与人抢注意力。 -->
      <div class="figure__step-head">
        <span class="figure__step-no">01</span>
        <span class="figure__panel-title">图表类型</span>
        <span class="figure__panel-hint">点一下即换</span>
      </div>
      <div class="figure__kinds">
        <!-- 按组渲染：10 种图型平铺成一列会看不出「哪几个是原来的」。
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

      <div class="figure__step-head figure__step-head--split">
        <span class="figure__step-no">02</span>
        <!-- `title` 并非多余：1024 档下列名会被省略号截成「数据（5…」，
             hover 要能看全（见 `.figure__step-head--split` 的样式注释）。 -->
        <span class="figure__panel-title" title="当前图表的数据表">数据（{{ rows.length }} 行）</span>
        <div class="figure__panel-tools">
          <button type="button" class="mini" title="在表尾加一行" @click="emit('add-row')">＋行</button>
          <!-- 三条「整表替换」的入口收成一个下拉：取实验数 / CSV / 示例数据。
               研究者真实动作是「把 Excel 里的数弄进来」，这三条都算，
               而「加行」是兜底，所以它自己留一个按钮。 -->
          <el-dropdown trigger="click" @command="onImportCommand">
            <button type="button" class="mini">导入 ▾</button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="experiment">从实验记录取数</el-dropdown-item>
                <el-dropdown-item command="csv">导入 CSV 文件</el-dropdown-item>
                <el-dropdown-item
                  v-for="item in SCENARIOS"
                  :key="item.id"
                  :command="`scenario:${item.id}`"
                  divided
                >
                  {{ activeScenario === item.id ? "✓ " : "" }}{{ item.name }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <button
            type="button"
            class="mini"
            :class="{ 'mini--on': settingsOpen }"
            :aria-expanded="settingsOpen"
            @click="settingsOpen = !settingsOpen"
          >
            设置 {{ settingsOpen ? "▴" : "▾" }}
          </button>
        </div>
      </div>

      <!-- 设置区（B5-17）：误差棒 / 两联图 / 列设置。
           收起时一行都不占 —— 这三项都是「一次性配置」，不是每次画图都要动。 -->
      <div v-if="settingsOpen" class="figure__settings">
        <!-- 误差棒（B5-9）：它决定「这张表怎么读」——是「每列一个系列」
             还是「每行多次重复」，属于数据语义，与配色/字号不是一类。 -->
        <div class="figure__errorbar">
          <label class="figure__errorbar-row">
            <span class="figure__errorbar-label">误差棒</span>
            <el-select
              :model-value="errorBar"
              size="small"
              class="figure__errorbar-select"
              aria-label="误差棒类型"
              @update:model-value="emit('set-error-bar', $event as ErrorBarKind)"
            >
              <el-option
                v-for="(label, key) in ERROR_BAR_LABELS"
                :key="key"
                :label="label"
                :value="key"
              />
            </el-select>
          </label>
          <p class="figure__errorbar-hint">
            {{ errorBarHint }}
          </p>
        </div>

        <!-- 两联图（B5-15）：图型不支持（饼/雷达）时整块不显示 ——
             一个永远灰着的开关只会让人猜。 -->
        <div v-if="twoPanelSupported" class="figure__errorbar">
          <label class="figure__errorbar-row">
            <span class="figure__errorbar-label">两联图</span>
            <el-switch
              :model-value="twoPanel"
              size="small"
              :disabled="valueColumnCount < 2"
              aria-label="两联图开关"
              @update:model-value="emit('set-two-panel', Boolean($event))"
            />
          </label>
          <p class="figure__errorbar-hint">{{ twoPanelHint }}</p>
        </div>

        <div class="figure__settings-head">
          <span class="figure__errorbar-label">列设置</span>
          <!-- 只有合并过才出现：没合并时它是个永远点不动的死按钮 -->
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
        <div class="figure__series">
          <!-- 用 div 而不是 label：里面多了个按钮，label 会把"点按钮"也算成"点这一行" -->
          <div v-for="(item, index) in series" :key="index" class="series-row">
            <el-checkbox v-model="item.show" size="small" @change="emit('commit')" />
            <input
              class="tbl__input"
              type="text"
              :value="item.name"
              maxlength="24"
              :title="item.show ? '该列会出现在上面的数据表里' : '勾上后这一列才出现在数据表里'"
              @input="item.name = ($event.target as HTMLInputElement).value"
              @change="emit('commit')"
            />
            <!-- 列角色（B5-6）：一列到底是「数值」还是「误差」还是「点大小」。
                 旧数据不写就看图型自动推断（`resolveRoles`），所以下拉里有一个
                 空值项代表「自动」。 -->
            <el-select
              :model-value="item.role ?? AUTO_ROLE"
              class="series-role"
              size="small"
              :aria-label="`${item.name || '系列'} 的列角色`"
              @update:model-value="setRole(index, String($event))"
            >
              <el-option label="自动" :value="AUTO_ROLE" />
              <el-option label="数值" value="y" />
              <el-option label="误差" value="yerr" />
              <el-option label="点大小" value="size" />
              <el-option label="权重" value="weight" />
              <el-option label="标签" value="label" />
            </el-select>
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
      </div>
      <!-- 表格容器要 `tabindex="0"` 才能接 paste 事件（div 默认不可聚焦）。
           用户的操作路径是「从 Excel 复制 → 点一下这张表 → Ctrl+V」，
           所以聚焦态要看得出来（见 .figure__table-wrap:focus-visible）。 -->
      <div
        class="figure__table-wrap"
        tabindex="0"
        :title="'点一下这张表，Ctrl+V 可直接粘贴 Excel / WPS 里复制的数据'"
        @paste="onPaste"
      >
        <p class="figure__paste-hint" title="从 Excel / WPS 复制后点这张表，Ctrl+V 粘贴（自动识别表头与分隔符）">
          Ctrl+V 粘贴 Excel 数据
        </p>
        <table class="tbl">
          <thead>
            <tr>
              <th class="tbl__cat">
                {{ isCiKind(kind) ? "变量" : kind === "mapbubble" ? "省份" : "类别" }}
              </th>
              <!-- 表格只渲染**已勾选**的系列（B5-17 顺带修）。
                   之前 6 个系列全渲染：默认 3 个 show=false 也占列，
                   300px 的左栏里 6 × 56px + 类别列 = 400px 起，
                   实测数字被截成「-0.13」且底部出现横向滚动条 ——
                   首屏最该读的那块表格反而是坏的。
                   语义也对得上：勾选 = 这一列参与绘图，不参与就没有填的必要。
                   `index` 必须用**原数组下标**（不是过滤后的序号）：
                   `VALUE_KEYS[index]` 与 `columnLabel(index)` 都按 rawSeries 取。 -->
              <th v-for="colIndex in visibleColumns" :key="colIndex" class="tbl__num">
                {{ columnLabel(colIndex) }}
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
                  :title="row.category"
                  placeholder="如 260"
                  @input="emit('set-category', row, ($event.target as HTMLInputElement).value)"
                  @change="emit('commit')"
                />
              </td>
              <!-- 列数跟**已勾选**的系列走（见 thead 注释），下标用原数组的 -->
              <td v-for="colIndex in visibleColumns" :key="colIndex">
                <input
                  class="tbl__input tbl__input--num"
                  type="number"
                  step="any"
                  :value="cellOf(row, colIndex)"
                  placeholder="—"
                  @input="emit('set-cell', row, VALUE_KEYS[colIndex], ($event.target as HTMLInputElement).value)"
                  @change="emit('commit')"
                />
              </td>
              <td v-if="visibleColumns.length === 0" class="tbl__empty">
                没有勾选任何数值列 —— 在「设置 ▾ → 列设置」里勾上要画的列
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

    </aside>
</template>

<style scoped>
/* 与右栏共用的一小段（`.figure__panel` / 标题行）。scoped 下父组件的样式
   不会作用于子组件元素（子组件没有父的 data-v），所以必须复制一份。 */
/* 误差棒区块：一行下拉 + 一句说明。不做折叠 ——
   它是「怎么读这张表」的开关，藏起来用户就一直在用错模式。 */
.figure__errorbar {
  padding: 4px 0 6px;
  border-bottom: 1px dashed var(--scia-border);
  margin-bottom: 6px;
}

.figure__errorbar-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.figure__errorbar-label {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* 不让 el-select 吃满整行（它默认 width:100%，会把后面的内容挤没） */
.figure__errorbar-select {
  flex: 0 0 128px;
  width: 128px;
}

.figure__errorbar-hint {
  margin: 3px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

/* 粘贴提示：一行小字，压在表格上方。不做成弹窗/引导层 ——
   它是「可以这样用」的提示，不是必须走完的流程。
   `nowrap` 是关键：原来这句话 2 行占 33px，1280 下正好把第 5 行数据挤出去
   （表体可用 157px，需要 210px）；一行之后省下 16px。完整说法在 title 上。 */
.figure__paste-hint {
  margin: 0 0 2px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 聚焦环：告诉用户「这张表现在接键盘了」，粘贴前需要点一下 */
.figure__table-wrap:focus-visible {
  outline: 1px solid var(--scia-primary);
  outline-offset: 2px;
}

/* 角色下拉：固定宽度。不约束的话 el-select 默认 width:100%，
   会把同一行的系列名输入框挤成一条缝（同「EP 输入框吃满整行」那个坑）。 */
.series-role {
  flex: 0 0 78px;
  width: 78px;
}

/* 步骤标题（B5-17）：编号 + 名称 + 右侧提示/工具。
 *
 * 用 01 / 02 而不是「第一步」，是因为左栏窄（300px），两个字的中文
 * 加上编号会换行；而两位数在视觉上就够表达顺序，且不会随时间变长。
 */
.figure__step-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px 4px;
  /* 三个按钮不许换行（B5-17）：按钮文字一旦折行，这一行会从 36px 撑到 52px，
     整个左栏跟着多出一条滚动条。空间不够时宁可控标题省略。 */
  flex-wrap: nowrap;
}

/* 标题可省略，按钮不可压缩 —— 两者抢空间的正确优先级 */
.figure__step-head .figure__panel-title {
  flex: 0 0 auto;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* 带工具按钮的那行（02 数据）：标题必须能让位（2026-12-08）。
 *
 * `.figure__panel-tools` 是 `flex: 0 0 auto` + `margin-left:auto`，
 * 标题是 `flex: 0 0 auto` —— 两个都不许收缩，空间不够时**整行溢出**。
 * 实测 1024×768：左栏 300px 减 padding 与 01/02 编号后只剩 193px，
 * 而「数据（5 行）」67px + 三个按钮 155px = 222px，工具组向右溢出 67px，
 * 压到画布上（截图可见「＋行 / 导入 / 设置」跑出面板边界）。
 *
 * 修法：这一行的标题改成 `flex: 0 1 auto`（可收缩）+ 省略号，
 * 按钮保持不收缩 —— 宁可标题显示「数据（5…」，也不能让按钮被裁。
 * 标题上有 `title` 属性，hover 能看全。 */
.figure__step-head--split .figure__panel-title {
  flex: 0 1 auto;
  min-width: 0;
}

.figure__step-head--split {
  justify-content: flex-start;
  border-top: 1px solid var(--rule-warm);
  /* 不要 margin-top（B5-17）：加上那 4px 后左栏总高 470 > 469，
     1280×800 下整个左栏立刻多出一条 8px 滚动条 —— 它又吃掉 8px 宽度，
     让 02 头行的三个按钮换行，看起来像「布局坏了」，其实是 1px 的连锁反应。 */
  margin-top: 0;
  padding-top: 6px;
}

.figure__step-no {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.6px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

/* 设置区：与数据表之间一条虚线（不是边框盒 —— 它属于同一块「数据」） */
.figure__settings {
  border-bottom: 1px dashed var(--scia-border);
  padding: 6px 12px 8px;
  max-height: 240px;
  overflow-y: auto;
  /* 不被压扁（B5-17）：flex column 里默认 shrink:1，左栏高度不够时这块
     实测被压到 15px —— 只剩一条虚线，用户以为点了没反应。 */
  flex: 0 0 auto;
}

.figure__settings-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 2px 0 4px;
}

.mini--on {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
  background: var(--active-wash);
}

/* `.figure__panel` 的卡片样式刻意**不在这里定义**（B5-17 顺手修）。
 *
 * 父组件 figure-view.css 把它定成「透明 + 右侧一条竖线」——v2 的三栏是三个「面」，
 * 边界交给线，一屏不该出现三个矩形。这里再写一份 `background + border` 会在
 * 组件 chunk 后加载时覆盖掉父样式，于是左栏悄悄变回白卡，而且没有任何报错。
 */

.figure__panel-title {
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  color: var(--scia-text-title);
}

/* 场景模板已收进「导入 ▾」（B5-17），`.scene*` 三条样式随之删除。
   留在文件里不会报错，但下次改样式时会被当成「还在用的类」而保守处理。 */

.figure__panel-hint {
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

/* 三个按钮加 gap 一共要 187px，而 1280 下这一行只剩 ~180px —— 差 7px 就会
   **换行**，把 02 头从 36px 撑到 52px，进而让整个左栏出现滚动条（B5-17）。
   所以 gap 收到 4px、「＋ 行」去掉一个空格：省 12px，两档都不换行。 */
.figure__panel-tools {
  display: flex;
  gap: 4px;
  margin-left: auto;
  flex: 0 0 auto;
}

.mini {
  border: 1px solid var(--scia-border);
  white-space: nowrap;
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
  gap: 2px;
  padding: 4px 12px;
  /* 压扁之后 10 种图型约 225px。上限设 236 是安全阀：
     再高说明字体/边距被改大了，那时宁可让它滚，也不要把数据表挤没。
     （2026-11-17 实测：不设上限、按钮 33px 时数据表只有 76px） */
  max-height: 236px;
  overflow-y: auto;
  /* 不参与收缩（B5-17）：flex 默认 `flex-shrink: 1`，1280 下它被压到 205px，
     最后一行「省域分布」整行藏进块内滚动条里 —— 一眼看不出来少了按钮。
     宁可整栏出一条滚动条，也要保证 10 个图型都在。 */
  flex: 0 0 auto;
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
  gap: 5px;
  margin-bottom: 3px;
}

.kind {
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: var(--r-0, 0);
  /* 3px 上下：按钮 25px 高，仍不低于 24px 的点击下限（WCAG 2.2 AA 2.5.8）。
     4px 时整块 236px，1280×800 下把第 5 行数据挤出可见区。 */
  padding: 3px 2px;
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
  /* 不再自己滚（B5-17）：滚动交给整个左栏（见 figure-view.css 的
     `.figure__panel--data`）。表体自然撑开，5 行就是 5 行，30 行就是 30 行，
     不会出现「表里能滚、外面不能滚」的两层嵌套。
     `tabindex` 与 paste 事件不受影响。 */
  flex: 0 0 auto;
  padding: 0 12px;
  overflow: visible;
}

.tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
  /* fixed + 明确列宽（B5-17）：auto 布局下浏览器按「输入框固有宽度」分配，
     3 个数值列各要 56px，类别列只剩 66px —— 「票据市场统一 × 处理组」
     截成「票据市场」，读的人分不清是哪一组。
     固定布局后把余量全给类别列（实测 66 → 121px），数值列 48px 仍放得下 -0.132。 */
  table-layout: fixed;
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
  width: 48px;
}

.tbl__del {
  width: 18px;
}

.tbl td {
  /* 1px 而不是 2px（B5-17）：1280×800 下左栏 469px，5 行数据差 5px
     放不下，最后一行被裁掉半个字高。每行省 2px 正好够，且 1px 仍有
     足够的视觉分隔（行之间靠输入框自身的浅底区分）。 */
  padding: 1px 2px;
}

.tbl__off {
  color: var(--scia-text-disabled);
  text-decoration: line-through;
}

/* 一列都没勾时占满剩余宽度的提示（B5-17） */
.tbl__empty {
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
  text-align: left;
  padding: 6px 2px;
}

.tbl__input {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid transparent;
  border-radius: var(--r-0, 0);
  /* 横向 padding 4px 而不是 6：固定列宽后数值列只有 48px，
     6px 两边会吃掉 12px，`-0.132` 正好卡在边界上 */
  padding: 4px;
  font-size: 11.5px;
  color: var(--scia-text-title);
  background: var(--scia-hover-fill);
  font-family: inherit;
  outline: none;
  /* 300px 左栏里「票据市场统一 × 处理组」这类长类别名放不下（需要约 150px）。
     用省略号而不是硬切：用户看到「…」知道还有内容、会去 hover，
     硬切则像数据本身就少了半截。title 已挂在 input 上，hover 可读全文。 */
  text-overflow: ellipsis;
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
