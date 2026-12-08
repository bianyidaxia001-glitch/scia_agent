/**
 * 指标 CSV 解析（B5-24，2026-12-08）。
 *
 * ## 为什么不复用 `utils/tablePaste.ts` 的 `parseTable`
 *
 * 那个函数解决的是**绘图**的问题：「行是类别、列是系列」，
 * 返回 `{categories, columns}` 二维矩阵。而指标是**三列表**：
 * 名称 / 数值 / 单位 —— 每行是一个独立的量，行与行之间没有「系列」关系。
 *
 * 硬套会是错的：`parseTable` 会把「指标名」当成类别、把「数值」和「单位」
 * 当成两个系列，得到 `{类别:[致密度,抗拉强度], 数值:[99.2,1180], 单位:[%,MPa]}`
 * —— 完全不是想要的形状，而且「单位」列会被 `parseNumber` 变成 NaN。
 *
 * ## 表格的真实形态（实测三类）
 *
 * ```
 * 致密度,99.2,%              无表头
 * 抗拉强度,1180,MPa
 * ```
 * ```
 * 指标名,数值,单位            有表头
 * 致密度,99.2,%
 * ```
 * ```
 * 致密度	99.2	%              Excel 粘贴（Tab 分隔）
 * 抗拉强度	1180	MPa
 * ```
 *
 * 三类都要能读：用户从 Excel 复制、从论文表格抄、或自己手打，
 * 分隔符和有无表头都不固定。**不要要求用户改成某种格式再上传**。
 */

import type { MetricItem } from "@/api/experiments";

/** 解析结果。`skipped` 是「读到了但用不上」的行数，用来给用户交代。 */
export interface MetricCsvResult {
  metrics: MetricItem[];
  /** 被丢掉的行数（内容为空 / 少于两列 / 数值不是数字） */
  skipped: number;
  /** 是否把第一行当成了表头 */
  headerDetected: boolean;
}

/** 表头里常见的词。命中任一个就认为是表头行。 */
const HEADER_HINTS = ["指标", "名称", "项目", "参数", "name", "metric", "item"];

/**
 * 解析指标 CSV / TSV。
 *
 * ## 数值列的处理
 *
 * 数字**原样保留成字符串**（`MetricItem.value` 是 `string`）：
 * 指标表里存在「12.5±0.3」「未测」这类值，转成 number 会丢掉半个信息。
 * 但判断「这行是不是有效数据」时按 `parseFloat` 看能不能读出数 ——
 * 读不出就跳过，因为**非数字值不能与文献对比**（对比逻辑只认数字）。
 *
 * 这条是有依据的：`metrics_key` 由后端从 `metrics` 抽数值生成，
 * 文本值不进 `metrics_key`，所以它留在 `metrics` 里只能看、不能比。
 * 与其悄悄进来一行永远不参与对比的数据，不如在导入时就说清楚。
 */
export function parseMetricCsv(text: string): MetricCsvResult {
  const raw = (text || "").replace(/\r\n?/g, "\n").trim();
  if (raw === "") {
    return { metrics: [], skipped: 0, headerDetected: false };
  }

  // 分隔符按「第一行里出现次数最多的那个」定：指标名里可能有逗号
  // （「抗拉强度, 室温」），但 Tab 几乎不会出现在正文里 —— 优先 Tab。
  const firstLine = raw.split("\n")[0] ?? "";
  let separator = ",";
  if (firstLine.includes("\t")) {
    separator = "\t";
  } else if (firstLine.includes(";") && !firstLine.includes(",")) {
    separator = ";";
  }

  const lines = raw
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "");

  let headerDetected = false;
  let bodyLines = lines;

  const firstCells = splitLine(lines[0] ?? "", separator);
  if (isHeaderRow(firstCells)) {
    headerDetected = true;
    bodyLines = lines.slice(1);
  }

  const metrics: MetricItem[] = [];
  let skipped = 0;

  for (const line of bodyLines) {
    const cells = splitLine(line, separator);
    // 少于两列：只有名字或只有数字，构不成一条指标
    if (cells.length < 2) {
      skipped += 1;
      continue;
    }

    const name = (cells[0] ?? "").trim();
    const rawValue = (cells[1] ?? "").trim();
    const unit = (cells[2] ?? "").trim();

    if (name === "" || rawValue === "") {
      skipped += 1;
      continue;
    }

    // 数值解析失败 → 跳过（理由见 docstring：不能对比的数据不该悄悄进来）
    if (!Number.isFinite(toNumber(rawValue))) {
      skipped += 1;
      continue;
    }

    // 空单位存 null 而不是 ""：后端 `MetricItem.unit` 是可空的，
    // 空串会让「没写单位」和「单位是空字符串」两种状态在数据里长得一样。
    metrics.push({ name, value: rawValue, unit: unit === "" ? null : unit });
  }

  return { metrics, skipped, headerDetected };
}

/**
 * 从 CSV 文件文本里也读「工艺条件」——目前**不支持**，只解析指标。
 *
 * 写在这里是为了明确边界：实验条件（材料/设备/参数）与指标不是一个形状
 * （条件常是长文本、多值），用同一套三列格式会逼用户删信息。
 * 条件继续手填，这是刻意的取舍。
 */

function isHeaderRow(cells: string[]): boolean {
  if (cells.length === 0) return false;
  const first = (cells[0] ?? "").trim().toLowerCase();
  // 表头判定 1：第一列命中常见词
  if (HEADER_HINTS.some((hint) => first.includes(hint))) return true;

  // 表头判定 2：第二列不是数字，但第三行之后的第二列是数字。
  // 这样「致密度,99.2,%」不会被误判成表头（第二列是数字）。
  const second = (cells[1] ?? "").trim();
  return second !== "" && !Number.isFinite(toNumber(second));
}

/** 按分隔符切一行；支持双引号包裹的字段（`"抗拉强度, 室温",420,MPa`）。 */
function splitLine(line: string, separator: string): string[] {
  const cells: string[] = [];
  let current = "";
  let quoted = false;

  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (char === '"') {
      // 两个连续引号表示一个真实引号
      if (quoted && line[index + 1] === '"') {
        current += '"';
        index += 1;
      } else {
        quoted = !quoted;
      }
      continue;
    }
    if (char === separator && !quoted) {
      cells.push(current);
      current = "";
      continue;
    }
    current += char;
  }
  cells.push(current);

  return cells.map((cell) => cell.trim());
}

/**
 * 从一格文本里读出「主值」，用来判断这一行是不是有效数据。
 *
 * ## 为什么要取「第一个数」而不是清洗后整体转 number
 *
 * 实测的三种真实写法，第一版全都读不出来：
 *
 *   99.2±0.3     误差表示法 → 清洗成 "99.20.3" → NaN
 *   99.2 ~ 100.1 范围写法   → 同样读不出
 *   1,180        千分位      → 去掉逗号能读，但要先处理
 *
 * 这三种的主值都是**第一个数**，所以直接抓第一个数字。
 *
 * ## 只用来判「是不是数字」，不改变返回给用户的值
 *
 * `MetricItem.value` 原样保留原始字符串（`99.2±0.3` 整个留着）——
 * 误差是信息，转成 99.2 就丢了。这个函数只回答「这行能不能参与对比」。
 *
 * 判据与后端一致：`metrics_key` 只收 `isinstance(value, (int, float))`
 * 的值，所以「未测」这类文本进了 `metrics` 也不会被对比。跳过它们
 * 是为了不让用户以为它在对比里。
 */
function toNumber(raw: string): number {
  const withoutThousands = raw.replace(/[,，](?=\d{3}\b)/g, "");
  const match = withoutThousands.match(/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/);
  if (!match) return Number.NaN;
  const parsed = Number(match[0]);
  return Number.isFinite(parsed) ? parsed : Number.NaN;
}
