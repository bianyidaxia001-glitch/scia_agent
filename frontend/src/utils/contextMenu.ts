/**
 * 右键菜单的摆位算术（B3-3）。
 *
 * 抽成纯函数的理由：这段只有 20 行，但**错了不报错** —— 菜单会渲染，
 * 只是有一部分在窗口外。用浏览器量像素能发现，但每改一次都要起一次浏览器；
 * 而它的输入输出全是数字，单测能覆盖全部边界（贴边、翻转、窗口极小）。
 */

export interface Point {
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

/**
 * 算出菜单的左上角坐标。
 *
 * ## 为什么是「翻转」而不是「平移」
 *
 * 平移（推到窗口内）会让菜单离光标很远，用户得转头去找。
 * 翻转保持「菜单在光标的某一侧」这个相对关系，只是换了一侧。
 *
 * ## 为什么两个轴独立判断
 *
 * 右下角同时越界是常见情形（表格最后一行、最右列右键）。
 * 用一个总开关（任一越界就整体翻转）会把只在右侧越界的情况也往上翻，
 * 而上方其实很空 —— 菜单会莫名其妙跑到光标上方。
 *
 * ## `margin` 是给窗口边缘留的呼吸
 *
 * 贴到 0 会让菜单边框与窗口边缘重合，看起来像被切掉一条。
 */
export function placeMenu(
  at: Point,
  size: Size,
  viewport: Size,
  margin = 8,
): { left: number; top: number } {
  let left = at.x;
  let top = at.y;

  if (left + size.width + margin > viewport.width) {
    left = at.x - size.width;
  }
  if (top + size.height + margin > viewport.height) {
    top = at.y - size.height;
  }

  // 翻转后仍可能越界（窗口比菜单还小、或光标本来就贴着左/上边）
  left = Math.max(margin, Math.min(left, viewport.width - size.width - margin));
  top = Math.max(margin, Math.min(top, viewport.height - size.height - margin));

  // 上面那两行在「窗口比菜单小」时会把下界压到 margin 以下，负负得正反而更糟；
  // 所以最后再兜一次：不许出现负数（负坐标 = 整个菜单在屏幕外，比越界更糟）
  return { left: Math.max(0, left), top: Math.max(0, top) };
}
