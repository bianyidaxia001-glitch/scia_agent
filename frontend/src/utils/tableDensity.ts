/**
 * 表格密度：按**容器实际宽度**决定列的组合方式。
 *
 * ## 为什么不能再用 window.innerWidth
 *
 * 原来的判据是 `window.innerWidth < 1360`，它隐含了一个假设：
 * 「表格宽度 ≈ 窗口宽度 − 固定外壳」。这个假设在 2026-12-02 加了左轴之后失效 ——
 * 1440 的窗口里，轴吃掉 236 + 44 间距，表格只剩 870，
 * 而 8 列的固定/最小宽合计 948，最右的「可见范围」被 fixed 的操作列压成「可见范」。
 * 窗口没变，容器窄了 280px，判据却看不出来。
 *
 * ## 为什么是纯函数
 *
 * 阈值是「几列并排放得下」的算术结果，跟 DOM 无关：
 *   - 8 列合计 948 → 容器 ≥ 950 才展开「来源 / 可见范围」两列
 *   - 1180 以下取消 fixed 操作列（否则它会盖住中间列）
 * 抽成纯函数后可以单测，不必起浏览器量像素。
 *
 * ## 2026-12-19（M1-2 三栏）新增 dense
 *
 * 右详情成为第三栏后，中栏只剩 ~540（1440）/ ~430（1280）——
 * 连「紧凑档」的 882px 都放不下。dense 档只留 选择框 / 标题 / 年份 / 操作 四列：
 * 期刊、标签、来源、可见范围在右栏详情里**全都看得到**，不必挤在列表里。
 * 阈值取 760（与取消 fixed 同一档）：< 760 时四列合计 ~372 才装得下。
 */

/** 展开双列所需的最小容器宽度。948 是 8 列 min-width 之和，留 2px 余量。 */
export const DUAL_COLUMN_MIN = 950;

/** 低于此宽度取消「操作」列的 fixed（否则浮层会盖住中间列）。 */
export const UNFIX_ACTION_BELOW = 760;

/**
 * 低于此宽度进入 dense：只留 选择框 / 标题 / 年份 / 操作。
 * 与 UNFIX_ACTION_BELOW 同值是有意的：两者都是「这表已经放不下 8 列」的同一道线。
 */
export const DENSE_COLUMN_BELOW = 760;

export interface TableDensity {
  /** 窄：取消操作列 fixed，允许整表横向滚动 */
  narrow: boolean;
  /** 紧：来源与可见范围合成一列双行 */
  compact: boolean;
  /** 极紧（M1-2 三栏）：只留 选择 / 标题 / 年份 / 操作，其余列在右栏详情里看 */
  dense: boolean;
}

export function densityOf(containerWidth: number): TableDensity {
  // 0 是「还没量到」的初值，按最紧处理，避免先渲染宽版再抖一下
  if (!Number.isFinite(containerWidth) || containerWidth <= 0) {
    return { narrow: true, compact: true, dense: true };
  }
  return {
    narrow: containerWidth < UNFIX_ACTION_BELOW,
    compact: containerWidth < DUAL_COLUMN_MIN,
    dense: containerWidth < DENSE_COLUMN_BELOW,
  };
}
