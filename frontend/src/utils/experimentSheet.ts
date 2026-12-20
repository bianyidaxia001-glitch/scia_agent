/**
 * 实验记录「Excel 式表格」的纯逻辑（V4-1，2026-12-20）。
 *
 * ## 为什么抽出来
 *
 * 表格视图要做四件「错了不报错、只是数据悄悄变了或没变」的事：
 *
 * 1. **列怎么来**：一行 = 一条实验记录；列 = 标题 / 状态 / 所有记录的条件键（并集）/
 *    所有记录的指标名（并集），按首次出现的顺序排 —— 与 Excel 里「把所有列摊开」一致。
 * 2. **格里显示什么**：条件值可能是对象（`JSON.stringify` 后显示）；指标是「数值 + 单位」；
 *    某条记录没有这一格 → 显示 `—`（空串，由 UI 兜底），**不能显示 0**。
 * 3. **改一格发什么 PATCH**：只发改动的字段 —— 标题改 `title`、状态改 `status`、
 *    条件改整个 `conditions`（浅合并、清空 = 删键）、指标改整个 `metrics`（清空 = 删掉该指标、
 *    没这项就追加一项，新增项 unit 为 null）。值没变 → 不发请求（noop）。
 * 4. **列宽**：拖过记 localStorage（与矩阵页 `scia_matrix_col_widths` 同一套思路：
 *    坏数据一律忽略、夹在 [min, max]）。
 *
 * 页面只管「什么时候调 / 调完怎么显示」，规则全在这里，单测钉住。
 */

import type {
  ExperimentPayload,
  ExperimentRecord,
  ExperimentStatus,
  MetricItem,
} from "@/api/experiments";
import { STATUS_META, statusBadge } from "@/utils/experiment";

export type SheetColumnKind = "title" | "status" | "condition" | "metric";

export interface SheetColumn {
  /** 稳定键：`title` / `status` / `cond:<名字>` / `metric:<名字>`。列宽按它记。 */
  key: string;
  /** 表头文字（条件键 / 指标名原样）。 */
  label: string;
  kind: SheetColumnKind;
  /** kind 为 condition / metric 时是字段名（条件键 / 指标名）。 */
  field?: string;
}

/**
 * 一行记录摊成哪些列：标题 → 状态 → 条件（并集、首次出现序）→ 指标（并集、首次出现序）。
 *
 * 并集而不是取第一条的键：不同记录的条件可以不一样（材料实验 vs 金融 DID），
 * 只看第一条会把其余记录的列藏掉，等于看不见数据。
 */
export function buildSheetColumns(records: ReadonlyArray<ExperimentRecord>): SheetColumn[] {
  const columns: SheetColumn[] = [
    { key: "title", label: "标题", kind: "title" },
    { key: "status", label: "状态", kind: "status" },
  ];
  const condSeen = new Set<string>();
  const metricSeen = new Set<string>();
  const condCols: SheetColumn[] = [];
  const metricCols: SheetColumn[] = [];

  for (const record of records) {
    for (const name of Object.keys(record.conditions ?? {})) {
      if (!condSeen.has(name)) {
        condSeen.add(name);
        condCols.push({ key: `cond:${name}`, label: name, kind: "condition", field: name });
      }
    }
    for (const item of record.metrics ?? []) {
      const name = (item.name ?? "").trim();
      if (name !== "" && !metricSeen.has(name)) {
        metricSeen.add(name);
        metricCols.push({ key: `metric:${name}`, label: name, kind: "metric", field: name });
      }
    }
  }
  return [...columns, ...condCols, ...metricCols];
}

/** 把任意值变成格子里显示的字符串（对象 → JSON；null/undefined → 空串）。 */
function conditionText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}

/** 这条记录里「名字 = name」的指标（同名多条时取第一条 —— 与对比页取法一致）。 */
export function metricOf(record: ExperimentRecord, name: string): MetricItem | null {
  return (record.metrics ?? []).find((m) => (m.name ?? "").trim() === name) ?? null;
}

/**
 * 单元格的显示文本（不编辑时）：
 * - 标题 → 记录标题；状态 → 中文名（「已完成」不是 finished）；
 * - 条件 → 值（对象转 JSON 字符串）；没有 → `""`（UI 显示 `—`）；
 * - 指标 → 「99.2 %」（单位为空则只有数值）；没有 → `""`。
 */
export function cellDisplay(record: ExperimentRecord, col: SheetColumn): string {
  switch (col.kind) {
    case "title":
      return record.title ?? "";
    case "status":
      return statusBadge(record.status).label;
    case "condition":
      return conditionText((record.conditions ?? {})[col.field ?? ""]);
    case "metric": {
      const m = metricOf(record, col.field ?? "");
      if (m === null) return "";
      const value = m.value === null || m.value === undefined ? "" : String(m.value);
      const unit = (m.unit ?? "").trim();
      if (value === "") return unit;
      return unit ? `${value} ${unit}` : value;
    }
  }
}

/**
 * 进入编辑时输入框里放的**原始值**（不带单位、不带中文状态名）。
 *
 * 指标格显示「99.2 %」，但编辑时要给「99.2」—— 把单位也塞进输入框，
 * 用户改完变成「99.5 %」再解析，数值就成字符串了。
 */
export function cellEditText(record: ExperimentRecord, col: SheetColumn): string {
  switch (col.kind) {
    case "title":
      return record.title ?? "";
    case "status":
      return record.status;
    case "condition":
      return conditionText((record.conditions ?? {})[col.field ?? ""]);
    case "metric": {
      const m = metricOf(record, col.field ?? "");
      return m === null || m.value === null || m.value === undefined ? "" : String(m.value);
    }
  }
}

/**
 * 把输入文本转成指标值：能转数字就转数字，转不了保留原文（与表单保存同一口径）。
 *
 * - `1,180` / `1，180`（千分位，中文 Excel 常见）→ 1180；
 * - `99.2±0.3` 这类保留原文（去掉 ±0.3 是有损的，后端也会跳过非数值）；
 * - 空串 → 空串（由调用方决定「空」的含义）。
 */
export function toMetricValue(raw: string): number | string {
  const t = raw.trim();
  if (t === "") {
    return "";
  }
  const direct = Number(t);
  if (Number.isFinite(direct)) return direct;

  const withoutThousands = t.replace(/[,，](?=\d{3}\b)/g, "");
  if (withoutThousands !== t) {
    const parsed = Number(withoutThousands);
    if (Number.isFinite(parsed)) return parsed;
  }
  return t;
}

/** 一次单元格编辑的结果。`payload` 缺省 = 没变（不发请求）。 */
export interface CellEditResult {
  ok: boolean;
  /** 给人看的一句话（错误原因 / 保存成功提示）。 */
  message?: string;
  payload?: Partial<ExperimentPayload>;
}

/**
 * 把「在某一格输入了 raw」翻成要发给后端的 PATCH。
 *
 * | 列 | 改了什么 | PATCH | 清空（raw 为空白）|
 * |---|---|---|---|
 * | 标题 | title | `{title}` | 不允许（`ok:false`） |
 * | 状态 | status | `{status}` | 不合法（`ok:false`） |
 * | 条件 | conditions[键] | `{conditions}`（保留其它键） | 删掉这个键 |
 * | 指标 | metrics[i].value | `{metrics}`（保留 unit/sd/n） | 删掉这个指标（同名全删） |
 *
 * 指标值按 `toMetricValue` 转数字；某条记录没有这个指标 → 追加一项（unit 为 null）。
 * **值没变一律 `ok:true` 且不带 payload**（调用方据此跳过请求）。
 */
export function cellEdit(record: ExperimentRecord, col: SheetColumn, raw: string): CellEditResult {
  const text = raw.trim();

  if (col.kind === "title") {
    if (text === "") return { ok: false, message: "标题不能为空" };
    if (text === (record.title ?? "")) return { ok: true };
    return { ok: true, payload: { title: text }, message: "已保存标题" };
  }

  if (col.kind === "status") {
    const valid = STATUS_META.some((s) => s.value === text);
    if (!valid) return { ok: false, message: "不认识的状态值" };
    if (text === record.status) return { ok: true };
    return {
      ok: true,
      payload: { status: text as ExperimentStatus },
      message: `已改为「${statusBadge(text).label}」`,
    };
  }

  if (col.kind === "condition") {
    const key = col.field ?? "";
    const conditions: Record<string, unknown> = { ...(record.conditions ?? {}) };
    const before = conditionText(conditions[key]);
    if (text === before) return { ok: true };
    if (text === "") {
      delete conditions[key];
      return { ok: true, payload: { conditions }, message: `已清除条件「${key}」` };
    }
    conditions[key] = text;
    return { ok: true, payload: { conditions }, message: `已保存「${key}」` };
  }

  // metric
  const name = col.field ?? "";
  const current = metricOf(record, name);
  const before = current === null || current.value === null || current.value === undefined
    ? ""
    : String(current.value);
  if (text === before) return { ok: true };

  const list = record.metrics ?? [];
  if (text === "") {
    if (current === null) return { ok: true };
    return {
      ok: true,
      payload: { metrics: list.filter((m) => (m.name ?? "").trim() !== name) },
      message: `已清除指标「${name}」`,
    };
  }
  const value = toMetricValue(text);
  // 原地改值：**保持这一项在 metrics 里的位置**（改一下顺序就变了，用户会以为指标被重排）。
  // 同名多条只改第一条（`metricOf` 取第一条，与显示口径一致）；没有这一项才追加到末尾。
  let replaced = false;
  const next = list.map((m) => {
    if (replaced || (m.name ?? "").trim() !== name) return m;
    replaced = true;
    return { ...m, value };
  });
  if (!replaced) next.push({ name, value, unit: null });
  return {
    ok: true,
    payload: { metrics: next },
    message: `已保存「${name}」`,
  };
}

/* ---------------- 列宽（拖表头右缘 + 记住） ---------------- */

/** 默认列宽（px）：标题宽、状态窄；条件 120 / 指标 108。 */
export const SHEET_COL_DEFAULTS: Readonly<Record<SheetColumnKind, number>> = {
  title: 240,
  status: 92,
  condition: 120,
  metric: 108,
};

export const SHEET_MIN_COL = 56;
export const SHEET_MAX_COL = 560;

/** 列宽夹在 [min, max]（NaN 回退到 min）。 */
export function clampSheetWidth(width: number): number {
  if (Number.isNaN(width)) return SHEET_MIN_COL;
  return Math.min(SHEET_MAX_COL, Math.max(SHEET_MIN_COL, Math.round(width)));
}

/** 某列的默认宽度（按列类型）。 */
export function defaultSheetWidth(col: SheetColumn): number {
  return SHEET_COL_DEFAULTS[col.kind];
}

/** 某列当前宽度：拖过的取拖过的（再夹一遍），否则默认。 */
export function sheetColumnWidth(
  widths: Readonly<Record<string, number>>,
  col: SheetColumn,
): number {
  const saved = widths[col.key];
  if (typeof saved === "number" && Number.isFinite(saved)) return clampSheetWidth(saved);
  return defaultSheetWidth(col);
}

/** 读回 localStorage 的列宽表：坏数据一律忽略（不抛错），逐条夹取。 */
export function parseSheetWidths(raw: string | null | undefined): Record<string, number> {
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
    out[key] = clampSheetWidth(value);
  }
  return out;
}

/** 列宽表 → JSON（写 localStorage）。 */
export function serializeSheetWidths(widths: Readonly<Record<string, number>>): string {
  const out: Record<string, number> = {};
  for (const [key, value] of Object.entries(widths)) {
    if (typeof value === "number" && Number.isFinite(value)) out[key] = clampSheetWidth(value);
  }
  return JSON.stringify(out);
}

/** 表格总宽 = 各列宽之和（inline 写到 table 上）。 */
export function sheetTableWidth(
  widths: Readonly<Record<string, number>>,
  columns: ReadonlyArray<SheetColumn>,
): number {
  return columns.reduce((sum, col) => sum + sheetColumnWidth(widths, col), 0);
}
