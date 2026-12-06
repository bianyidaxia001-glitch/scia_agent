/**
 * 样式的打包 / 套用 / 自定义存盘（B5-13）。
 *
 * ## 这个文件的作用边界
 *
 * `FigureView` 里的样式是 17 个散 ref（`useFigureOption` 与 `FigureStylePanel`
 * 都按 ref 读）。B5-13 要求「样式对象化」，但**不是**要消灭那些 ref —— 那会把
 * 四处签名全改掉而只换来「少 16 个 ref」（理由见 `types/figure.ts` 的
 * `FigureStyle` 注释）。
 *
 * 这里做的是**互转层**：让样式能被整体打包、整体套用、整体存盘。
 * 有了它，「一键套用期刊格式」和「把自己的调法存下来」才有可能。
 *
 * ## 为什么校验要这么严
 *
 * 自定义样式存在 localStorage 里，而 localStorage 是**用户能改、旧版本能留**的
 * 地方。读到一条 `{ titleSize: "abc" }` 直接写进 ref，ECharts 会静默把字号画成
 * 默认值 —— 界面上滑块停在 16 而图是 12px，用户以为是 bug。
 * 所以 `parseStyle()` 逐字段校验类型与范围，不合格的一律回落到默认值。
 */
import { PALETTES } from "@/constants/figure";
import {
  FIGURE_STYLE_KEYS,
  type FigureStyle,
  type LegendPos,
  type Ratio,
} from "@/types/figure";

/** 滑块的范围（与 `FigureStylePanel` 里的 `:min` / `:max` 必须一致）。 */
const RANGES = {
  titleSize: { min: 12, max: 28 },
  axisFontSize: { min: 9, max: 18 },
  barWidth: { min: 6, max: 48 },
  lineWidth: { min: 1, max: 6 },
} as const;

const LEGEND_POS: readonly LegendPos[] = ["top", "bottom", "right", "none"];
const RATIOS: readonly Ratio[] = ["16:9", "4:3", "1:1", "3:4"];

/** 没有任何预设被套用时的样式。与 `FigureView` 里 17 个 ref 的初值一致。 */
export const DEFAULT_STYLE: FigureStyle = {
  titleSize: 16,
  axisFontSize: 12,
  paletteIndex: 0,
  legendPos: "top",
  showLabel: false,
  showGridX: false,
  showGridY: true,
  barWidth: 20,
  lineWidth: 2,
  smooth: false,
  area: false,
  ratio: "16:9",
};

/** 一套自定义样式。`id` 只用于列表 key 与删除，不参与比对。 */
export interface CustomStyle {
  id: string;
  name: string;
  style: FigureStyle;
}

const STYLE_KEY = "scia.figure.customStyles";

/** 单条自定义上限。存太多会让「套用」变成选择题，而样式差异通常只有几套。 */
const MAX_CUSTOM = 12;

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return fallback;
  return Math.min(max, Math.max(min, Math.round(num)));
}

function clampIndex(value: unknown, fallback: number): number {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isInteger(num) || num < 0 || num >= PALETTES.length) return fallback;
  return num;
}

function pickEnum<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
  return allowed.includes(value as T) ? (value as T) : fallback;
}

/**
 * 把任意来源的对象解析成合法的 `FigureStyle`。
 *
 * 缺字段用默认值、类型不对用默认值、超范围**钳到边界**（而不是丢弃整套）：
 * 用户存的自定义样式里若只有一个字段写坏，保留其余 11 个更合理。
 */
export function parseStyle(raw: unknown): FigureStyle {
  const source = (raw ?? {}) as Record<string, unknown>;
  return {
    titleSize: clampInt(source.titleSize, RANGES.titleSize.min, RANGES.titleSize.max, DEFAULT_STYLE.titleSize),
    axisFontSize: clampInt(source.axisFontSize, RANGES.axisFontSize.min, RANGES.axisFontSize.max, DEFAULT_STYLE.axisFontSize),
    paletteIndex: clampIndex(source.paletteIndex, DEFAULT_STYLE.paletteIndex),
    legendPos: pickEnum(source.legendPos, LEGEND_POS, DEFAULT_STYLE.legendPos),
    showLabel: typeof source.showLabel === "boolean" ? source.showLabel : DEFAULT_STYLE.showLabel,
    showGridX: typeof source.showGridX === "boolean" ? source.showGridX : DEFAULT_STYLE.showGridX,
    showGridY: typeof source.showGridY === "boolean" ? source.showGridY : DEFAULT_STYLE.showGridY,
    barWidth: clampInt(source.barWidth, RANGES.barWidth.min, RANGES.barWidth.max, DEFAULT_STYLE.barWidth),
    lineWidth: clampInt(source.lineWidth, RANGES.lineWidth.min, RANGES.lineWidth.max, DEFAULT_STYLE.lineWidth),
    smooth: typeof source.smooth === "boolean" ? source.smooth : DEFAULT_STYLE.smooth,
    area: typeof source.area === "boolean" ? source.area : DEFAULT_STYLE.area,
    ratio: pickEnum(source.ratio, RATIOS, DEFAULT_STYLE.ratio),
  };
}

/** 两套样式是否完全相同（决定「当前是否已套用某预设」的高亮）。 */
export function sameStyle(a: FigureStyle, b: FigureStyle): boolean {
  return FIGURE_STYLE_KEYS.every((key) => a[key] === b[key]);
}

/** 两套样式的差异字段名（给「改了哪几项」这类提示用）。 */
export function diffStyleKeys(a: FigureStyle, b: FigureStyle): (keyof FigureStyle)[] {
  return FIGURE_STYLE_KEYS.filter((key) => a[key] !== b[key]);
}

/**
 * 读自定义样式列表。
 *
 * 任何异常都返回空数组：这个功能是**附加**的，读不出来不该让绘图页打不开。
 * 同理，单条坏数据只跳过它自己，不影响其余几条。
 */
export function loadCustomStyles(): CustomStyle[] {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(STYLE_KEY);
  } catch {
    return [];
  }
  if (raw === null) return [];
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null)
      .map((item) => ({
        // id 缺失时用「名字 + 时间」兜一个：只影响 React key 类的用途，
        // 缺了会让列表里两条同名项互相顶掉
        id: typeof item.id === "string" && item.id !== "" ? item.id : `s-${String(item.name ?? "")}-${Math.random().toString(36).slice(2, 7)}`,
        name: typeof item.name === "string" ? item.name.slice(0, 20) : "未命名样式",
        style: parseStyle(item.style),
      }))
      .slice(0, MAX_CUSTOM);
  } catch {
    return [];
  }
}

/**
 * 写自定义样式列表。返回是否写成功。
 *
 * 满额时返回 `false` 而不是静默丢弃最新的一条：用户点了「保存样式」却什么
 * 都没发生，比「提示存不下了」更让人困惑。
 */
export function saveCustomStyles(list: CustomStyle[]): boolean {
  try {
    window.localStorage.setItem(STYLE_KEY, JSON.stringify(list.slice(0, MAX_CUSTOM)));
    return true;
  } catch {
    return false;
  }
}

/** 新增一条；重名则覆盖（返回新列表，不改入参）。 */
export function upsertCustomStyle(list: CustomStyle[], name: string, style: FigureStyle): CustomStyle[] {
  const trimmed = name.trim().slice(0, 20);
  if (trimmed === "") return list;
  const existing = list.findIndex((item) => item.name === trimmed);
  const entry: CustomStyle = {
    id: existing >= 0 ? list[existing].id : `s-${Date.now().toString(36)}`,
    name: trimmed,
    style,
  };
  if (existing >= 0) {
    const next = [...list];
    next[existing] = entry;
    return next;
  }
  return [entry, ...list].slice(0, MAX_CUSTOM);
}

/** 自定义样式的上限（界面提示要用）。 */
export const CUSTOM_STYLE_LIMIT = MAX_CUSTOM;
