/**
 * 「这条回答能存到哪几篇文献下」（B4-18）。
 *
 * ## 为什么单独一个文件而不是留在 QaView 里
 *
 * 这个判据决定了按钮显不显示、弹窗里有哪些可选、以及最终请求哪些 document_id。
 * 三处用的必须是**同一份**逻辑 —— 写在组件里就只能靠读代码保证一致，
 * 而出错的后果是静默的：
 *
 * - 忘了排除 `attachment` → 请求一个不存在的 document_id，后端 404，
 *   用户看到「保存失败」，猜不到原因是「这段引用是附件不是文献」；
 * - 忘了按 `document_id` 去重 → 同一篇引了 3 个片段，弹窗里出现 3 个同名条目，
 *   用户以为要存 3 条；
 * - 忘了判空 `document_id` → 请求体里 `document_id` 是空串，422。
 *
 * 抽出来之后这些都能直接用单测钉住，不必 mount 整个问答页
 * （那是 1300 行的组件，mount 成本高且脆）。
 */
import type { QACitation } from "@/types/api";

/** 一篇可存笔记的文献。 */
export interface QaNoteTarget {
  documentId: string;
  /** 文献标题，用于弹窗勾选与 toast 里的失败说明 */
  title: string;
}

/**
 * 从一条回答的引用里挑出「可以挂笔记的文献」。
 *
 * 只认 `origin === "library"` 且 `document_id` 非空的引用：
 *
 * | origin | 是什么 | 能不能挂笔记 |
 * |---|---|---|
 * | `library` | 文献库里的条目 | 能 |
 * | `attachment` | 本轮上传的 PDF，不一定入库 | 不能 |
 * | `web` | 联网检索结果，没有 document_id | 不能 |
 *
 * 顺序保持引用首次出现的顺序 —— 那与回答正文里的角标顺序一致，
 * 用户对照着勾不会错位。
 */
export function qaNoteTargetsOf(citations: readonly QACitation[]): QaNoteTarget[] {
  const seen = new Set<string>();
  const targets: QaNoteTarget[] = [];
  for (const citation of citations) {
    if (citation.origin !== "library") continue;
    const documentId = (citation.document_id ?? "").trim();
    if (documentId === "") continue;
    if (seen.has(documentId)) continue;
    seen.add(documentId);
    targets.push({
      documentId,
      title: (citation.document_title ?? "").trim() || "未命名文献",
    });
  }
  return targets;
}
