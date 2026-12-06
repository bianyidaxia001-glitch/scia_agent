/**
 * 颜色主题的取用规则（B5-18）。
 *
 * 「三处颜色合并成一个主题」的实现只有两件事：
 *
 * 1. **一处定义**：`constants/figure.ts` 的 `THEMES`（数据色 + 记号色成对定义）；
 * 2. **取用统一**：所有要颜色的地方都从 `theme` 拿，不再各自 import 一份色板。
 *
 * 这个文件负责第 2 步 —— 把「`paletteIndex` 是个数字」这件历史事实，
 * 翻译成「当前主题是什么」，并给出越界兜底。
 *
 * ## 为什么需要兜底
 *
 * `paletteIndex` 存在 localStorage 草稿里。旧版本存的索引可能指向一个后来被
 * 删掉的主题（或者 `THEMES` 顺序被误改），这时 `THEMES[i]` 是 `undefined` ——
 * 直接读 `.series` 会抛「cannot read series of undefined」，报错位置在渲染期，
 * 信息指向不到「草稿里的索引过期了」。所以统一走 `themeByIndex`。
 */
import { THEMES } from "@/constants/figure";
import type { FigureTheme } from "@/types/figure";

/** 索引 → 主题。越界（负数、小数、超出长度）一律回落到第一套。 */
export function themeByIndex(index: number): FigureTheme {
  if (!Number.isInteger(index) || index < 0 || index >= THEMES.length) return THEMES[0];
  return THEMES[index];
}

/** 索引 → 数据色。`useFigureOption` 这类只要颜色的地方用。 */
export function seriesColorsOf(index: number): string[] {
  return themeByIndex(index).series;
}

/** 索引 → 记号色（标注 / 强调可选的色）。 */
export function annotationColorsOf(index: number): { name: string; value: string }[] {
  return themeByIndex(index).annotation;
}

/**
 * 某个颜色是否属于当前主题（记号色或数据色）。
 *
 * ## 用途：换主题后「正在用的标注色」要不要跟着换
 *
 * 用户选了「红」在画标注，然后切到「色盲安全」——那套里没有红。
 * 这时若继续用红，画出来的标注是**上一个主题**的颜色，图就成了半套新半套旧。
 *
 * 判据放这里而不是在组件里写 `colors.includes()`，因为「属于主题」将来可能要放宽
 * （比如允许色值大小写不同、允许 `rgb()` 写法）。一处定义，改的时候不会漏。
 *
 * ## 已经画上去的标注**不**改色
 *
 * 那是用户的记号，主题变了也不该悄悄改他的图 —— 只处理「下一步要用的颜色」。
 */
export function isColorInTheme(index: number, color: string): boolean {
  const theme = themeByIndex(index);
  const target = String(color ?? "").toLowerCase();
  if (target === "") return false;
  if (theme.series.some((item) => item.toLowerCase() === target)) return true;
  return theme.annotation.some((item) => item.value.toLowerCase() === target);
}

/**
 * 换主题后，给「当前要用的颜色」找一个同主题的替代。
 *
 * 规则：
 * - 原色还在新主题里 → 原样返回（用户的选择不该被打断）；
 * - 不在 → 返回新主题的第一个记号色。
 *
 * **总是返回一个属于当前主题的颜色**，调用方不必再判一次。
 */
export function pickAnnotationColor(index: number, current: string): string {
  if (isColorInTheme(index, current)) return current;
  const theme = themeByIndex(index);
  return theme.annotation[0]?.value ?? theme.series[0] ?? "#1d2129";
}
