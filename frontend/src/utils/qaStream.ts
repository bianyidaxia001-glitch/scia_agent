/**
 * QA 流式的状态推导（B4-19 停止 / B4-24 计时 / B4-20 重试）。
 *
 * ## 为什么这些要抽成纯函数
 *
 * `QAView.vue` 有 8 个接口调用、SSE 流、附件上传。把状态推导写在组件里，
 * 测试就只能 mount 整个页面铺一堆桩，而断言会退化成「DOM 里有没有某个 class」。
 *
 * 抽出来之后：① 推导逻辑可以穷举边界（空会话 / 只有提问 / 旧的失败 / 正在生成）；
 * ② 组件只负责把结果贴到界面，出错面小得多。
 *
 * ## 四态与优先级
 *
 * `pending` > `error` > `stopped` > `ok`。
 * `pending` 最高是因为**重新生成时旧的 `error` 还挂在同一条消息上** ——
 * 那条消息正在重新产出，此时显示「重试」会把用户引导去打断它。
 */

/** 「已等待 N 秒」的显示门槛。B4-24 原文：等待 >5s 显示秒数。 */
export const WAIT_HINT_SECONDS = 5;

export interface StreamItemLike {
  role: string;
  pending?: boolean;
  error?: string | null;
  stopped?: boolean;
}

/**
 * 最后一条助手消息的状态。
 *
 * 只看**最后一条**：更早的失败不该一直挂着重试条 —— 用户已经往下问了新的问题，
 * 上面那条旧的失败是历史，重试它也不是用户此刻的意图。
 */
export function lastReplyState(items: readonly StreamItemLike[]): "ok" | "failed" | "stopped" {
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index];
    if (item.role !== "assistant") continue;
    // 正在生成 → 不提供重试（否则是在引导用户打断自己）
    if (item.pending === true) return "ok";
    if (item.error) return "failed";
    if (item.stopped === true) return "stopped";
    return "ok";
  }
  return "ok";
}

/**
 * 「已等待 N 秒」的文案。
 *
 * 低于 `WAIT_HINT_SECONDS` 返回空串（模板直接判空）：
 * 3 秒的等待在感知上是瞬时的，把秒数摆出来反而让人盯着看。
 *
 * 非 `pending` 时不显示 —— 完成或停止后 `waitedMs` 会被清空，
 * 但万一有残留（比如计时器在清空之后又触发了一次）也不该出现在界面上。
 */
export function formatWaitLabel(waitedMs: number | undefined, pending = true): string {
  if (pending !== true) return "";
  if (waitedMs === undefined || !Number.isFinite(waitedMs) || waitedMs < 0) return "";
  const seconds = Math.floor(waitedMs / 1000);
  return seconds >= WAIT_HINT_SECONDS ? `已等待 ${seconds} 秒` : "";
}

/**
 * 是不是「用户主动中止」。
 *
 * ## 为什么要这个判断
 *
 * `AbortController.abort()` 会让 `fetch` / `reader.read()` 抛 `AbortError`。
 * 如果把它当普通错误处理，用户点「停止」会看到一条红色的「提问失败」提示 ——
 * 而他刚刚做的事情完全成功。
 *
 * ## 为什么要判 `name` 而不只判类型
 *
 * `DOMException` 是标准形态，但不同浏览器 / 打包环境下抛出的可能是普通
 * `Error` 只是 `name` 被改成 `AbortError`。判名字更稳。
 */
export function isAbortError(error: unknown): boolean {
  if (error === null || error === undefined) return false;
  if (typeof error !== "object") return false;
  return (error as { name?: unknown }).name === "AbortError";
}

/**
 * 重试前要摘掉哪些消息：**最后一条提问及其之后的所有消息**。
 *
 * ## 为什么是「最后一条提问之后全摘」
 *
 * 正常的会话结构是 `user → assistant → user → assistant`。
 * 重试的语义是「这一问重新答一遍」，所以要摘掉这一问和它的（失败/半截）回答。
 * 只摘助手消息的话，会留下一条没有回答的提问，重发之后变成两条一样的提问。
 *
 * 更早的历史一律不动：它们是成功的对话，重试不该牵连。
 *
 * 返回 `text` 供调用方回填输入框（用户可能想在重试前改几个字）。
 */
export function stripForRetry<T extends StreamItemLike & { id: string; content: string }>(
  items: readonly T[],
): { text: string; remaining: T[] } {
  let userIndex = -1;
  for (let index = items.length - 1; index >= 0; index -= 1) {
    if (items[index].role === "user") {
      userIndex = index;
      break;
    }
  }
  if (userIndex < 0) {
    return { text: "", remaining: [...items] };
  }
  return {
    text: items[userIndex].content,
    remaining: items.slice(0, userIndex),
  };
}
