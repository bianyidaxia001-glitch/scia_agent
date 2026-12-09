/**
 * 阅读器状态判定（A02）。
 *
 * 抽成纯函数而不是写在组件里，是因为这四类状态的判定依赖后端错误码，
 * 写错了表现是「明明没挂原文却一直转圈」或者「文件丢了却提示去上传」，
 * 都是要手工点半天才发现的错。这里钉住映射关系。
 */

import { ApiRequestError } from "@/api/http";

/** 阅读器可能的呈现。
 *
 * `not-found`（B3-17）：`?document=` 点名的那篇取不到（已删 / 无权限）。
 * 单独一个状态而不是并进 `no-document` —— 后者是「库里一篇都没有，去导入」，
 * 而这里库里有文献、只是这一篇打不开，引导完全不同。
 */
export type ReaderState =
  | "loading"
  | "ready"
  | "no-document"
  | "no-fulltext"
  | "file-missing"
  | "not-found";

/**
 * 把后端错误码映射成阅读器状态。
 *
 * 两个码必须分开：`FILE_NOT_AVAILABLE` 是「本来就没传」，引导用户上传；
 * `FILE_MISSING` 是「传过但文件没了」，属于数据不一致，文案要让人去重传并知道该反馈。
 * 合成一个的话，第二种情况会被当成正常流程，用户反复上传却查不出原因。
 */
export function stateFromError(error: unknown): ReaderState {
  if (error instanceof ApiRequestError) {
    if (error.code === "FILE_NOT_AVAILABLE") return "no-fulltext";
    if (error.code === "FILE_MISSING") return "file-missing";
  }
  // 其余错误（网络、鉴权、未知）退回「无原文」是安全的：
  // 那条路径上有上传入口，用户至少能试着自救，而不是卡在一个转圈的空框里。
  return "no-fulltext";
}

/**
 * 从文献列表里挑默认要打开的那篇。
 *
 * 优先挑**已经挂了原文**的：阅读器一进来就该看到东西。
 * 全都只有题录时退回第一篇，让用户看到「这篇没挂原文 + 上传按钮」，
 * 比显示一个空列表有用。
 */
export function pickInitialDocument<T extends { id: string; file_name?: string | null }>(
  documents: T[],
): string {
  if (documents.length === 0) return "";
  const firstWithFile = documents.find((item) => Boolean(item.file_name));
  return (firstWithFile ?? documents[0]).id;
}

/** `resolveInitialSelection` 的结果。 */
export interface InitialSelection {
  /** 要打开的文献 id。空串 = 没有可直接打开的目标，看 `needsFetch` 决定下一步。 */
  id: string;
  /**
   * `?document=` 指了一篇**不在已加载列表里**的文献。
   *
   * 调用方应按 id 单独取一次：
   * - 取到 → 用它（这篇可能就是第 101 篇）；
   * - 取不到（已删 / 无权限）→ **进显式空态，不要换成别篇**。
   */
  needsFetch: boolean;
}

/**
 * 决定进入阅读器时打开哪一篇（B3-17）。
 *
 * ## 为什么不能「找不到就回落到第一篇有原文的」
 *
 * 原来 `pickInitialDocument(docs, requestedId)` 在 id 不在列表里时静默回落。
 * 症状是**点开第 150 篇、读到的是别人的论文，而界面完全正常** ——
 * 没有报错、没有提示、标题栏写着另一篇的题目。这类错误用户不会怀疑系统，
 * 只会以为自己记错了文献。
 *
 * 所以拆成三态：
 * - 指了且列表里有 → 用它，`needsFetch=false`；
 * - 指了但列表里没有 → `id=""` + `needsFetch=true`，由调用方单独取，取不到就空态；
 * - 没指 → 按默认策略挑（第一篇有原文的）。
 */
export function resolveInitialSelection<T extends { id: string; file_name?: string | null }>(
  documents: T[],
  requestedId?: string,
): InitialSelection {
  if (requestedId) {
    if (documents.some((item) => item.id === requestedId)) {
      return { id: requestedId, needsFetch: false };
    }
    return { id: "", needsFetch: true };
  }
  return { id: pickInitialDocument(documents), needsFetch: false };
}

/** 解析 `?document=<id>`，供从文献库跳转过来时直接定位 */
export function readDocumentIdFromSearch(search: string): string {
  try {
    return new URLSearchParams(search).get("document") ?? "";
  } catch {
    return "";
  }
}

/** 阅读模式 */
export type ReaderMode = "pdf" | "segments";

/**
 * 进入阅读器时的初始模式。
 *
 * **默认逐段对照**（对标小绿鲸：左原文右译文逐段对齐才是产品形态，
 * 整篇译文塞一个框只是「调了个 API」）。
 *
 * 但这篇文献若没挂原文，对照栏只剩题录摘要可读 —— 此时落到 PDF 模式，
 * 页面会给出「上传原文 PDF」的明确引导，比让用户对着一行摘要更清楚。
 */
export function pickInitialMode(hasFulltext: boolean): ReaderMode {
  return hasFulltext ? "segments" : "pdf";
}

/**
 * 顶部「摘要」区该不该显示（A3，2026-12-09）。
 *
 * ## 为什么需要这个判断
 *
 * 摘要可能出现在两个地方，取决于文献有没有原文：
 *
 * | `source` | 摘要在哪 | 顶部是否显示 |
 * |---|---|---|
 * | `pdf` | 段落里是**正文**，摘要不在其中 | **显示** |
 * | `metadata` | 后端把摘要拼进了段落（`items` 就是题录+摘要） | 不显示 |
 *
 * 不判断的话，没有原文的文献切到「逐段对照」时，同一段文字会出现两次
 * （顶部一处、段落第一段一处）。2026-12-09 实测确认过这个重复
 * —— 一篇 320 字摘要的文献，`dupRowIndex` 落在第 1 段。
 *
 * ## 为什么是纯函数
 *
 * 这个判断被两组用例覆盖（`pdf` 显示 / `metadata` 不显示），
 * 放在组件里只能靠 DOM 探针验；抽出来之后可以直接断言。
 */
export function shouldShowAbstractBlock(source: string, abstractText: string): boolean {
  if (source === "metadata") return false;
  return abstractText.trim() !== "";
}
