/**
 * PDF 阅读器的缩放 / 翻页算术（B3-13）。
 *
 * ## 为什么这些要单独抽出来
 *
 * 它们全是「错了不报错、只有真用才看出」的那一类：
 *
 * 1. **缩放要按档位跳**，不是 `scale * 1.1` —— 那样点三次就变成 96%、133%、172%，
 *    显示成「96%」这种数字，用户没法回到「100%」；
 * 2. **页码输入要挡掉 `0` / `999` / `3.5` / `abc`**，不挡的话直接跳到不存在的页，
 *    pdf.js 抛异常、页面变成一块空白；
 * 3. **当前是第几页要按「页顶 ≤ 滚动位置」算**，不是按「哪页占得多」——
 *    否则滚到两页交界处数字会来回跳。
 */

/** 缩放上下限：再小看不清，再大只是把同一页糊成几屏。 */
export const ZOOM_MIN = 0.5;
export const ZOOM_MAX = 3;

/**
 * 缩放档位。
 *
 * 用固定的几档而不是连续缩放：用户要的是「回到 100%」「放大一点」，
 * 而不是「142%」。连续缩放还有个副作用 —— 每一帧都重排，
 * 300 页的滚动条会在拖动的瞬间抖。
 */
export const ZOOM_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3] as const;

/** 夹到 `[ZOOM_MIN, ZOOM_MAX]`。 */
export function clampZoom(value: number): number {
  if (!Number.isFinite(value) || value <= 0) {
    return 1;
  }
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, value));
}

/**
 * 按档位上下跳。
 *
 * `current` 可能**不在档位上**（「适应宽度」算出 1.13），所以不能按索引加减：
 * 先找严格大于（或小于）当前值的最近一档，找不到就夹到边界。
 */
export function stepZoom(current: number, direction: 1 | -1): number {
  const value = clampZoom(current);
  if (direction === 1) {
    const next = ZOOM_STEPS.find((step) => step > value + 1e-6);
    return next ?? ZOOM_MAX;
  }
  const prev = [...ZOOM_STEPS].reverse().find((step) => step < value - 1e-6);
  return prev ?? ZOOM_MIN;
}

/**
 * 解析页码输入。返回 `null` 表示「这个输入不成立，别跳」。
 *
 * 挡掉的形态：空串、`abc`、`3.5`、`0`、负数、`> total`。
 * 允许：前后空格、`007`（→ 7）、`300`（当 total ≥ 300）。
 *
 * 为什么 `3.5` 不四舍五入成 4：用户看着输入框里是「3.5」却跳到了第 4 页，
 * 会以为页码对不上。宁可不动，让他改。
 */
export function parsePageInput(raw: string, total: number): number | null {
  const text = raw.trim();
  if (text === "") {
    return null;
  }
  if (!/^\d+$/.test(text)) {
    return null;
  }
  const page = Number(text);
  if (!Number.isSafeInteger(page) || page < 1 || page > total) {
    return null;
  }
  return page;
}

/**
 * 当前滚动位置对应第几页（1 起）。
 *
 * `tops` 是每页**相对滚动容器**的顶部偏移（第 0 项是第 1 页）。
 * 判据是「页顶 ≤ 滚动位置 + 2px」，取满足条件的最后一个。
 *
 * `+2` 是给亚像素留的余量：容器 padding 与边框会让第一页的 `offsetTop`
 * 比 `scrollTop=0` 大 1~2px，不补这一点，刚打开时永远显示第 0 页（被夹成 1，看着对，
 * 但往下滚一像素就跳）。
 */
export function pageFromScroll(tops: number[], scrollTop: number): number {
  if (tops.length === 0) {
    return 1;
  }
  const target = scrollTop + 2;
  let page = 1;
  for (let index = 0; index < tops.length; index += 1) {
    if (tops[index] <= target) {
      page = index + 1;
    } else {
      break;
    }
  }
  return page;
}

/**
 * 「适应宽度」的缩放值。
 *
 * `gutter` 是左右留白之和（页面两侧各 12px 就是 24）。
 * `pageWidth` 是 PDF 在 scale=1 时的宽度（pt ≈ px）。
 *
 * 除零保护不是防御性写法：容器在 `v-if` 分支里首次挂载时 `clientWidth` 可能是 0
 * （父容器还在布局），除出来是 `Infinity`，canvas 会按 Infinity 建尺寸然后抛异常。
 */
export function fitScale(containerWidth: number, pageWidth: number, gutter = 24): number {
  if (containerWidth <= 0 || pageWidth <= 0) {
    return 1;
  }
  return clampZoom((containerWidth - gutter) / pageWidth);
}

/** 缩放显示成 `125%`。 */
export function formatPercent(scale: number): string {
  return `${Math.round(clampZoom(scale) * 100)}%`;
}
