/**
 * 乐观更新（B2-18，2026-12-04）。
 *
 * ## 它解决什么
 *
 * 点一下星标，要等一次网络往返（本机 30ms、校园网可能 800ms）才变色。
 * 用户在这段时间里看到的是「没反应」，于是**再点一次** —— 两次请求，
 * 一次设 true、一次设 false，最终状态取决于谁后到。
 *
 * 乐观更新：先改本地（立刻可见），再发请求；失败就回滚。
 *
 * ## 为什么回滚要连「计数」一起回滚（计划表点名）
 *
 * 星标会把侧栏「星标 12」这个数字改掉。如果只回滚 `row.is_starred`
 * 而忘了 `starCount`，失败后会出现「列表里没有星标，但侧栏写着 12」——
 * 数字对不上比「点不动」更让人困惑，因为用户会以为数据坏了。
 *
 * 所以本模块的回滚单位是**一次快照**：调用方给出「改了哪些字段」，
 * 快照记下这些字段的旧值，回滚按旧值写回。计数也是一样的字段，一起交进来。
 *
 * ## 为什么不做「队列 + 重试」
 *
 * 乐观更新的失败大多是**权限 / 数据已变**（409、403），不是网络抖动。
 * 自动重试只会把同一个错误再撞一遍。失败就回滚 + 提示一次，让用户知道真实状态。
 *
 * ## 用法
 *
 * ```ts
 * await optimistic({
 *   apply: () => { row.is_starred = next; starCount.value += next ? 1 : -1; },
 *   rollback: () => { row.is_starred = !next; starCount.value -= next ? 1 : -1; },
 *   request: () => apiUpdateDocument(row.id, { is_starred: next }),
 *   onSuccess: (updated) => { row.is_starred = updated.is_starred; },
 *   failMessage: "星标失败",
 * });
 * ```
 */

import { toast } from "@/composables/useToast";

export interface OptimisticOptions<T> {
  /** 立刻改本地状态（这一步的耗时必须是 0：只改内存，不发请求） */
  apply: () => void;
  /** 失败时把本地状态改回去。**必须连计数/徽章一起回滚** */
  rollback: () => void;
  /** 真正发出去的请求 */
  request: () => Promise<T>;
  /** 成功：用服务端返回值校准本地（服务端可能做了额外处理，如去重后条数不同） */
  onSuccess?: (result: T) => void;
  /** 失败提示文案 */
  failMessage?: string;
  /**
   * 失败时的额外处理（如关闭刚乐观打开的面板）。
   * 在 rollback 之后执行。
   */
  onError?: (error: unknown) => void;
}

export interface OptimisticResult<T> {
  ok: boolean;
  result?: T;
  error?: unknown;
}

/**
 * 执行一次乐观更新。
 *
 * 返回值而不是抛异常：调用方多半只想知道「成不成」，
 * 不想为每个乐观操作写一遍 try/catch。
 */
export async function optimistic<T>(
  options: OptimisticOptions<T>,
): Promise<OptimisticResult<T>> {
  // 1) 先改本地 —— 这是「0 延迟可见」的唯一来源
  options.apply();

  try {
    const result = await options.request();
    options.onSuccess?.(result);
    return { ok: true, result };
  } catch (error) {
    // 2) 失败：先回滚状态，再提示。
    //    顺序不能反 —— 先弹提示的话，用户看到提示的同时界面还是"已生效"的样子，
    //    会产生「提示说失败，但它明明变绿了」的错乱。
    options.rollback();
    options.onError?.(error);
    // 用去重 toast（B2-20）：连点 5 次失败只弹 1 条，不会盖住页面
    toast.error(options.failMessage ?? "操作失败，已恢复原状态");
    return { ok: false, error };
  }
}

/**
 * 计数类字段的辅助：给出 ±1 的成对 apply / rollback。
 *
 * 单独抽出来是因为「忘了回滚计数」是 B2-18 点名的坑，
 * 而写成一对函数后就很难漏：两个参数必须一起给。
 *
 * ```ts
 * const bump = counterBump(() => starCount, (v) => { starCount.value = v; }, +1);
 * await optimistic({ apply: bump.apply, rollback: bump.rollback, ... });
 * ```
 */
export function counterBump(
  read: () => number,
  write: (value: number) => void,
  delta: number,
): { apply: () => void; rollback: () => void } {
  /**
   * **用栈存旧值，不能用单个变量**。
   *
   * 单个变量的缺陷在并发下暴露：用户连点两次星标 → apply 两次，
   * 第二次的 `before` 覆盖第一次的 → 两次 rollback 都回到同一个值，
   * 计数最终多了或少了一个。而「连点」恰好是乐观更新最想解决的场景。
   *
   * 栈（LIFO）对应「后进先出」的回滚顺序，与调用方的 await 顺序一致。
   */
  const stack: number[] = [];
  return {
    apply: () => {
      // **必须在写入前采集旧值**：写完再读就是新值了
      const before = read();
      stack.push(before);
      write(before + delta);
    },
    rollback: () => {
      const before = stack.pop();
      // 没有可回滚的（重复调 rollback）：保持现值，不要写 undefined
      if (before !== undefined) {
        write(before);
      }
    },
  };
}
