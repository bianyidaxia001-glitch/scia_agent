/**
 * 文献矩阵的展示工具（P1，2026-12-16）。
 *
 * 纯函数：列定义、单元格显示、作者缩写、状态文案 —— 都给单测钉住。
 * 单元格的 `status` 四态与后端 `services/matrix.py` 同口径：
 *   ok / not_reported / no_source / edited
 */

/** 5 个内容列（顺序即列序）。题录三列（作者 / 年份）在表格里排在它们前面。 */
export const MATRIX_DIMENSIONS = ["研究对象", "数据", "方法", "结论", "不足"] as const;

export interface MatrixCell {
  text: string;
  status: string;
}

/** 单元格显示文本：空 → 「—」（不显示「资料不足」四个字）。 */
export function cellDisplay(cell: MatrixCell | null | undefined): string {
  const text = (cell?.text ?? "").trim();
  return text === "" ? "—" : text;
}

/** 作者显示：≤2 人全名，>2 人「第一作者 等」，空 → 「—」。 */
export function authorsOf(authors: string[] | null | undefined): string {
  const list = (authors ?? []).map((item) => String(item).trim()).filter((item) => item !== "");
  if (list.length === 0) return "—";
  if (list.length <= 2) return list.join("，");
  return `${list[0]} 等`;
}

/** 「作者（年份）」一列：张三 等（2021）。没作者只有年份时只写年份。 */
export function authorYearOf(
  authors: string[] | null | undefined,
  year: number | null | undefined,
): string {
  const who = authorsOf(authors);
  if (who === "—") return year === null || year === undefined ? "—" : String(year);
  return year === null || year === undefined ? who : `${who}（${year}）`;
}

/** 矩阵状态（列表项的小字）。 */
export function matrixStatusLabel(status: string): string {
  switch (status) {
    case "generating":
      return "生成中";
    case "ready":
      return "已生成";
    case "failed":
      return "失败";
    default:
      return status;
  }
}

/** 状态角标的短文案（悬停解释在 `cellTitle` 里）。 */
export function statusLabel(status: string): string {
  switch (status) {
    case "ok":
      return "模型抽取";
    case "not_reported":
      return "摘要未提";
    case "no_source":
      return "无摘要";
    case "edited":
      return "已改";
    default:
      return "";
  }
}

/** 单元格的悬停说明（title 属性）。空串 = 不挂 title。 */
export function cellTitle(cell: MatrixCell | null | undefined): string {
  const status = cell?.status ?? "";
  if (status === "no_source") return "这篇文献没有摘要，未参与抽取（格子留空，不是模型没写）";
  if (status === "not_reported") return "摘要里没有提到这一项";
  if (status === "edited") return "人工修改过";
  if (status === "ok") return "模型从摘要中抽取，可点开修改";
  return "";
}

/** 该格是否可编辑（无摘要的行整行不可编辑）。 */
export function isEditable(cell: MatrixCell | null | undefined): boolean {
  return (cell?.status ?? "") !== "no_source";
}
