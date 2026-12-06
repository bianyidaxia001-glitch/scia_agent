/**
 * 综述正文里的引用角标切分（B4-6b）。
 *
 * ## 为什么要在前端切一遍
 *
 * 正文在库里是一整段纯文本，角标写作 `[K1]`（生成时模型按这个格式引用）。
 * 要让 `[3]` 可点，就得在渲染时把这段文字切成「普通文字 / 角标」两类碎片。
 *
 * ## 为什么序号来自后端，不在这里算
 *
 * `[K6]` 究竟是第几条，取决于**正文首次出现顺序**（B4-6b / `citation_numbering`）。
 * 这个规则已经有一份实现（后端 `review_export.citation_numbering`），导出 Word /
 * LaTeX / CSV 都读它。前端再写一遍，两处迟早分叉 —— 而分叉的表现是
 * 「屏幕上的 [3] 与导出的 Word 里第 3 条不是同一篇」，一个错都不报。
 *
 * 所以这里只负责**查表**：`numbers` 是后端随详情下发的 `key → number`。
 *
 * ## 未登记的键保留原样
 *
 * 正文引用了 `[K9]`、但登记表里没有这一条（B4-4 的 `out_of_scope_keys`，
 * 通常是模型编的），就**不给号**，原样显示 `[K9]`。给了号读者去文末列表
 * 会找不到这一条 —— 与导出侧的规则完全一致（见 AGENTS 约束表）。
 */

/** 与后端 `citation_audit.CITATION_RE` 同口径：`[K1]` / `[k12]`，只认 K + 数字。 */
const CITE_RE = /\[[Kk](\d+)\]/g;

export interface TextPart {
  kind: "text";
  text: string;
}

export interface CitePart {
  kind: "cite";
  /** 归一化后的键，如 `K6` —— 查引用对象用 */
  key: string;
  /** 读者可见序号；`null` 表示未登记，界面回落成显示 `key` */
  number: number | null;
}

export type MarkPart = TextPart | CitePart;

/** `k12` → `K12`；不是引用键就原样返回（与后端 `normalize_citation_key` 一致）。 */
export function normalizeCitationKey(key: string): string {
  const text = (key ?? "").trim();
  return /^[Kk]\d+$/.test(text) ? `K${text.slice(1)}` : text;
}

/** 切成「文字 / 角标」碎片。连续角标 `[K2][K5]` 会得到两个 `cite` 碎片。 */
export function splitCitationMarks(text: string, numbers: Map<string, number>): MarkPart[] {
  const parts: MarkPart[] = [];
  let cursor = 0;
  for (const match of text.matchAll(CITE_RE)) {
    const start = match.index ?? 0;
    if (start > cursor) parts.push({ kind: "text", text: text.slice(cursor, start) });
    const key = `K${match[1]}`;
    parts.push({ kind: "cite", key, number: numbers.get(key) ?? null });
    cursor = start + match[0].length;
  }
  if (cursor < text.length) parts.push({ kind: "text", text: text.slice(cursor) });
  return parts;
}

/**
 * 先按空行分段，再逐段切角标。
 *
 * ## 为什么要分段
 *
 * 库里正文用 `\n\n` 分自然段（生成时的约定，与 Word 导出 `body.split("\n\n")` 一致）。
 * 整段塞进一个 `<p>` 里靠 `white-space: pre-wrap` 撑开，段间距会与真正的段落
 * 完全一样 —— 但**每段都变成一整行文本节点**，角标就没法独立成按钮。
 */
export function splitCitationParagraphs(
  content: string,
  numbers: Map<string, number>,
): MarkPart[][] {
  return content
    .split(/\n{2,}/)
    .map((paragraph) => paragraph.trim())
    .filter((paragraph) => paragraph !== "")
    .map((paragraph) => splitCitationMarks(paragraph, numbers));
}

/** 从引用列表建 `key → number` 查表；没有编号的条目不进表（回落到原键）。 */
export function buildNumberMap(
  citations: readonly { key: string; number?: number | null }[],
): Map<string, number> {
  const map = new Map<string, number>();
  for (const citation of citations) {
    if (typeof citation.number === "number" && Number.isFinite(citation.number)) {
      map.set(normalizeCitationKey(citation.key), citation.number);
    }
  }
  return map;
}
