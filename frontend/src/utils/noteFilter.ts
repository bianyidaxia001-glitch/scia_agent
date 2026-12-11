/**
 * 笔记列表的筛选与排序（F1）。纯函数，可直接单测。
 *
 * ## 为什么从组件里抽出来
 *
 * 这段逻辑有三个容易写错的地方，而组件里测不到：
 * 1. **搜索要搜批注**。用户过两个月回来找一条笔记时，记得的往往是
 *    自己写的那句批注（「粉末批次对不上」），而不是原文（「0.8%」）。
 *    只搜正文的实现会让这类查找全部落空，而它不报错、只返回空列表。
 * 2. **摘录与问答沉淀的判定**。判据是「有没有锚点」（段落号或页码），
 *    不是 `kind` 字段 —— 后端只有一张表，没有这个字段。
 *    PDF 摘录只有页码，只看段落号会把它们全判成问答沉淀。
 * 3. **排序键**。按「最近更新」排时用 `updated_at` 而不是 `created_at`：
 *    改过批注的笔记应该浮上来，否则用户改完回去看，它还在第 20 条。
 */

import type { ApiNoteWithDoc } from "@/api/notes";

/** 一条笔记是不是阅读摘录（有段落号或页码任一）。 */
export function isExcerpt(note: ApiNoteWithDoc): boolean {
  return note.paragraph_index !== null || note.page !== null;
}

/** 显示用标题。后端在建笔记时会给默认标题，用户也可以清空。 */
export function noteTitle(note: ApiNoteWithDoc): string {
  return note.title?.trim() || "（无标题笔记）";
}

/** 定位文案。页码与段落号是两套坐标系，文案里必须区分，否则用户会以为是一回事。 */
export function locatorOf(note: ApiNoteWithDoc): string {
  if (note.page !== null) return `第 ${note.page} 页`;
  if (note.paragraph_index !== null) return `第 ${note.paragraph_index + 1} 段`;
  return "问答沉淀";
}

export type NoteKind = "all" | "excerpt" | "qa";
export type NoteSort = "updated" | "created";

export interface NoteFilter {
  /** 关键词，空串表示不筛 */
  keyword?: string;
  kind?: NoteKind;
  /** 文献 id，空串表示不筛 */
  documentId?: string;
  sort?: NoteSort;
}

/**
 * 筛选 + 排序。
 *
 * @param notes 后端返回的全部笔记
 * @param filter 条件
 */
export function filterNotes(
  notes: ApiNoteWithDoc[],
  filter: NoteFilter = {},
): ApiNoteWithDoc[] {
  const keyword = (filter.keyword ?? "").trim().toLowerCase();
  const kind = filter.kind ?? "all";
  const documentId = filter.documentId ?? "";
  const sort = filter.sort ?? "updated";

  const rows = notes.filter((note) => {
    if (kind === "excerpt" && !isExcerpt(note)) return false;
    // 反过来不能写成 `!isExcerpt` 的否定判断：`qa` 是「没有锚点」，
    // 与 `excerpt` 严格互补，但写成两个独立条件后加第三种类型时更清楚
    if (kind === "qa" && isExcerpt(note)) return false;
    if (documentId !== "" && note.document_id !== documentId) return false;
    if (keyword === "") return true;
    return (
      noteTitle(note).toLowerCase().includes(keyword) ||
      note.content.toLowerCase().includes(keyword) ||
      (note.comment ?? "").toLowerCase().includes(keyword) ||
      (note.document_title ?? "").toLowerCase().includes(keyword)
    );
  });

  const key = sort === "updated" ? "updated_at" : "created_at";
  return [...rows].sort((a, b) => (b[key] ?? "").localeCompare(a[key] ?? ""));
}

/** 是否正在筛选（决定空态说「还没有」还是「没筛到」）。 */
export function isFiltering(filter: NoteFilter = {}): boolean {
  return (
    (filter.keyword ?? "").trim() !== "" ||
    (filter.kind ?? "all") !== "all" ||
    (filter.documentId ?? "") !== ""
  );
}

/** 按文献分组，给轴的「按文献看」用。按条数降序。 */
export function groupByDocument(
  notes: ApiNoteWithDoc[],
): { id: string; title: string; count: number }[] {
  const map = new Map<string, { id: string; title: string; count: number }>();
  for (const note of notes) {
    const hit = map.get(note.document_id);
    if (hit === undefined) {
      map.set(note.document_id, {
        id: note.document_id,
        title: note.document_title || "（未知文献）",
        count: 1,
      });
    } else {
      hit.count += 1;
    }
  }
  return [...map.values()].sort((a, b) => b.count - a.count);
}
