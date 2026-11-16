/**
 * 图的「元素级编辑」——改单根柱色、拖图例、撤销重做。
 *
 * ## 为什么要单独一个模块
 *
 * 学长 11.13：
 *
 * > 「还要加一个，就是**手动修改科研绘图**的这个功能，
 * > 因为**很多这种好的论文的图都是手搓出来**的」
 *
 * 第一层「标注层」已经做完（在图上叠文字/箭头/方框），那是**叠加**。
 * 这一层不同：它改的是**图本身** —— 某根柱子该标红、图例该挪到右边空白处、
 * 改错了要能退回去。这些以前只能回左侧面板改数据或改配置重画整张图。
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

/** 一份可撤销的快照。只存「编辑态」，不存派生数据。 */
export interface FigureSnapshot {
  barOverrides: BarOverrides;
  legendFree: LegendPos | null;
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

/** 深拷贝一份快照。只两层，手写比 structuredClone 便宜。 */
export function cloneSnapshot(snapshot: FigureSnapshot): FigureSnapshot {
  return {
    barOverrides: { ...snapshot.barOverrides },
    legendFree: snapshot.legendFree === null ? null : { ...snapshot.legendFree },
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
  return `${overrides}|${legend}`;
}

/** 两份快照是否内容相同。用于「没变化就不记历史」。 */
export function sameSnapshot(a: FigureSnapshot, b: FigureSnapshot): boolean {
  return canonical(a) === canonical(b);
}
