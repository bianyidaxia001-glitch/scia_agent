/**
 * 右详情面板的表单逻辑（B3-1）。
 *
 * ## 为什么抽成纯函数
 *
 * 面板是「改一个字段、失焦即存」的形态，每一处判断错了都**不报错**：
 *
 * - 年份 `""` 与 `0` 与 `NaN`：`Number("")` 是 0，直接提交会把年份写成 0；
 * - 作者 `"张三, "`：尾部空串会变成一个空作者，列表里显示「张三、」；
 * - 「清空」与「没动」：两者在表单里都是 `""`，但一个要发 `null`、一个要跳过。
 *   混淆的后果是**每个字段失焦都发一次全量 PATCH**，用户改标题时把 DOI 清掉。
 *
 * 这三处在组件里也能写，但只有抽出来才能单测 —— 而它们恰好都是「静默错」。
 */

import type { DocumentItem, DocumentUpdatePayload, DocumentVisibility } from "@/types/api";

/** 面板里可编辑的字段。`tags` / `visibility` 走 change 事件，其余走 blur。 */
export type EditableField =
  | "title"
  | "authors"
  | "year"
  | "venue"
  | "doi"
  | "volume"
  | "issue"
  | "pages"
  | "abstract"
  | "tags"
  | "visibility";

/**
 * 面板的表单草稿。
 *
 * 全部用 `string`（含年份）而不是照搬 `DocumentItem` 的类型：
 * 输入框只能存字符串，混着 `number | null` 会让每个 `v-model` 都要写转换，
 * 而转换散在各处就一定会有一处漏了 `NaN` 判断。
 */
export interface DocumentDraft {
  title: string;
  /** 作者用「逗号分隔的字符串」编辑：multiselect 在 12 个作者的场景下比文本框难用 */
  authors: string;
  year: string;
  venue: string;
  doi: string;
  volume: string;
  issue: string;
  pages: string;
  abstract: string;
  tags: string[];
  visibility: DocumentVisibility;
}

/** 年份下限 / 上限。与后端 `schemas/document.py` 的 `MIN_YEAR` / `MAX_YEAR` 一致。 */
export const MIN_YEAR = 1800;
export const MAX_YEAR = 2100;

/** 作者分隔符：中英文逗号与分号都认（用户从 PDF 复制过来的分隔符不固定）。 */
const AUTHOR_SEPARATORS = /[,，;；]/;

export function draftFrom(doc: DocumentItem | null): DocumentDraft {
  if (doc === null) {
    return {
      title: "",
      authors: "",
      year: "",
      venue: "",
      doi: "",
      volume: "",
      issue: "",
      pages: "",
      abstract: "",
      tags: [],
      visibility: "private",
    };
  }
  return {
    title: doc.title,
    authors: doc.authors.join(", "),
    year: doc.year === null ? "" : String(doc.year),
    venue: doc.venue ?? "",
    doi: doc.doi ?? "",
    volume: doc.volume ?? "",
    issue: doc.issue ?? "",
    pages: doc.pages ?? "",
    abstract: doc.abstract ?? "",
    tags: [...doc.tags],
    visibility: doc.visibility,
  };
}

/** 把「逗号分隔的作者串」拆成数组：去空白、丢空项（尾部逗号不该产生一个空作者）。 */
export function splitAuthors(raw: string): string[] {
  return raw
    .split(AUTHOR_SEPARATORS)
    .map((name) => name.trim())
    .filter((name) => name.length > 0);
}

export type ParsedYear =
  | { ok: true; value: number | null }
  | { ok: false; message: string };

/**
 * 解析年份输入。
 *
 * `""` → `null`（**合法的「清空」**，不是错误）；其余必须是 1800–2100 的整数。
 *
 * 为什么不用 `Number(raw) || null`：`Number("")` 是 0、`Number(" ")` 也是 0，
 * 而 0 通过 `||` 变成 null —— 于是「输入了 0」被静默当成「清空」。
 * 用户看到的是一次成功的保存，年份却没了。
 */
export function parseYear(raw: string): ParsedYear {
  const text = raw.trim();
  if (text === "") {
    return { ok: true, value: null };
  }
  if (!/^\d{1,4}$/.test(text)) {
    return { ok: false, message: "年份只能是数字，或留空" };
  }
  const value = Number(text);
  if (value < MIN_YEAR || value > MAX_YEAR) {
    return { ok: false, message: `年份需在 ${MIN_YEAR}–${MAX_YEAR} 之间，或留空` };
  }
  return { ok: true, value };
}

/** 单字段的保存结果：要么给出一份只含该字段的 payload，要么给出不能保存的原因。 */
export type FieldPatch =
  | { ok: true; payload: DocumentUpdatePayload }
  | { ok: false; message: string };

/**
 * 构造**只含一个字段**的 PATCH。
 *
 * ## 为什么不是全量提交
 *
 * 后端 `PATCH` 用 `exclude_unset` 判「改没改」，全量提交等于每次都显式写一遍
 * 所有字段：用户在面板里改标题，会把同时打开的另一处对摘要的修改盖掉，
 * 也会把「本来没有值」的字段写成 `null`（看起来一样，但审计日志里全是变更）。
 *
 * 单字段提交还有一个好处：某次保存失败时**只有那一个字段回滚**，
 * 不会把已保存好的其它字段一起退回去。
 */
export function buildFieldPatch(draft: DocumentDraft, field: EditableField): FieldPatch {
  if (field === "title") {
    const title = draft.title.trim();
    if (title === "") {
      // 后端 `min_length=1` 会 422，但那样用户只看到一句英文校验错误
      return { ok: false, message: "标题不能为空" };
    }
    return { ok: true, payload: { title } };
  }
  if (field === "authors") {
    return { ok: true, payload: { authors: splitAuthors(draft.authors) } };
  }
  if (field === "year") {
    const parsed = parseYear(draft.year);
    if (!parsed.ok) {
      return { ok: false, message: parsed.message };
    }
    return { ok: true, payload: { year: parsed.value } };
  }
  if (field === "tags") {
    return { ok: true, payload: { tags: draft.tags } };
  }
  if (field === "visibility") {
    return { ok: true, payload: { visibility: draft.visibility } };
  }

  // 其余都是「空串即清空」的文本字段。**必须发 null 而不是 ""**：
  // 后端把空串存进去会让序列化 / 导出的判空全都失效（`?? "—"` 不兜空串）。
  const text = draft[field].trim();
  return { ok: true, payload: { [field]: text === "" ? null : text } };
}

/** 字段在「文献」与「草稿」两侧的规范化文本，用于判「改没改」。 */
export function normalized(doc: DocumentItem | null, draft: DocumentDraft, field: EditableField): {
  saved: string;
  current: string;
} {
  if (doc === null) {
    return { saved: "", current: "" };
  }
  if (field === "authors") {
    // 比对时用**拆完的数组**再拼回去：`"张三, 李四"` 与 `"张三,李四"` 是同一个值，
    // 按原串比会让用户「什么都没改、只是点了一下」也触发一次 PATCH
    return { saved: doc.authors.join("|"), current: splitAuthors(draft.authors).join("|") };
  }
  if (field === "year") {
    return {
      saved: doc.year === null ? "" : String(doc.year),
      current: draft.year.trim(),
    };
  }
  if (field === "tags") {
    // 顺序无关：`["a","b"]` 与 `["b","a"]` 是同一组标签
    return { saved: [...doc.tags].sort().join("|"), current: [...draft.tags].sort().join("|") };
  }
  if (field === "visibility") {
    return { saved: doc.visibility, current: draft.visibility };
  }
  const saved = doc[field] ?? "";
  return { saved: saved.trim(), current: draft[field].trim() };
}

/** 该字段是否有未保存的改动。没改动就不该发请求。 */
export function isFieldDirty(
  doc: DocumentItem | null,
  draft: DocumentDraft,
  field: EditableField,
): boolean {
  if (doc === null) {
    return false;
  }
  const { saved, current } = normalized(doc, draft, field);
  return saved !== current;
}
