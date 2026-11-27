/**
 * 阅读材料包导出的前端纯逻辑（C3）。
 *
 * ## 为什么这几条要抽出来
 *
 * 导出是个**不可逆的错觉**：用户点了"导出"、拿到文件、打开发现是空的 ——
 * 这时他不会觉得"我忘了写摘录"，而会觉得"这个功能坏了"。
 * 所以能在点按钮之前判断的，都要判断完，而且都要能单测：
 *
 * 1. **选了几篇**（0 篇时按钮该灰，而不是等后端 422）；
 * 2. **三项内容是不是全关了**（只剩书目，那不是"材料包"）；
 * 3. **会不会导出一个空壳**——这一条最难，见下面「已知 vs 不知道」。
 *
 * ## 已知 vs 不知道（这一节是本文件最重要的部分）
 *
 * 文献列表接口（`DocumentItem`）带 `abstract`，但**不带摘录数**。
 * 也就是说前端能知道"有没有摘要"，不能知道"有没有摘录"。
 *
 * 两种做法：
 *
 * - **猜**：没数据就当没有 → 提示"会是一份只有书目的清单"。
 *   但用户明明写了摘录，被这么警告一次，下次就不信这个提示了。
 * - **区分**（本文件的做法）：`null` 表示"不知道"，此时**不警告**，
 *   让后端在真正空的时候报 `DOSSIER_EMPTY`（文案已写明下一步怎么办）。
 *
 * 一个会说谎的预警比没有预警更坏：它训练用户忽略提示。
 */

import type { DossierExportPayload } from "@/types/api";

/** 与后端 `dossier_export.MAX_DOCUMENTS` 一致。 */
export const MAX_DOSSIER_DOCUMENTS = 200;

/** 默认标题：直接写内容构成，而不是"导出"。 */
export const DEFAULT_DOSSIER_TITLE = "阅读材料包";

export interface DossierForm {
  format: "markdown" | "docx";
  title: string;
  includeAbstracts: boolean;
  includeNotes: boolean;
  includeDefects: boolean;
}

export function defaultForm(): DossierForm {
  return {
    format: "docx",
    title: DEFAULT_DOSSIER_TITLE,
    includeAbstracts: false,
    includeNotes: true,
    includeDefects: true,
  };
}

/**
 * 前端能确定的事实。
 *
 * `null` 一律表示"不知道"，**不是 0**。混用会让 `checkExport` 无法区分
 * "确实没有"和"查不到"，而那正是要说准的地方。
 */
export interface ExportFacts {
  selectedCount: number;
  /** 选中的文献里有几篇带非空摘要（前端从 `DocumentItem.abstract` 能算准） */
  abstractsAvailable: number;
  /** 已知有摘录的篇数；`null` = 列表接口不返回摘录数，前端不知道 */
  notesKnown: number | null;
  /** 已知有标注的篇数；`null` = 不知道 */
  defectsKnown: number | null;
}

export interface DossierCheck {
  /** 能不能点导出 */
  ok: boolean;
  /** 不能点时的一句话；能点时为空串 */
  reason: string;
  /** 能点时的一个提醒（不阻断，比如"会是一份只有书目的清单"） */
  warning: string;
}

/**
 * 点导出之前的预检。
 *
 * 只有**能确定**没有内容时才警告。任何一项是"不知道"，就不警告 ——
 * 交给后端的 `DOSSIER_EMPTY`（它的文案写了下一步怎么办）。
 */
export function checkExport(facts: ExportFacts, form: DossierForm): DossierCheck {
  if (facts.selectedCount <= 0) {
    return { ok: false, reason: "先勾选要导出的文献", warning: "" };
  }
  if (facts.selectedCount > MAX_DOSSIER_DOCUMENTS) {
    return {
      ok: false,
      reason: `一次最多 ${MAX_DOSSIER_DOCUMENTS} 篇（当前 ${facts.selectedCount} 篇）`,
      warning: "",
    };
  }
  if (!form.includeNotes && !form.includeDefects && !form.includeAbstracts) {
    return {
      ok: false,
      reason: "至少选一项内容（摘录 / 领域标注 / 摘要），否则只剩书目",
      warning: "",
    };
  }

  // 勾了摘要且确实有摘要 → 一定有内容
  if (form.includeAbstracts && facts.abstractsAvailable > 0) {
    return { ok: true, reason: "", warning: "" };
  }
  // 摘录/标注只要有一项"已知 > 0" → 一定有内容
  if (form.includeNotes && (facts.notesKnown ?? 0) > 0) {
    return { ok: true, reason: "", warning: "" };
  }
  if (form.includeDefects && (facts.defectsKnown ?? 0) > 0) {
    return { ok: true, reason: "", warning: "" };
  }

  // 到这里说明"已知的都是 0"。但如果有任何一项是 null（不知道），
  // 就不能断言"会是一份空清单" —— 那种预警是在说谎。
  const unknown =
    (form.includeNotes && facts.notesKnown === null) ||
    (form.includeDefects && facts.defectsKnown === null);
  if (unknown) {
    return { ok: true, reason: "", warning: "" };
  }

  return {
    ok: true,
    reason: "",
    warning: form.includeAbstracts
      ? "所选文献没有摘要、摘录或标注，导出件会是一份只有书目的清单"
      : "所选文献没有摘录或标注，导出件会是一份只有书目的清单。想带上内容可以勾「摘要」",
  };
}

/** 表单 → 请求体。`documentIds` 由调用方给（顺序即导出顺序）。 */
export function toPayload(documentIds: string[], form: DossierForm): DossierExportPayload {
  return {
    document_ids: documentIds,
    format: form.format,
    title: form.title.trim() || DEFAULT_DOSSIER_TITLE,
    include_abstracts: form.includeAbstracts,
    include_notes: form.includeNotes,
    include_defects: form.includeDefects,
  };
}

/** 从选中的行算出前端能确定的事实。 */
export function factsFrom(documents: { abstract?: string | null }[]): ExportFacts {
  return {
    selectedCount: documents.length,
    abstractsAvailable: documents.filter(
      (doc) => (doc.abstract ?? "").trim().length > 0,
    ).length,
    // 列表接口不返回这两个数，所以是 null 而不是 0
    notesKnown: null,
    defectsKnown: null,
  };
}

/**
 * 格式的说明文字。
 *
 * 必须说清"给谁看"而不只是"什么格式"—— 用户不知道 .md 是什么的占多数，
 * 而"能直接读 / 能交给老师"是他能判断的。
 */
export function formatHint(format: "markdown" | "docx"): string {
  return format === "docx"
    ? "Word 文档：能直接交给老师或甲方，排版已按中文习惯设好（宋体正文、黑体标题）"
    : "Markdown 文本：能贴进笔记软件或仓库，也能被任何编辑器打开";
}

/**
 * 勾选项的说明。
 *
 * 摘要默认关闭的理由要写出来 —— 否则用户会以为"漏了摘要"是 bug：
 * 一篇 500~1500 字，200 篇就是 30 万字，Word 打开就卡。
 */
export const OPTION_HINTS: Record<"abstracts" | "notes" | "defects", string> = {
  abstracts: "每篇 500~1500 字，选得多会很大。要「完整材料」时才勾。",
  notes: "你自己写的摘录（含引用出处）。别人的摘录不会导出。",
  defects: "领域模块抽取出的缺陷标注，会带上「是否被否定」与来源。",
};
