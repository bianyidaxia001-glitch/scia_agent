/**
 * 「问这篇」的展示工具（P4，2026-12-16）。
 *
 * 阅读器右栏的单篇问答：复用 QA 会话（`scope.doc_ids = [当前篇]`），
 * 答案的每条引用显示它在原文的**段落号**。纯函数有单测。
 *
 * ## 段落号是什么
 *
 * `QACitation.chunk_index` 是这篇文献的 RAG 分块序号（**从 0 起**）。
 * 给人看要 +1：`第 3 段` 比 `片段 #2` 好读，也不会出现「第 0 段」。
 * 没有 chunk 的引用（联网结果）返回空串 —— 调用方不显示这一段。
 */

import type { QACitation, QASession } from "@/types/api";

/**
 * 在会话列表里找「就这一篇」的那个会话：`scope.doc_ids` **恰好只有这一篇**。
 *
 * 多个命中取第一个 —— `apiQaSessions` 按 `updated_at` 倒序，第一个就是最近用过的。
 *
 * 为什么要求「恰好一篇」，而不是「包含这一篇」：包含多篇的会话是用户在 /qa
 * 里手选的几篇一起问，不是「就这篇问」；拿它当单篇会话会把别的文献的引用
 * 混进这一篇的对话里。
 */
export function findDocSession(
  sessions: ReadonlyArray<QASession>,
  docId: string,
): QASession | null {
  if (docId === "") return null;
  for (const session of sessions) {
    const ids = session.scope?.doc_ids ?? [];
    if (ids.length === 1 && ids[0] === docId) return session;
  }
  return null;
}

/** 引用在这一篇里的段落号：`第 N 段`（N = chunk_index + 1）。没有 chunk → 空串。 */
export function paragraphNo(citation: Pick<QACitation, "chunk_index">): string {
  const index = citation.chunk_index;
  if (typeof index !== "number" || !Number.isFinite(index) || index < 0) return "";
  return `第 ${index + 1} 段`;
}

/** 引用摘录（列表里一行）：压掉换行、超长截断加省略号。 */
export function citeExcerpt(citation: Pick<QACitation, "snippet">, limit = 48): string {
  const text = (citation.snippet ?? "").replace(/\s+/g, " ").trim();
  if (text === "") return "";
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

/** 引用编号（`K1` → `1`），与正文上标 `[1]` 对得上。认不出就原样返回。 */
export function citeNumber(key: string): string {
  const match = /^[Kk](\d+)$/.exec(String(key ?? "").trim());
  return match ? match[1] : String(key ?? "");
}

/**
 * 按 `[K1]` 上标的 key 找对应引用（正文里点小数字 → 定位到原文那一段）。
 *
 * 答案正文里的上标由 `renderMarkdown` 生成，`data-cite` 是 `K1` 这种原样 key；
 * 找不到（模型引了不存在的编号）返回 null，调用方静默忽略 —— 与 /qa 的口径一致。
 */
export function findCitationByKey<T extends { key: string }>(
  citations: ReadonlyArray<T>,
  key: string,
): T | null {
  const hit = citations.find((item) => item.key === key);
  return hit ?? null;
}
