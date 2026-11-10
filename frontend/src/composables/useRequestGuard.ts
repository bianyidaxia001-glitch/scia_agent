import { readonly, ref } from "vue";

/**
 * 请求序号守卫：只采纳「最后一次发起」的那次响应。
 *
 * 解决的是一个很常见但很难复现的问题——**响应乱序覆盖**：
 * 用户在搜索框里连打几个字，或快速翻页，会并发发出多个请求；
 * 先发的请求如果更慢，就会在稍后到达并把新结果覆盖成旧数据。
 * 表现是「筛选条件明明换了，列表却是上一次的内容」。
 *
 * 用法（保持调用处直白，不做隐式包装）：
 *
 * ```ts
 * const guard = useRequestGuard();
 *
 * async function load(): Promise<void> {
 *   const token = guard.next();
 *   loading.value = true;
 *   try {
 *     const page = await apiList(params);
 *     if (!guard.isCurrent(token)) return;   // 已有更新的请求，丢弃本次结果
 *     rows.value = page.items;
 *   } finally {
 *     if (guard.isCurrent(token)) loading.value = false;
 *   }
 * }
 * ```
 *
 * 设计取舍：
 * - 没有用 AbortController 主动取消请求。取消需要把 signal 一路透传到 axios，
 *   而且服务端已经在执行查询，取消省不下多少；「丢弃过期响应」已经足够正确。
 * - `isCurrent` 在 finally 里也要判：否则先发的请求结束时会提前把 loading 置 false，
 *   让仍在进行的最新请求失去加载态。
 */
export function useRequestGuard() {
  const sequence = ref(0);

  return {
    /** 发起一次新请求：递增序号并返回本次的令牌。 */
    next(): number {
      sequence.value += 1;
      return sequence.value;
    },
    /** 本次令牌是否仍是最新的一次请求。 */
    isCurrent(token: number): boolean {
      return token === sequence.value;
    },
    /** 只读序号，供调试或「是否有请求在飞」这类衍生状态使用。 */
    sequence: readonly(sequence),
  };
}
