/**
 * 阅读器状态判定（A02）。
 *
 * 抽成纯函数而不是写在组件里，是因为这四类状态的判定依赖后端错误码，
 * 写错了表现是「明明没挂原文却一直转圈」或者「文件丢了却提示去上传」，
 * 都是要手工点半天才发现的错。这里钉住映射关系。
 */

import { ApiRequestError } from "@/api/http";

/** 阅读器可能的四种呈现 */
export type ReaderState = "loading" | "ready" | "no-document" | "no-fulltext" | "file-missing";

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
  requestedId?: string,
): string {
  if (requestedId && documents.some((item) => item.id === requestedId)) {
    return requestedId;
  }
  if (documents.length === 0) return "";
  const firstWithFile = documents.find((item) => Boolean(item.file_name));
  return (firstWithFile ?? documents[0]).id;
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
