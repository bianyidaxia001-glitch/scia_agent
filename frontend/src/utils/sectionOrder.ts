/**
 * 章节重排的纯逻辑（B2）。
 *
 * 拖拽的 DOM 事件处理留在组件里，但「拖到哪个位置 → 新顺序是什么」
 * 是纯函数：它有三种边界（拖到自己身上、拖过参考文献、索引越界），
 * 写在事件回调里永远测不到。
 */

export interface MoveOutcome {
  ids: string[];
  /** 顺序**真的**变了才为 true。原样放回不算一次操作，不该发请求。 */
  changed: boolean;
}

/**
 * 把 `fromIndex` 的元素插到 `insertAt` 这个**插入位**上。
 *
 * `insertAt` 用的是「插入位」语义（0..n），不是「目标下标」：
 * 拖到第 1 行**下半部分**时，`insertAt` 是 1 而不是 0。
 * 用目标下标的话，「插到自己后面一位」会变成原地不动，而用户
 * 明明看到指示线画在了下一行。
 *
 * `lockedLastId`：固定在末尾的元素（参考文献）。它自己不可移动，
 * 任何插入位都被夹到它之前 —— 与其让用户拖完收到 422 再回弹，
 * 不如让指示线根本画不过去。
 */
export function moveSection(
  ids: readonly string[],
  fromIndex: number,
  insertAt: number,
  lockedLastId?: string | null,
): MoveOutcome {
  const list = [...ids];
  const unchanged = (): MoveOutcome => ({ ids: list, changed: false });

  if (!Number.isInteger(fromIndex) || fromIndex < 0 || fromIndex >= list.length) {
    return unchanged();
  }

  const lockedIndex =
    lockedLastId == null ? -1 : list.indexOf(String(lockedLastId));

  // 固定的那一项自己不能被拖
  if (lockedIndex >= 0 && fromIndex === lockedIndex) return unchanged();

  let target = Number.isFinite(insertAt) ? Math.trunc(insertAt) : list.length;
  target = Math.max(0, Math.min(list.length, target));

  // 插入位不能越过固定项的起点
  if (lockedIndex >= 0 && target > lockedIndex) target = lockedIndex;

  const [moved] = list.splice(fromIndex, 1);
  // 移除后，原插入位在 fromIndex 之后的都要左移一格
  const shifted = target > fromIndex ? target - 1 : target;
  list.splice(shifted, 0, moved);

  const changed = list.some((id, index) => id !== ids[index]);
  return { ids: list, changed };
}

/**
 * 由「鼠标在行的上半/下半」推出插入位。
 *
 * 单独抽出来是因为它是拖拽手感的核心：判错时表现为
 * 「明明拖到下一行上半部分，却插到了上一行后面」，
 * 而那种错只会被用户当成「这功能不太准」，不会有人来报 bug。
 */
export function insertIndexFromPointer(
  rowIndex: number,
  pointerY: number,
  rowTop: number,
  rowHeight: number,
): number {
  if (!Number.isFinite(rowHeight) || rowHeight <= 0) return rowIndex;
  const inLowerHalf = pointerY - rowTop > rowHeight / 2;
  return inLowerHalf ? rowIndex + 1 : rowIndex;
}
