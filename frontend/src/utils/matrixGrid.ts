/**
 * 文献矩阵网格（W2-4，2026-12-20，Excel 式）。
 *
 * ## 为什么走格逻辑抽出来
 *
 * 「按 Tab 跳下一格 / 按 Enter 跳下一行」听起来简单，但边界情况全是「看起来对、
 * 其实错了一格」的那种：行尾要换到下一行行首、最后一行再按 Enter 不能跳回第一行、
 * 没有摘要的行整行不可编辑要跳过、只有一个可编辑格时 Tab 不能原地打转。
 * 这些错了界面不会报错，只会「按了没反应」或「跳错格」。所以用纯函数 + 单测钉住。
 *
 * ## 约定
 *
 * - 坐标 `(row, col)`：`row` 是 `detail.rows` 的下标，`col` 是 `detail.dimensions` 的下标
 *   （只有 5 个内容列；「文献 / 作者」两列不可编辑，不进网格）。
 * - `editable[row][col]`：这一格是否可编辑（无摘要的行整行 false，与 `isEditable` 同口径）。
 * - Tab → 右（行尾换到下一行行首，最后回到第一格 —— Excel 的「填完一圈」）；
 *   Shift+Tab → 左（反向，同理）；
 *   Enter → 下（**到底停住，不回头** —— 与 Excel 一致：Enter 是「确认并往下」）；
 *   Shift+Enter → 上；
 *   Alt+Enter → 不移动（单元格内换行，由调用方插 `\n`）。
 */

/** 网格坐标（row / col 都是 0 起的下标）。 */
export interface GridCell {
  row: number;
  col: number;
}

export type MoveDirection = "right" | "left" | "down" | "up";

/** 键盘修饰键（只取用得到的四个）。 */
export interface KeyMods {
  shift?: boolean;
  alt?: boolean;
  ctrl?: boolean;
  meta?: boolean;
}

/**
 * 把一次按键翻译成移动方向。
 *
 * 返回 `null` = 这个键不归「走格」管（普通字符、Alt+Enter 的格内换行、带 Ctrl/Meta 的组合键）。
 * 带 Ctrl/Meta 的一律放行 —— 浏览器/系统的快捷键不该被表格截走。
 */
export function resolveGridMove(key: string, mods: KeyMods = {}): MoveDirection | null {
  if (mods.ctrl === true || mods.meta === true) return null;
  if (key === "Tab") return mods.shift === true ? "left" : "right";
  if (key === "Enter") {
    if (mods.alt === true) return null; // 格内换行
    return mods.shift === true ? "up" : "down";
  }
  return null;
}

/** 网格是不是空的（没有行 / 没有列）。 */
function isEmptyGrid(editable: readonly (readonly boolean[])[]): boolean {
  return editable.length === 0 || editable[0].length === 0;
}

/**
 * 从 `from` 沿 `dir` 找**下一个可编辑格**。找不到 → `null`。
 *
 * - 右 / 左：一维扫描（行优先），**到头回头**（Tab 循环）；但不会回到起点自己
 *   （只有一个可编辑格时返回 null —— 「下一格」就是它自己，等于没动）。
 * - 下 / 上：只在同一列里扫，**不回头**（Enter 到底 = 没有下一格，调用方停在这一格）。
 * - 不可编辑的格（无摘要行）一律跳过。
 */
export function nextGridCell(
  editable: readonly (readonly boolean[])[],
  from: GridCell,
  dir: MoveDirection,
): GridCell | null {
  if (isEmptyGrid(editable)) return null;
  const rows = editable.length;
  const cols = editable[0].length;
  if (from.row < 0 || from.row >= rows || from.col < 0 || from.col >= cols) return null;

  const isOpen = (r: number, c: number): boolean => editable[r]?.[c] === true;

  if (dir === "down" || dir === "up") {
    const step = dir === "down" ? 1 : -1;
    for (let r = from.row + step; r >= 0 && r < rows; r += step) {
      if (isOpen(r, from.col)) return { row: r, col: from.col };
    }
    return null;
  }

  // 左 / 右：一维扫一圈（含跨行），跳过自己
  const step = dir === "right" ? 1 : -1;
  const start = from.row * cols + from.col;
  const total = rows * cols;
  for (let i = 1; i < total; i += 1) {
    const idx = (((start + step * i) % total) + total) % total;
    const r = Math.floor(idx / cols);
    const c = idx % cols;
    if (isOpen(r, c)) return { row: r, col: c };
  }
  return null;
}

/* ---------------- 列宽（W2-4：拖列宽 + 记住） ---------------- */

/** 默认列宽（px）。220 + 110 + 5×106 = 860：1440 下表格容器扣掉纵滚动条后约 872，
 *  留 12px 余量 —— 默认宽度下不出现横向滚动条（拖宽某一列后才横向滚，Excel 也是这样）。 */
export const DEFAULT_COL_WIDTHS: Readonly<Record<string, number>> = {
  doc: 220,
  author: 110,
  dim: 106,
};

export const MIN_COL_WIDTH = 72;
export const MAX_COL_WIDTH = 560;

/** 列宽夹在 [min, max]；NaN 回退到 min（±Infinity 照常夹到两端）。 */
export function clampColWidth(
  width: number,
  min: number = MIN_COL_WIDTH,
  max: number = MAX_COL_WIDTH,
): number {
  if (Number.isNaN(width)) return min;
  return Math.min(max, Math.max(min, Math.round(width)));
}

/** 某列的默认宽度：`doc` / `author` 取固定值，`dim:xxx` 取 `dim`。 */
export function defaultColWidth(key: string): number {
  if (key === "doc") return DEFAULT_COL_WIDTHS.doc;
  if (key === "author") return DEFAULT_COL_WIDTHS.author;
  return DEFAULT_COL_WIDTHS.dim;
}

/** 某列当前宽度：用户拖过的取拖过的（再过一遍夹取），否则取默认。 */
export function columnWidth(
  widths: Readonly<Record<string, number>>,
  key: string,
): number {
  const saved = widths[key];
  if (typeof saved === "number" && Number.isFinite(saved)) return clampColWidth(saved);
  return defaultColWidth(key);
}

/**
 * 读回 localStorage 里的列宽表。**坏数据一律忽略**（不抛错）——
 * 这条数据只影响列宽，不值得为它让整页白屏；被篡改的数（负数 / NaN / 字符串）
 * 逐条过滤掉，读不出的键回落到默认宽度。
 */
export function parseColWidths(raw: string | null | undefined): Record<string, number> {
  if (typeof raw !== "string" || raw.trim() === "") return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return {};
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return {};
  const out: Record<string, number> = {};
  for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    out[key] = clampColWidth(value);
  }
  return out;
}

/** 列宽表 → JSON（写 localStorage 用；只存拖过 / 非默认的项，表短一点）。 */
export function serializeColWidths(widths: Readonly<Record<string, number>>): string {
  const out: Record<string, number> = {};
  for (const [key, value] of Object.entries(widths)) {
    if (typeof value === "number" && Number.isFinite(value)) out[key] = clampColWidth(value);
  }
  return JSON.stringify(out);
}
