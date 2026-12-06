/**
 * 表格文本解析：从 Excel 粘贴、从 CSV 文件导入（B5-7 / B5-8）。
 *
 * ## 为什么这两件事共用一个解析器
 *
 * Excel 复制出来的就是「制表符分列、换行分行」的纯文本，CSV 是
 * 「逗号分列、换行分行」—— 除了分隔符，其余问题完全一样：
 * 引号包裹、引号里的分隔符、引号里的换行、末尾空行、千分位逗号。
 * 写两套必然在某一处漏掉某个边界，而漏掉的表现是**数据静默错位**
 * （一列的数据跑到另一列），比报错难查得多。
 *
 * ## 三个必须处理的真实情况
 *
 * 1. **Excel 复制带引号**：单元格里有逗号或换行时 Excel 会加双引号，
 *    引号内的 `\t`/`,` 不是分隔符。
 * 2. **中文 Windows 的 CSV 是 GBK**：`FileReader.readAsText` 默认 UTF-8，
 *    直接读会得到乱码。必须先按字节嗅探，GBK 时用 `TextDecoder('gbk')`。
 *    注意 `TextDecoder('gbk')` 在部分环境不支持，要兜底。
 * 3. **首行是表头**：`类别 | 甲 | 乙` 这种。判据是「有非数字单元格」，
 *    但数据列可能是文字（省名、处理组名），所以只把**第一行**、且
 *    **只有第一列**是文字时当表头 —— 更激进会把真实数据吃掉。
 */

/** 一列的数据。`key` 是槽位（a–f），`name` 是表头文字（没有就 `系列 N`）。 */
export interface ParsedColumn {
  name: string;
  values: (number | null)[];
}

export interface ParsedTable {
  /** 首列（类别 / 变量名 / 省份） */
  categories: string[];
  columns: ParsedColumn[];
  /** 被丢掉的空行数。为 0 时界面不必提示 */
  skippedRows: number;
  /** 跳过的表头行（0 或 1）。用于界面提示「已把第一行当表头」 */
  headerRows: number;
}

/** 单元格里的数字：去掉千分位逗号、百分号、前后空白。解析不了给 null。 */
export function parseNumber(raw: string): number | null {
  const text = (raw ?? "").trim();
  if (text === "") return null;
  // 全角符号与常见装饰：Excel 里手打的「1,234」「12.5%」「（3）」都见过
  const cleaned = text
    .replace(/[,，\s]/g, "")
    .replace(/[%％]$/, "")
    .replace(/^[（(](.+)[）)]$/, "-$1");
  const value = Number(cleaned);
  return Number.isFinite(value) ? value : null;
}

/** 是不是一个「看起来像数字」的单元格（表头判定用）。 */
function isNumericCell(raw: string): boolean {
  return parseNumber(raw) !== null;
}

/**
 * 按分隔符切一行，处理引号（B5-7 / B5-8 共用的核心）。
 *
 * ## 为什么不能 `line.split(sep)`
 *
 * | 输入 | `split(',')` 的结果 | 正确结果 |
 * |---|---|---|
 * | `"甲,乙",3` | `['"甲', '乙"', '3']` | `['甲,乙', '3']` |
 * | `"他说""好""",1` | 乱 | `['他说"好"', '1']` |
 *
 * 引号里的分隔符是内容不是边界。CSV 规范用两个连续引号表示一个引号。
 */
function splitLine(line: string, sep: string): string[] {
  const cells: string[] = [];
  let current = "";
  let inQuotes = false;
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (inQuotes) {
      if (char === '"') {
        if (line[index + 1] === '"') {
          current += '"';
          index += 1;
        } else {
          inQuotes = false;
        }
      } else {
        current += char;
      }
      continue;
    }
    if (char === '"') {
      inQuotes = true;
      continue;
    }
    if (char === sep) {
      cells.push(current);
      current = "";
      continue;
    }
    current += char;
  }
  cells.push(current);
  return cells;
}

/**
 * 按行切，处理「引号里的换行」（CSV 里一个单元格可以有多行）。
 *
 * 直接 `text.split('\n')` 会把一个带换行的单元格切成两行，
 * 后面所有行的列数都会跟着错位。
 */
function splitRows(text: string): string[] {
  const rows: string[] = [];
  let current = "";
  let inQuotes = false;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (char === '"') {
      // 连续两个引号是转义，不改变引号状态
      if (inQuotes && text[index + 1] === '"') {
        current += '""';
        index += 1;
        continue;
      }
      inQuotes = !inQuotes;
      current += char;
      continue;
    }
    if (!inQuotes && (char === "\n" || char === "\r")) {
      // `\r\n` 只算一次换行
      if (char === "\r" && text[index + 1] === "\n") index += 1;
      rows.push(current);
      current = "";
      continue;
    }
    current += char;
  }
  if (current !== "") rows.push(current);
  return rows;
}

/** 判断用哪个分隔符：优先制表符（Excel），否则逗号。分号见于部分欧洲区域设置。 */
export function detectSeparator(text: string): "\t" | "," | ";" {
  const sample = text.split(/\r?\n/).slice(0, 5).join("\n");
  if (sample.includes("\t")) return "\t";
  if (sample.includes(",")) return ",";
  if (sample.includes(";")) return ";";
  return "\t";
}

/**
 * 解析一段表格文本。
 *
 * ## 表头判定只看第一行
 *
 * 条件：第一行**每列都不是数字**（除空格外）。真实数据的典型形态：
 * `类别\t甲\t乙` 或 `处理组\t均值\t样本量`。
 *
 * 为什么不要求「第一行数字行数 < 第二行」这类更聪明的判断：
 * 数据列本身可能全是文字（处理组名、省份），那样任何启发式都会吃错。
 * 只看第一行、且给用户一个「已把第一行当表头」的提示，比猜错了静默吞数据好。
 */
export function parseTable(text: string, options: { separators?: string[] } = {}): ParsedTable {
  const separators = options.separators ?? ["\t", ",", ";"];
  const separator = detectSeparator(text);
  if (!separators.includes(separator) && separators.length > 0) {
    // 调用方只允许某些分隔符时，以调用方为准（CSV 导入传 [","]）
    return parseWith(text, separators[0] as string);
  }
  return parseWith(text, separator);
}

function parseWith(text: string, sep: string): ParsedTable {
  const rawRows = splitRows(text).map((line) => splitLine(line, sep));
  // 全空行丢掉：Excel 复制常在末尾带几个换行
  const rows = rawRows.filter((cells) => cells.some((cell) => cell.trim() !== ""));
  const skippedRows = rawRows.length - rows.length;
  if (rows.length === 0) {
    return { categories: [], columns: [], skippedRows, headerRows: 0 };
  }

  const first = rows[0];
  // 第一行只有第一列有文字 → 表头。`类别,甲,乙` 这种。
  const header = first.slice(1).every((cell) => cell.trim() !== "" && !isNumericCell(cell));
  const headerRows = header ? 1 : 0;
  const bodyRows = header ? rows.slice(1) : rows;
  const headerCells = header ? first : [];

  const categories = bodyRows.map((cells) => (cells[0] ?? "").trim());
  // 列数取所有行的最大值：某一行少写一格不该让最后一列整体消失
  const columnCount = Math.max(0, ...bodyRows.map((cells) => cells.length - 1));

  const columns: ParsedColumn[] = [];
  for (let index = 0; index < columnCount; index += 1) {
    const name = (headerCells[index + 1] ?? "").trim() || `系列 ${index + 1}`;
    columns.push({
      name,
      values: bodyRows.map((cells) => parseNumber(cells[index + 1] ?? "")),
    });
  }

  return { categories, columns, skippedRows, headerRows };
}

/**
 * 字节嗅探编码并解码（B5-8）。
 *
 * ## 为什么必须嗅探
 *
 * 中文 Windows 上「Excel 另存为 CSV」默认是 **GBK**。按 UTF-8 读会得到
 * `锟斤拷` 那类乱码 —— 而且**不会抛错**，用户只会说「导入进去是乱码」。
 *
 * ## 判定顺序
 *
 * 1. BOM `EF BB BF` → UTF-8（最确定）
 * 2. BOM `FF FE` / `FE FF` → UTF-16
 * 3. 其余试着按 UTF-8 解（`fatal: true`，解不了就抛）
 * 4. 解不了 → GBK
 *
 * 「先试 UTF-8」而不是「先猜 GBK」的原因：GBK 几乎能解开任何字节序列
 * （它是双字节编码，非法序列也有兜底），先猜 GBK 会把 UTF-8 文件读成乱码。
 * UTF-8 的合法性检查很严，能解开基本就是 UTF-8。
 */
export function decodeText(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  if (bytes.length >= 3 && bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) {
    return new TextDecoder("utf-8").decode(bytes.subarray(3));
  }
  if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
    return new TextDecoder("utf-16le").decode(bytes.subarray(2));
  }
  if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
    return new TextDecoder("utf-16be").decode(bytes.subarray(2));
  }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    // UTF-8 解不了 → 中文 Windows 的 GBK
    try {
      return new TextDecoder("gbk").decode(bytes);
    } catch {
      // 运行环境不支持 gbk（少数精简版 Node / 浏览器）
      // 宁可交出宽松 UTF-8 的结果，也不要抛错让用户完全导入不了
      return new TextDecoder("utf-8").decode(bytes);
    }
  }
}
