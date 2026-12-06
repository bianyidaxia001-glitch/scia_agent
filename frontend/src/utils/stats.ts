/**
 * 误差棒的统计计算（B5-9）。
 *
 * ## 为什么这件事必须做对
 *
 * 「误差棒画多长」不是审美问题，是**统计声明**。审稿人看一张柱状图带误差棒，
 * 第一个问的就是「这是 SD 还是 SEM，n 是多少」——答不上来会被退。
 * 而用错最常见的两种：
 *
 * 1. **小样本用 1.96 算 95%CI**。1.96 是标准正态的分位数，只在 n 很大时
 *    近似成立。n=3 时正确的 t 分位数是 **4.303**，差了 2.2 倍 ——
 *    画出来的 CI 只有真实的一半宽，等于宣称「我的估计比实际精确一倍」。
 * 2. **SD 与 SEM 混用**。SEM = SD/√n，n=9 时只有 SD 的三分之一。
 *    把 SEM 标成 SD 会让读者以为数据很集中。
 *
 * 所以四个选项各自写清定义、各自算出正确数字，界面上也把「n」显示出来。
 *
 * ## 为什么不引 jstat
 *
 * 只需要「t 分布双侧 95% 分位数」这一个数。`jstat` 装了 200KB+，且它的
 * 分位数是数值积分算的 —— 结果与查表一致但不可核对。这里用**t 表硬编码 +
 * 区间内线性插值**：df ≤ 30 逐点精确（这是小样本区间，最需要准），
 * 31–120 取相邻表值插值（误差 < 0.5%），>120 用 1.96（此时 t 与正态差 < 0.5%）。
 *
 * 表里的值来自标准 t 分布表（双侧 α=0.05）。测试里对 df=1/3/10/30 逐点断言，
 * 任何时候有人「优化」这段代码，数字对不上就会红。
 */

/** 误差棒类型。界面上的四个选项。 */
export type ErrorBarKind = "none" | "sd" | "sem" | "ci95" | "range";

export const ERROR_BAR_LABELS: Record<ErrorBarKind, string> = {
  none: "不画",
  sd: "标准差 SD",
  sem: "标准误 SEM",
  ci95: "95% 置信区间",
  range: "极差（最小–最大）",
};

/**
 * 误差棒含义的一句话说明。**必须显示在界面上**：
 * 用户选完要能立刻看到「我这张图在声明什么」，而不是靠记忆。
 */
export const ERROR_BAR_HINTS: Record<ErrorBarKind, string> = {
  none: "只画均值",
  sd: "数据本身的离散程度（n−1 自由度）",
  sem: "均值的不确定度 = SD/√n，比 SD 小",
  ci95: "均值的 95% 置信区间，小样本用 t 分位",
  range: "最大减最小，对极端值敏感",
};

/**
 * t 分布双侧 95% 分位数（α=0.05）。
 *
 * 键是自由度 df；值是该 df 下使 `P(|T| > t) = 0.05` 的 t。
 * `df=1` 的 12.706 是最容易记错的一个（常被当成 12.7 或 3.18）。
 */
const T_TABLE: Record<number, number> = {
  1: 12.706,
  2: 4.303,
  3: 3.182,
  4: 2.776,
  5: 2.571,
  6: 2.447,
  7: 2.365,
  8: 2.306,
  9: 2.262,
  10: 2.228,
  11: 2.201,
  12: 2.179,
  13: 2.16,
  14: 2.145,
  15: 2.131,
  16: 2.12,
  17: 2.11,
  18: 2.101,
  19: 2.093,
  20: 2.086,
  21: 2.08,
  22: 2.074,
  23: 2.069,
  24: 2.064,
  25: 2.06,
  26: 2.056,
  27: 2.052,
  28: 2.048,
  29: 2.045,
  30: 2.042,
  40: 2.021,
  50: 2.009,
  60: 2.0,
  80: 1.99,
  100: 1.984,
  120: 1.98,
};

/** 表里出现过的 df，升序 —— 插值时用来找相邻两点。 */
const T_KEYS = Object.keys(T_TABLE)
  .map(Number)
  .sort((left, right) => left - right);

/** 标准正态的双侧 95% 分位数。df 很大时 t 收敛到它。 */
export const Z_95 = 1.96;

/**
 * 取 t 分位数（双侧 95%）。
 *
 * - df ≤ 0 或非整数：按 1 处理（比返回 NaN 更能让图照常画出来）
 * - df ≤ 30：逐点精确
 * - 31–120：相邻表值线性插值
 * - > 120：1.96
 */
export function tQuantile95(df: number): number {
  if (!Number.isFinite(df) || df < 1) return T_TABLE[1];
  if (Number.isInteger(df) && T_TABLE[df] !== undefined) return T_TABLE[df];
  if (df > 120) return Z_95;

  // 找上下两个表点
  let lower = T_KEYS[0];
  let upper = T_KEYS[T_KEYS.length - 1];
  for (const key of T_KEYS) {
    if (key <= df) lower = key;
    if (key >= df) {
      upper = key;
      break;
    }
  }
  if (lower === upper) return T_TABLE[lower];
  const span = upper - lower;
  const ratio = (df - lower) / span;
  return T_TABLE[lower] + (T_TABLE[upper] - T_TABLE[lower]) * ratio;
}

/** 均值。空数组给 `null`（而不是 0 —— 0 会被画成一个真实的数据点）。 */
export function mean(values: readonly number[]): number | null {
  if (values.length === 0) return null;
  return values.reduce((total, value) => total + value, 0) / values.length;
}

/**
 * 样本标准差（除以 n−1，无偏）。
 *
 * ## 为什么不是总体标准差（除以 n）
 *
 * 实验数据几乎都是**样本**。n=3 时两者差 22%（√(3/2)），
 * 而这个差别在图上看得出来。学界惯例是样本 SD，Excel 的 `STDEV.S` 也是它。
 *
 * n < 2 时给 `null`：一个点的「标准差」没有定义，画成 0 会宣称「完全没有波动」。
 */
export function sampleSd(values: readonly number[]): number | null {
  if (values.length < 2) return null;
  const average = mean(values);
  if (average === null) return null;
  const variance =
    values.reduce((total, value) => total + (value - average) ** 2, 0) / (values.length - 1);
  return Math.sqrt(variance);
}

/** 标准误 = SD / √n。 */
export function standardError(values: readonly number[]): number | null {
  const sd = sampleSd(values);
  if (sd === null) return null;
  return sd / Math.sqrt(values.length);
}

/**
 * 95% 置信区间半宽 = t(df=n−1) × SEM。
 *
 * **不是 1.96 × SEM**（见文件头）。n=3 时 3.182 × SEM，用 1.96 会少算 38%。
 */
export function ci95HalfWidth(values: readonly number[]): number | null {
  const sem = standardError(values);
  if (sem === null) return null;
  return tQuantile95(values.length - 1) * sem;
}

/** 极差（最大−最小）。n < 2 时 `null`。 */
export function rangeWidth(values: readonly number[]): number | null {
  if (values.length < 2) return null;
  return Math.max(...values) - Math.min(...values);
}

/** 一次算出一行的「均值 + 四个误差」，供界面同时显示与切换。 */
export interface Summary {
  n: number;
  mean: number | null;
  sd: number | null;
  sem: number | null;
  ci95: number | null;
  range: number | null;
}

export function summarize(values: readonly number[]): Summary {
  return {
    n: values.length,
    mean: mean(values),
    sd: sampleSd(values),
    sem: standardError(values),
    ci95: ci95HalfWidth(values),
    range: rangeWidth(values),
  };
}

/** 按选定的误差类型取「半宽」；`none` 与不可算时 `null`。 */
export function halfWidthFor(kind: ErrorBarKind, values: readonly number[]): number | null {
  switch (kind) {
    case "sd":
      return sampleSd(values);
    case "sem":
      return standardError(values);
    case "ci95":
      return ci95HalfWidth(values);
    case "range":
      // 极差是「半宽」语义下的半个极差：上下各伸出去一半才对称
      {
        const width = rangeWidth(values);
        return width === null ? null : width / 2;
      }
    case "none":
    default:
      return null;
  }
}
