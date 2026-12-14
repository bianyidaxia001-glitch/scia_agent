/**
 * 图的「元素级编辑」——改单根柱色、拖图例、撤销重做。
 *
 * ## 为什么要单独一个模块
 *
 * 需求方 11.13：
 *
 * > 「还要加一个，就是**手动修改科研绘图**的这个功能，
 * > 因为**很多这种好的论文的图都是手搓出来**的」
 *
 * 第一层「标注层」已经做完（在图上叠文字/箭头/方框），那是**叠加**。
 * 这一层不同：它改的是**图本身** —— 某根柱子该标红、图例该挪到右边空白处、
 * 改错了要能退回去。这些以前只能回左侧面板改数据或改配置重画整张图。
 *
 * 2026-11-17 补上这一层的最后一项：**系列合并 / 拆分**（把两列数据并成一条，
 * 或退回去）。它改的是数据表，所以快照从「只存叠加层」扩成「存完整编辑态」——
 * 否则合并之后按撤销，颜色回来了、数据没回来，比不能撤销更乱。
 *
 * ## 为什么键是字符串 `"系列-序号"`
 *
 * `barOverrides` 用 `"0-2"` 表示「第 0 个系列的第 2 根柱子」。
 * 用字符串而不是嵌套对象：JSON 序列化后草稿体积更小，
 * 且 Vue 的响应式对 `Record<string, T>` 的增删追踪比嵌套数组稳。
 *
 * 代价是**系列顺序变了键就失效** —— 但系列顺序由 `series` 数组决定，
 * 用户改系列名不会改顺序，可以接受。
 */

/** 单根柱子的颜色覆盖，键是 `"系列下标-数据下标"`。 */
export type BarOverrides = Record<string, string>;

/** 图例的自由位置，单位是相对图的百分比（0—100）。 */
export interface LegendPos {
  left: number;
  top: number;
}

/* ---------------- 系列合并 / 拆分 ---------------- */

/**
 * 数据表的槽位，最多 6 列（B5-5）。见 `types/figure.ts` 里 `ValueKey` 的说明。
 *
 * 保留 `a`–`c` 在前、`d`–`f` 在后：合并/拆分的「相邻列」判断依赖这个顺序
 * （`mergeSeries` 只允许相邻两列合并），改顺序会让旧快照拆错。
 */
export type ValueKey = "a" | "b" | "c" | "d" | "e" | "f";

export const ROW_KEYS: ValueKey[] = ["a", "b", "c", "d", "e", "f"];

/** 只有前三列是必有键；`d`–`f` 在旧草稿里可能不存在。 */
export const BASE_ROW_KEYS: ValueKey[] = ["a", "b", "c"];

/**
 * 读一行里某一列的数值（B5-5）。
 *
 * ## 为什么必须有这一个函数
 *
 * `DataRow` 的 `d/e/f` 是可选的（旧 localStorage 草稿里没有这三个键）。
 * 直接 `row[key]` 得到 `number | null | undefined`，而下游所有计算
 * （合并相加、均值、误差）都只接受 `number | null`。
 * 在 20 处各写一次 `?? null` 迟早漏一处，漏了就是 `NaN` 混进图里 ——
 * **ECharts 遇到 NaN 是静默跳过那个点**，不报错。
 */
export function cellValue(row: RowLike, key: ValueKey): number | null {
  const value = row[key];
  return value === undefined ? null : value;
}

/**
 * 把任意一份（可能是旧的）行数据补齐到 6 列。
 *
 * 用于：从 localStorage 读草稿、撤销快照、从实验记录导入。
 * 补成显式 `null` 而不是留 `undefined`，是为了让「求均值/相加」这类
 * 通用代码不必每处判 undefined。
 */
export function normalizeRow(row: RowLike): RowLike {
  return {
    category: String(row.category ?? ""),
    a: cellValue(row, "a"),
    b: cellValue(row, "b"),
    c: cellValue(row, "c"),
    d: cellValue(row, "d"),
    e: cellValue(row, "e"),
    f: cellValue(row, "f"),
  };
}

/** 一行的数据结构。与 FigureView 的 DataRow 同构，这里不 import 组件里的类型。 */
export interface RowLike {
  category: string;
  a: number | null;
  b: number | null;
  c: number | null;
  /** 第 4–6 列（B5-5）。旧快照没有 → 读取处用 `?? null`。 */
  d?: number | null;
  e?: number | null;
  f?: number | null;
}

export interface SeriesLike {
  name: string;
  show: boolean;
}

/**
 * 一次合并的凭据。**没有它就拆不开** —— 合并会把「A+B」写回 A 列，
 * A 原来的值就没了；所以合并前必须先整份留底。
 */
export interface MergeRecord {
  /** 合并结果落在哪个槽位 */
  target: ValueKey;
  /** 被并入、随后隐藏的槽位 */
  merged: ValueKey;
  /** 合并前的完整数据（拆分时原样放回） */
  previousRows: RowLike[];
  /** 合并前的系列名与显示状态 */
  previousSeries: SeriesLike[];
}

function cloneRow(row: RowLike): RowLike {
  return { category: row.category, a: row.a, b: row.b, c: row.c };
}

function cloneSeries(item: SeriesLike): SeriesLike {
  return { name: item.name, show: item.show };
}

function isNum(value: number | null): boolean {
  return typeof value === "number" && Number.isFinite(value);
}

/**
 * 能不能合并。
 *
 * 四条拒绝理由都必须**说人话**：按钮置灰却不给原因，用户只会反复点。
 * 其中「任一数据点非数值」最容易被忽略 —— 缺一个值就相加，会把 undefined
 * 变成 NaN，整条线断掉，而界面上看不出是哪一行的问题。
 */
export function canMerge(
  rows: RowLike[],
  series: SeriesLike[],
  left: ValueKey,
  right: ValueKey,
): { ok: boolean; reason: string } {
  if (left === right) {
    return { ok: false, reason: "选两个不同的系列" };
  }
  if (rows.length === 0) {
    return { ok: false, reason: "数据表是空的，先加一行" };
  }
  const li = ROW_KEYS.indexOf(left);
  const ri = ROW_KEYS.indexOf(right);
  if (series[li]?.show !== true || series[ri]?.show !== true) {
    return { ok: false, reason: "隐藏的系列不参与合并，先在上方勾选它" };
  }
  const bad = rows.findIndex(
    (row) => !isNum(cellValue(row, left)) || !isNum(cellValue(row, right)),
  );
  if (bad >= 0) {
    return { ok: false, reason: `第 ${bad + 1} 行两列都要有数字，缺值的行不能相加` };
  }
  return { ok: true, reason: "" };
}

/** 合并时把浮点尾巴抹掉：-0.081 + -0.132 会得到 -0.21300000000000002 */
function sumClean(a: number, b: number): number {
  return Math.round((a + b) * 1e6) / 1e6;
}

export type MergeOutcome =
  | { ok: true; rows: RowLike[]; series: SeriesLike[]; record: MergeRecord }
  | { ok: false; reason: string };

/**
 * 合并：逐点相加写回 `left`，`right` 清空并隐藏，名字变成「A + B」。
 *
 * 为什么结果落在 left 而不是新开一列：数据表只有三列，
 * 新开一列会把「列 = 系列」的对应关系打乱，颜色和单柱覆盖的键全部错位。
 */
export function mergeSeries(
  rows: RowLike[],
  series: SeriesLike[],
  left: ValueKey,
  right: ValueKey,
): MergeOutcome {
  const check = canMerge(rows, series, left, right);
  if (!check.ok) {
    return { ok: false, reason: check.reason };
  }

  const li = ROW_KEYS.indexOf(left);
  const ri = ROW_KEYS.indexOf(right);
  const nextRows = rows.map((row) => {
    const next = cloneRow(row);
    // 不抹掉浮点尾巴的话，表格里会显示 -0.21300000000000002
    next[left] = sumClean(row[left] as number, row[right] as number);
    next[right] = null;
    return next;
  });

  const nextSeries = series.map((item, index) => {
    if (index === li) {
      return { name: `${item.name} + ${series[ri].name}`, show: true };
    }
    if (index === ri) {
      return { name: `${item.name}（已并入）`, show: false };
    }
    return cloneSeries(item);
  });

  return {
    ok: true,
    rows: nextRows,
    series: nextSeries,
    record: {
      target: left,
      merged: right,
      previousRows: rows.map(cloneRow),
      previousSeries: series.map(cloneSeries),
    },
  };
}

/** 拆分：把合并前的数据整份放回。多次合并就逐层往回拆。 */
export function splitSeries(record: MergeRecord): { rows: RowLike[]; series: SeriesLike[] } {
  return {
    rows: record.previousRows.map(cloneRow),
    series: record.previousSeries.map(cloneSeries),
  };
}

/** 给提示语用：说清「谁并进了谁」。 */
export function describeMerge(record: MergeRecord, seriesBefore: SeriesLike[]): string {
  const li = ROW_KEYS.indexOf(record.target);
  const ri = ROW_KEYS.indexOf(record.merged);
  const leftName = seriesBefore[li]?.name ?? record.target;
  const rightName = seriesBefore[ri]?.name ?? record.merged;
  return `已把「${rightName}」逐点加进「${leftName}」，右列已清空`;
}

/** 一份可撤销的快照。存的是**完整编辑态**，不只是叠加层。 */
/**
 * 一张图的**完整可撤销状态**。
 *
 * ## 为什么 2026-12-06 把样式与图型也放进来了（B5-16）
 *
 * 原先只存「编辑态」（单柱色、图例位置、数据、合并栈），注释里给的理由是
 * 「用户按 Ctrl+Z 想撤的是手抖点错的那根柱子，不是字号」。实际用起来
 * 这个判断错了两处：
 *
 * 1. **切错图型**：bar → line 之后用户想撤回来，Ctrl+Z 没反应，
 *    只能手动切回去 —— 而「切回去」如果中间还改过数据，就再也回不到原样。
 * 2. **删错标注**：删掉一条箭头标注，撤销栈里根本没有它，
 *    用户只能重新画一遍。
 *
 * 所以现在快照覆盖：编辑态 + 数据 + 样式 + 图型 + 标注。
 *
 * ## 但样式改动必须「拖完才提交」
 *
 * 滑块 `v-model` 每拖 1px 触发一次 input。样式进了快照之后，如果还在
 * input 上提交，拖一次字号会产生 20 条历史，把「刚才那根柱子」挤出去 ——
 * 这正是 B5-16 标题里「拖 100 次滑块只产生 1 条历史」要解决的问题。
 * 界面侧改用 `@change`（Element Plus 的 slider 在松手时触发），
 * 配合 `commitEdit`，一次拖动只记一条。
 */
export interface FigureSnapshot {
  barOverrides: BarOverrides;
  legendFree: LegendPos | null;
  /** 数据表。合并/拆分改的就是它，所以必须进快照，否则撤销撤不回来。 */
  rows: RowLike[];
  series: SeriesLike[];
  /** 合并栈：拆分靠它逐层还原 */
  merges: MergeRecord[];
  /** 图型（B5-16）。切错图型要能撤回来 */
  kind: string;
  /** 样式（B5-16）。整数与字符串为主，直接浅拷贝 */
  style: FigureStyleSnapshot;
  /** 标注（B5-16）。删错一条要能撤回 */
  annotations: AnnotationSnapshot[];
}

/**
 * 会进历史的那部分样式。
 *
 * 只收「改了能看出来」的项：标题/轴名/字号/线宽/配色/图例开关/网格/平滑/面积/比例。
 * **不收** `exportWidthMm` / `exportDpi` —— 它们是导出参数，不是图的样式；
 * 也不收 `errorBar`，理由见 `FigureView` 里那个 ref 的注释。
 */
export interface FigureStyleSnapshot {
  title: string;
  subtitle: string;
  titleSize: number;
  axisFontSize: number;
  xName: string;
  yName: string;
  paletteIndex: number;
  legendPos: string;
  showLabel: boolean;
  showGridX: boolean;
  showGridY: boolean;
  barWidth: number;
  lineWidth: number;
  smooth: boolean;
  area: boolean;
  ratio: string;
}

/** 标注的快照形态。只要值，不要 dom 引用。 */
export interface AnnotationSnapshot {
  id: string;
  kind: string;
  [key: string]: unknown;
}

/** 历史栈上限。50 步对画图来说足够，再大只是浪费内存。 */
export const HISTORY_LIMIT = 50;

/** 生成单柱覆盖的键。 */
export function barKey(seriesIndex: number, dataIndex: number): string {
  return `${seriesIndex}-${dataIndex}`;
}

/** 反解键，用于判断「这根柱子是不是被覆盖过」。解析失败返回 null。 */
export function parseBarKey(key: string): { series: number; data: number } | null {
  const m = /^(\d+)-(\d+)$/.exec(key);
  if (m === null) {
    return null;
  }
  return { series: Number(m[1]), data: Number(m[2]) };
}

/**
 * 图例位置的四角吸附。
 *
 * 拖动时不做自由浮点，而是吸附到九宫格（左上/上/右上/左/中/右/左下/下/右下）。
 * 理由：论文图里图例放「随便一个位置」几乎不会出现，都是靠边；
 * 自由浮点会让用户拖出压住数据的尴尬位置，还得再调。
 * 吸附后视觉更整齐，也省掉了「拖偏了 3px」的强迫症。
 */
export const LEGEND_SNAP: { key: string; label: string; left: number; top: number }[] = [
  { key: "lt", label: "左上", left: 4, top: 2 },
  { key: "ct", label: "中上", left: 50, top: 2 },
  { key: "rt", label: "右上", left: 96, top: 2 },
  { key: "lc", label: "左中", left: 4, top: 50 },
  { key: "cc", label: "正中", left: 50, top: 50 },
  { key: "rc", label: "右中", left: 96, top: 50 },
  { key: "lb", label: "左下", left: 4, top: 96 },
  { key: "cb", label: "中下", left: 50, top: 96 },
  { key: "rb", label: "右下", left: 96, top: 96 },
];

/**
 * 把任意百分比坐标吸附到最近的九宫格位置。
 *
 * 用欧氏距离，但 x 轴加权：图的宽高比通常是 16:9，
 * 横向移动 10% 的实际像素只有纵向的约一半，不加权会让「上/下」比「左/右」更容易吸附。
 */
export function snapLegend(left: number, top: number): { left: number; top: number } {
  let best = LEGEND_SNAP[0];
  let bestDist = Infinity;
  for (const slot of LEGEND_SNAP) {
    const dx = (slot.left - left) * 0.55; // 横向加权，见上
    const dy = slot.top - top;
    const dist = dx * dx + dy * dy;
    if (dist < bestDist) {
      bestDist = dist;
      best = slot;
    }
  }
  return { left: best.left, top: best.top };
}

/**
 * 历史栈。用「快照数组 + 游标」而不是「操作记录 + 反向操作」。
 *
 * 快照只有两个字段，一份几十字节；而反向操作要为每种编辑各写一套 undo，
 * 单柱色和图例的撤销逻辑还不一样，容易写漏。
 * 快照的方式虽然「土」，但**永远不会因为漏写某个反向操作而撤销错**。
 */
export class EditHistory {
  private stack: FigureSnapshot[] = [];
  private cursor = -1;

  constructor(private readonly limit: number = HISTORY_LIMIT) {}

  /** 当前快照。空栈时返回 null。 */
  get current(): FigureSnapshot | null {
    return this.cursor >= 0 ? this.stack[this.cursor] : null;
  }

  get canUndo(): boolean {
    return this.cursor > 0;
  }

  get canRedo(): boolean {
    return this.cursor >= 0 && this.cursor < this.stack.length - 1;
  }

  get size(): number {
    return this.stack.length;
  }

  /**
   * 记录一步。
   *
   * **会砍掉当前游标之后的所有记录**（即重做链）—— 这是编辑器历史栈的标准行为：
   * 撤销两步后再做新操作，原来的「重做」就没意义了。
   */
  push(snapshot: FigureSnapshot): void {
    // 内容没变就不记：否则拖图例时每移动一像素都进一条，栈瞬间爆掉
    const currentSnapshot = this.current;
    if (currentSnapshot !== null && sameSnapshot(currentSnapshot, snapshot)) {
      return;
    }
    this.stack = this.stack.slice(0, this.cursor + 1);
    this.stack.push(cloneSnapshot(snapshot));
    if (this.stack.length > this.limit) {
      this.stack.shift();
    }
    this.cursor = this.stack.length - 1;
  }

  undo(): FigureSnapshot | null {
    if (!this.canUndo) {
      return null;
    }
    this.cursor -= 1;
    return cloneSnapshot(this.stack[this.cursor]);
  }

  redo(): FigureSnapshot | null {
    if (!this.canRedo) {
      return null;
    }
    this.cursor += 1;
    return cloneSnapshot(this.stack[this.cursor]);
  }

  /** 换文献或重置时清空。 */
  clear(): void {
    this.stack = [];
    this.cursor = -1;
  }

  /** 用新起点重建（读草稿、点重置时用），清掉旧历史。 */
  reset(snapshot: FigureSnapshot): void {
    this.stack = [cloneSnapshot(snapshot)];
    this.cursor = 0;
  }
}

/** 深拷贝一份快照。层级固定，手写比 structuredClone 便宜。 */
export function cloneSnapshot(snapshot: FigureSnapshot): FigureSnapshot {
  return {
    barOverrides: { ...snapshot.barOverrides },
    legendFree: snapshot.legendFree === null ? null : { ...snapshot.legendFree },
    rows: snapshot.rows.map(cloneRow),
    series: snapshot.series.map(cloneSeries),
    merges: snapshot.merges.map((record) => ({
      target: record.target,
      merged: record.merged,
      previousRows: record.previousRows.map(cloneRow),
      previousSeries: record.previousSeries.map(cloneSeries),
    })),
    kind: snapshot.kind,
    style: { ...snapshot.style },
    // 标注都是纯数据（数字/字符串），展开拷贝足够
    annotations: snapshot.annotations.map((item) => ({ ...item })),
  };
}

/**
 * 把快照序列化成**键有序**的字符串。
 *
 * 为什么要排序：`JSON.stringify({a:1,b:2})` 与 `JSON.stringify({b:2,a:1})`
 * 结果不同，但两份快照在语义上是同一个状态。
 * 直接用 stringify 比较会让「只是键插入顺序不同」被当成「编辑了」，
 * 历史栈里多出一条无意义的记录，撤销时用户会觉得「点了一次没动静」。
 * 这条是测试抓出来的（`键顺序不同但内容相同也算 true`）。
 */
function canonical(snapshot: FigureSnapshot): string {
  const keys = Object.keys(snapshot.barOverrides).sort();
  const overrides = keys.map((k) => `${k}=${snapshot.barOverrides[k]}`).join(",");
  const legend =
    snapshot.legendFree === null ? "null" : `${snapshot.legendFree.left},${snapshot.legendFree.top}`;
  // 数据与合并栈也要参与比较：合并改了数据却不进比较的话，
  // 「合并」这一步在历史栈里会被判成"没变化"而记不下来。
  const data = JSON.stringify({
    rows: snapshot.rows,
    series: snapshot.series,
    merges: snapshot.merges.length,
  });
  /* 图型、样式、标注也必须参与比较（B5-16）。
   *
   * 漏掉的后果很具体：只切图型（bar→line）时这一步被判成「没变化」，
   * 历史栈里记不下来 → 用户按 Ctrl+Z 什么都没发生，而代码看起来完全正常。
   * 同样的坑在「只改字号」「只删标注」上各存在一次。 */
  const look = JSON.stringify({
    kind: snapshot.kind,
    style: snapshot.style,
    annotations: snapshot.annotations,
  });
  return `${overrides}|${legend}|${data}|${look}`;
}

/** 两份快照是否内容相同。用于「没变化就不记历史」。 */
export function sameSnapshot(a: FigureSnapshot, b: FigureSnapshot): boolean {
  return canonical(a) === canonical(b);
}
