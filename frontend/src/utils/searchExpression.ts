/**
 * 检索式构建器的纯逻辑（B3-20）。
 *
 * ## 为什么这份逻辑要抽出来
 *
 * 界面上是「几行下拉框 + 输入框」，看起来没什么可错的，但有三处会静默出错：
 *
 * 1. **字段与操作符要联动**：年份只能用 `> / ≥ / < / ≤ / =`，
 *    文本字段只能用「含 / 等于」。选错了后端会 422，但用户不知道为什么 ——
 *    界面上应该根本不给选。
 * 2. **空条件不能发出去**：发给源等于「不过滤」，返回一堆无关结果，
 *    而日志里看不出原因。按钮要禁用，并且说明缺哪一行。
 * 3. **预览必须与实际发出的同源**：照抄一份拼接逻辑，改了条件预览不跟着变，
 *    用户会按错的预览去判断「为什么搜不到」。
 */

/** 可检索字段（与后端 `expression.Field` 一一对应）。 */
export type ExprField = "all" | "title" | "abstract" | "author" | "venue" | "year";

/** 操作符（与后端 `expression.Op` 一一对应）。 */
export type ExprOp = "contains" | "equals" | "eq" | "gt" | "gte" | "lt" | "lte";

export const EXPR_FIELDS: { value: ExprField; label: string }[] = [
  { value: "all", label: "全文" },
  { value: "title", label: "标题" },
  { value: "abstract", label: "摘要" },
  { value: "author", label: "作者" },
  { value: "venue", label: "期刊" },
  { value: "year", label: "年份" },
];

const TEXT_OPS: { value: ExprOp; label: string }[] = [
  { value: "contains", label: "含" },
  { value: "equals", label: "等于" },
];

const YEAR_OPS: { value: ExprOp; label: string }[] = [
  { value: "eq", label: "=" },
  { value: "gt", label: ">" },
  { value: "gte", label: "≥" },
  { value: "lt", label: "<" },
  { value: "lte", label: "≤" },
];

export const FIELD_LABELS: Record<string, string> = Object.fromEntries(
  EXPR_FIELDS.map((item) => [item.value, item.label]),
);

export const OP_LABELS: Record<string, string> = Object.fromEntries(
  [...TEXT_OPS, ...YEAR_OPS].map((item) => [item.value, item.label]),
);

/** 该字段可用的操作符。年份与文本的集合不相交（后端会 422）。 */
export function opsOf(field: ExprField): { value: ExprOp; label: string }[] {
  return field === "year" ? YEAR_OPS : TEXT_OPS;
}

/** 界面里的一行条件。`value` 保持字符串：年份也是字符串，提交前再转。 */
export interface ExprRow {
  /** 本地唯一键。不用数组下标 —— 删中间一行时下标会挪，输入框会串内容 */
  key: number;
  field: ExprField;
  op: ExprOp;
  value: string;
}

let seq = 0;
function nextKey(): number {
  seq += 1;
  return seq;
}

/** 新建一行。默认「标题 含 空」——最常用的组合，少一次下拉选择。 */
export function newRow(field: ExprField = "title", op: ExprOp = "contains"): ExprRow {
  return { key: nextKey(), field, op, value: "" };
}

/**
 * 换字段时把操作符纠到合法值。
 *
 * 不做这一步的话，「标题 含」切成「年份」后 op 还是 `contains`，
 * 提交必被 422 —— 而用户刚点的只是下拉框，看不出哪里错了。
 */
export function withField(row: ExprRow, field: ExprField): ExprRow {
  const allowed = opsOf(field).map((item) => item.value);
  return { ...row, field, op: allowed.includes(row.op) ? row.op : allowed[0] };
}

/** 某一行是否可用（值为非空）。 */
export function rowReady(row: ExprRow): boolean {
  return row.value.trim() !== "";
}

/** 从关键词组的关键词预填：每个词一行「标题 含」。
 *
 *  预填是为了「我有一条关键词组，想在同一批词上换字段试试」这个高频动作；
 *  空着让人从零敲起，反而把构建器变成负担。
 */
export function rowsFromKeywords(keywords: string[], limit = 4): ExprRow[] {
  const cleaned = keywords.map((item) => item.trim()).filter(Boolean).slice(0, limit);
  if (cleaned.length === 0) return [newRow()];
  return cleaned.map((word) => ({ ...newRow(), value: word }));
}

/** 提交给后端的条件体（与 `RunRequest.conditions` 一致）。 */
export interface ExprConditionPayload {
  field: ExprField;
  op: ExprOp;
  value: string | number;
}

/**
 * 组装请求体。**空行直接丢掉**（不是报错）：用户可能留了一行没用完就点检索，
 * 那一行没有语义，丢掉比拦住他更好 —— 但「全空」要拦住（`buildConditions` 返回空数组，
 * 调用方据此禁用按钮）。
 */
export function buildConditions(rows: ExprRow[]): ExprConditionPayload[] {
  return rows
    .filter(rowReady)
    .map((row) => ({
      field: row.field,
      op: row.op,
      // 年份转成数字：后端要 int，传字符串虽然也能转，但错误提示会变成
      // 「年份必须是整数」而用户填的明明是 2020（少一个空格就会这样）
      value: row.field === "year" ? Number(row.value.trim()) : row.value.trim(),
    }));
}

/**
 * 人可读的预览：`标题 含 "选区熔化" AND 年份 > 2020`。
 *
 * 与后端 `ConditionSet.describe()` 同格式 —— 两处不一样时，
 * 用户对着预览判断「为什么搜不到」，而实际发出去的是另一套条件。
 */
export function describeRows(rows: ExprRow[], joiner: "AND" | "OR"): string {
  const parts = rows.filter(rowReady).map((row) => {
    const name = FIELD_LABELS[row.field] ?? row.field;
    const op = OP_LABELS[row.op] ?? row.op;
    return row.field === "year" ? `${name} ${op} ${row.value.trim()}` : `${name} ${op} "${row.value.trim()}"`;
  });
  return parts.join(` ${joiner} `);
}

/**
 * 为什么现在不能检索（给按钮的禁用理由）。空串表示可以检索。
 *
 * 返回具体原因而不是布尔值：只说「不能点」，用户会反复点。
 */
export function blockReason(rows: ExprRow[]): string {
  const ready = rows.filter(rowReady);
  if (ready.length === 0) {
    return rows.length === 0 ? "先加一个条件" : "至少填一条条件";
  }
  const badYear = ready.find((row) => row.field === "year" && !isValidYear(row.value.trim()));
  if (badYear !== undefined) {
    return `年份要填四位数字（当前「${badYear.value.trim()}」）`;
  }
  return "";
}

function isValidYear(text: string): boolean {
  if (!/^\d{4}$/.test(text)) return false;
  const year = Number(text);
  const max = new Date().getFullYear() + 2;
  return year >= 1900 && year <= max;
}

/* ---------------------------------------------------------------------------
 * 条件组（B7-6）：`(A AND B) OR (C AND D)`
 * ---------------------------------------------------------------------------
 *
 * ## 为什么在 util 里做而不是只在组件里
 *
 * 「预览文案」必须与后端 `ConditionSet.describe()` 逐字同形。放在组件里写，
 * 两处格式会各自漂移；而用户正是**对着预览判断「为什么搜不到」**的。
 */

/** 一组条件。组内用 `joiner` 连接。 */
export interface ExprGroup {
  /** 本地唯一键，同 `ExprRow.key` 的理由 */
  key: number;
  rows: ExprRow[];
  joiner: "AND" | "OR";
}

/** 提交给后端的一组（与 `ExpressionGroupIn` 一致）。 */
export interface ExprGroupPayload {
  conditions: ExprConditionPayload[];
  joiner: "AND" | "OR";
}

export function newGroup(rows?: ExprRow[]): ExprGroup {
  seq += 1;
  return { key: seq, rows: rows && rows.length > 0 ? rows : [newRow()], joiner: "AND" };
}

/**
 * 组装两层的请求体。
 *
 * **空组整组丢掉**（与单层丢空行同口径）：用户可能点了「＋ 组」但没填，
 * 那一组没有语义。丢掉之后如果一组都不剩，返回空数组，调用方据此禁用按钮。
 */
export function buildGroups(groups: ExprGroup[]): ExprGroupPayload[] {
  return groups
    .map((group) => ({
      conditions: buildConditions(group.rows),
      joiner: group.joiner,
    }))
    .filter((group) => group.conditions.length > 0);
}

/**
 * 两层的预览：`(标题 含 "A" AND 年份 > 2020) OR (摘要 含 "B")`。
 *
 * 每组都加括号，哪怕只有一条 —— 不加的话 `A OR B AND C` 读不出是
 * `A OR (B AND C)` 还是 `(A OR B) AND C`，而这两种检索结果完全不同。
 */
export function describeGroups(groups: ExprGroup[], outerJoiner: "AND" | "OR"): string {
  const parts = groups
    .map((group) => {
      const body = describeRows(group.rows, group.joiner);
      return body === "" ? "" : `(${body})`;
    })
    .filter(Boolean);
  return parts.join(` ${outerJoiner} `);
}

/**
 * 两层为什么不能提交。空串表示可以。
 *
 * ## 为什么空组不算「不能提交」
 *
 * 与 `buildGroups` 一致：空组会被丢掉。但**全空**要拦住 ——
 * 一组都没填时提交等于让后端报 422，不如在这里说清楚。
 */
export function blockGroups(groups: ExprGroup[], outerJoiner: "AND" | "OR"): string {
  if (outerJoiner !== "AND" && outerJoiner !== "OR") return "组之间的连接方式不对";
  const filled = buildGroups(groups);
  if (filled.length === 0) return "至少填一组条件";
  // 逐组查年份：只查第一组会漏掉后面组里的错误年份
  for (let index = 0; index < groups.length; index += 1) {
    const reason = blockReason(groups[index].rows);
    if (reason !== "" && buildConditions(groups[index].rows).length > 0) {
      return `第 ${index + 1} 组：${reason}`;
    }
  }
  return "";
}
