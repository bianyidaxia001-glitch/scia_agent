/**
 * 可撤销操作（P3-⑱ 2026-11-25）。
 *
 * ## 为什么要有这个
 *
 * 全站删除/移动都是「点了就发请求 + 一个 2 秒 toast」。删错了没有任何补救：
 * 论文删除带确认框还算好，批量归属方向**连确认都没有**，点错一下几十篇文献
 * 就挪走且不留痕迹，用户只能一篇篇找回来。
 *
 * ## 两种撤销，不能混用
 *
 * | 模式 | 适用 | 做法 | 撤销 |
 * |---|---|---|---|
 * | **hold**（延后提交） | 不可逆的操作：**硬删除**（删文献连原文文件）、删草稿 | 先不发请求，5 秒后才发 | 取消定时器 |
 * | **run**（立即执行 + 反向） | 可逆的操作：批量改归属 | 立刻发请求并刷新 | 按原值再提交一次 |
 *
 * 判断依据只有一条：**能不能用一次请求还原**。
 * 能还原就别拖着 —— 用户想立刻看到结果；不能还原才延后。
 *
 * ## 两个容易做错的地方
 *
 * ### 1. 定时器必须挂在模块级，不能跟着组件走
 *
 * 如果 `setTimeout` 写在组件作用域里，用户点完删除立刻切到别的页面，
 * 组件卸载 → 定时器被清 → **请求永远不会发出**。
 * 用户的认知是"我已经删了"，实际是"既没删、也没提示"。
 * 所以待执行队列放在模块顶层，组件卸载不影响它。
 *
 * ### 2. 关标签页要尽量补发
 *
 * 5 秒内关掉浏览器同样会丢。`pagehide` 时抢发一次，属于 best-effort ——
 * 发不出去也不算错误，只是回到"没删"的状态。
 *
 * ## 用法
 *
 * ```ts
 * const undoable = useUndoable();
 *
 * // 不可逆：延后 5 秒才真发请求
 * undoable.hold({
 *   key: `draft:${draft.id}`,
 *   message: `已删除《${draft.title}》`,
 *   commit: () => apiDeletePaper(draft.id),
 *   onCommitError: (e) => ElMessage.error(messageOf(e, "删除失败")),
 * });
 *
 * // 可逆：立刻执行，撤销时反向提交
 * undoable.run({
 *   key: `batch:${ids.join(",")}`,
 *   message: `已把 ${n} 篇移到「${label}」`,
 *   onUndo: () => apiBatchSetProject(ids, oldProjectId),
 * });
 * ```
 */
import { h } from "vue";
import { ElMessage } from "element-plus";

/** 撤销窗口（毫秒）。计划表定 5 秒。 */
export const UNDO_WINDOW_MS = 5000;

/** 一条"已登记、等待撤销窗口结束"的记录 */
interface HeldAction {
  key: string;
  timer: ReturnType<typeof setTimeout>;
  /** 窗口结束时执行；`run` 模式不需要（正向已完成），给 noop */
  commit: () => Promise<unknown> | unknown;
  onCommitError?: (error: unknown) => void;
  onCommitted?: () => void;
  /** 撤销时执行：`hold` = 取消（commit 不发）；`run` = 反向请求 */
  onUndo?: () => Promise<unknown> | unknown;
  settled: boolean;
}

/** 模块级队列：组件卸载不影响其中的定时器 */
const pending = new Map<string, HeldAction>();

/** 窗口到期：提交（`hold` 模式）或什么也不做（`run` 模式） */
async function commitNow(key: string): Promise<void> {
  const item = pending.get(key);
  if (!item || item.settled) return;
  item.settled = true;
  pending.delete(key);
  clearTimeout(item.timer);
  try {
    await item.commit();
    item.onCommitted?.();
  } catch (error) {
    item.onCommitError?.(error);
  }
}

/** 用户点撤销 */
async function undoNow(key: string): Promise<boolean> {
  const item = pending.get(key);
  if (!item || item.settled) return false;
  item.settled = true;
  pending.delete(key);
  clearTimeout(item.timer);
  try {
    await item.onUndo?.();
    return true;
  } catch {
    // 反向请求失败：正向已经发生，只能如实说没撤回来
    ElMessage.error("撤销没成功，请手动改回去");
    return false;
  }
}

/**
 * 立刻提交全部待办。给 `pagehide` 用 —— 遍历不等 `await`，
 * 浏览器会在页面销毁前尽量把请求发出去。
 */
export function flushUndoable(): void {
  for (const key of [...pending.keys()]) void commitNow(key);
}

/** 是否有待办（测试/调试用） */
export function pendingCount(): number {
  return pending.size;
}

export interface HoldOptions {
  /** 同一目标用同一个 key，重复调用会先把上一次提交掉 */
  key: string;
  /** toast 正文，如「已删除《…》」 */
  message: string;
  /** 撤销成功后的提示 */
  undoneMessage?: string;
  /** 窗口到期才执行的请求（不可逆操作） */
  commit: () => Promise<unknown> | unknown;
  onCommitError?: (error: unknown) => void;
  onCommitted?: () => void;
  windowMs?: number;
}

export interface RunOptions {
  key: string;
  message: string;
  undoneMessage?: string;
  /** 撤销时执行的反向请求（可逆操作） */
  onUndo: () => Promise<unknown> | unknown;
  windowMs?: number;
}

function showToast(key: string, message: string, undoneMessage: string | undefined, windowMs: number) {
  const undo = (): void => {
    void undoNow(key).then((ok) => {
      if (ok) {
        ElMessage.closeAll();
        if (undoneMessage) ElMessage.info(undoneMessage);
      }
    });
  };

  // ElMessage 的 message 接受 VNode，用它塞一个按钮。
  // `dangerouslyUseHTMLString` 也能做，但那会把字符串当 HTML 解析，
  // 而 message 里含文献/论文标题（用户数据），不能冒这个险。
  ElMessage({
    message: h("span", { class: "undo-toast" }, [
      h("span", message),
      h(
        "button",
        { class: "undo-toast__btn", type: "button", onClick: undo },
        "撤销",
      ),
    ]),
    type: "success",
    duration: windowMs,
    showClose: false,
  });
}

export function useUndoable() {
  /** 登记一条记录并起定时器 */
  function register(item: HeldAction, message: string, undoneMessage: string | undefined, windowMs: number) {
    if (pending.has(item.key)) void commitNow(item.key);
    pending.set(item.key, item);
    showToast(item.key, message, undoneMessage, windowMs);
    return { undo: () => void undoNow(item.key) };
  }

  /** 不可逆操作：延后提交 */
  function hold(options: HoldOptions): { undo: () => void } {
    const { key, message, undoneMessage, windowMs = UNDO_WINDOW_MS } = options;
    const timer = setTimeout(() => void commitNow(key), windowMs);
    return register(
      {
        key, timer,
        commit: options.commit,
        onCommitError: options.onCommitError,
        onCommitted: options.onCommitted,
        onUndo: undefined,          // hold 的撤销 = 不发请求
        settled: false,
      },
      message, undoneMessage, windowMs,
    );
  }

  /** 可逆操作：正向已完成，撤销跑反向请求 */
  function run(options: RunOptions): { undo: () => void } {
    const { key, message, undoneMessage, windowMs = UNDO_WINDOW_MS } = options;
    const timer = setTimeout(() => void commitNow(key), windowMs);
    return register(
      {
        key, timer,
        commit: () => undefined,    // 正向已发生，窗口到期无需再做事
        onUndo: options.onUndo,
        settled: false,
      },
      message, undoneMessage, windowMs,
    );
  }

  return { hold, run, flush: flushUndoable, pendingCount };
}

/** 有待办时在页面卸载前抢发一次（best-effort） */
if (typeof window !== "undefined") {
  window.addEventListener("pagehide", flushUndoable);
}
