/**
 * 文献笔记接口（B-4）。
 *
 * ## 为什么单独一个文件而不是并进 api/library.ts
 *
 * 笔记的路径有两套前缀：新建/列表挂在 `/library/documents/{id}/notes` 下，
 * 改/删挂在 `/library/notes/{id}` 下。并进 library.ts 会让那里的 BASE 常量
 * 失效（那个文件里所有方法都基于 `/library/documents`）。
 *
 * ## 两种笔记共用这组接口
 *
 * 后端靠「有没有定位锚点」区分：
 *   有段落号 或 有页码 → 阅读摘录（content 是原文片段，带锚点与批注）
 *   都没有            → 问答沉淀（content 是助手回答，带 citations 快照）
 * 前端不需要判断该调哪个接口，传不传锚点即可。
 *
 * 段落号（逐段对照，B-4）与页码（PDF 原文，B3-18）**互斥**：
 * 两者指向的不是同一个东西，同时传会被后端 422 挡回。
 */

import { http } from "@/api/http";

/** 全局列表用：比 `ApiNote` 多一个文献标题（B4-18）。 */
export interface ApiNoteWithDoc extends ApiNote {
  document_title: string;
}

/** 后端返回的一条笔记。字段与 `app/schemas/note.py` 的 NotePublic 一一对应。 */
export interface ApiNote {
  id: string;
  document_id: string;
  title: string | null;
  content: string;
  citations: Record<string, unknown>[];
  qa_session_id: string | null;
  qa_message_id: string | null;
  /** 段落号；为 null 表示这不是「逐段对照」摘录 */
  paragraph_index: number | null;
  /** 页码（B3-18）；PDF 原文模式下的摘录才有。与 paragraph_index 互斥 */
  page: number | null;
  anchor_before: string | null;
  anchor_after: string | null;
  comment: string | null;
  created_at: string;
  updated_at: string;
}

/**
 * 新建笔记的请求体。
 *
 * 定位锚点三选一：段落号（逐段对照）/ 页码（PDF 原文）/ 都不给（问答沉淀）。
 * **不要把两个都传**：后端会 422（两套定位体系混用会静默指错位置）。
 */
export interface NoteCreatePayload {
  content: string;
  title?: string | null;
  citations?: Record<string, unknown>[];
  paragraph_index?: number;
  page?: number;
  anchor_before?: string;
  anchor_after?: string;
  comment?: string;
}

/** 修改笔记的请求体。只开放批注与标题 —— 正文一改锚点就对不上。 */
export interface NoteUpdatePayload {
  comment?: string;
  title?: string;
}

const DOCS = "/library/documents";
const NOTES = "/library/notes";

/** 某篇文献下我的全部笔记（按时间倒序）。 */
export async function apiListNotes(documentId: string): Promise<ApiNote[]> {
  const { data } = await http.get<ApiNote[]>(`${DOCS}/${documentId}/notes`);
  return data;
}

/** 新建笔记（摘录或问答沉淀）。 */
export async function apiCreateNote(
  documentId: string,
  payload: NoteCreatePayload,
): Promise<ApiNote> {
  const { data } = await http.post<ApiNote>(`${DOCS}/${documentId}/notes`, payload);
  return data;
}

/** 改批注 / 标题。传 `comment: ""` 表示清空批注但保留条目。 */
export async function apiUpdateNote(
  noteId: string,
  payload: NoteUpdatePayload,
): Promise<ApiNote> {
  const { data } = await http.patch<ApiNote>(`${NOTES}/${noteId}`, payload);
  return data;
}

/**
 * 取单条笔记（F1）。
 *
 * ## 为什么不能用「拉全量再 find」
 *
 * 详情页 `/notes/:id` 会被直接打开（刷新、浏览器历史、贴链接给同门）。
 * 靠 `apiListAllNotes()` 找的话，超过 200 条（`MY_NOTES_LIMIT`）时
 * **静默找不到** —— 页面一片空白，没有任何报错，用户只会以为链接坏了。
 */
export async function apiGetNote(noteId: string): Promise<ApiNoteWithDoc> {
  const { data } = await http.get<ApiNoteWithDoc>(`${NOTES}/${noteId}`);
  return data;
}

/** 删一条笔记。 */
export async function apiDeleteNote(noteId: string): Promise<void> {
  await http.delete(`${NOTES}/${noteId}`);
}

/**
 * 把某条问答回答沉淀为文献笔记（B4-18）。
 *
 * ## 为什么不复用 `apiCreateNote`
 *
 * 两条路的差别不只是路径。`from-message` 由**后端**从消息里取正文与引用，
 * 前端不必把几 KB 的回答和引用 JSON 再回传一遍 —— 那既浪费带宽，
 * 也给了前端「传一份被改过的正文」的机会，而这条笔记的意义正是
 * 「原文照存，便于日后核对」。
 *
 * 顺带：后端会写 `qa_session_id` / `qa_message_id`，这是「笔记能反查
 * 来自哪次问答」的唯一来源。走 `apiCreateNote` 拿不到这两个字段。
 *
 * ## `document_id` 为什么必填
 *
 * 笔记是挂在**文献**下的（列表、权限、导出都按文献组织）。
 * 回答引了哪几篇，用户就得挑一篇 —— 引了 3 篇时存成 3 条笔记，
 * 每条在对应文献下都能看到，这也符合「这篇文献我知道什么」的组织方式。
 */
export async function apiCreateNoteFromMessage(
  messageId: string,
  documentId: string,
  title?: string | null,
): Promise<ApiNote> {
  const { data } = await http.post<ApiNote>(`${NOTES}/from-message`, {
    message_id: messageId,
    document_id: documentId,
    ...(title === undefined || title === null ? {} : { title }),
  });
  return data;
}

/**
 * 我的**全部**笔记（跨文献，按时间倒序，B4-18）。
 *
 * ## 为什么需要它
 *
 * 痕迹条在「文献库 / 选题 / 检索 / 论文」这些页面**没有具体文献**，
 * 只能显示「我的全部积累」。没有这个接口时它只能显示 0 条，
 * 而且不报错 —— 用户刚存完笔记去看，看到「还没有笔记」。
 *
 * 带 `document_title` 是**后端**做的（一次 IN 查询）：前端拿 document_id
 * 自己反查要么再发 N 个请求、要么显示一串 UUID。
 */
export async function apiListAllNotes(limit = 200): Promise<ApiNoteWithDoc[]> {
  const { data } = await http.get<ApiNoteWithDoc[]>(`${NOTES}`, { params: { limit } });
  return data;
}
