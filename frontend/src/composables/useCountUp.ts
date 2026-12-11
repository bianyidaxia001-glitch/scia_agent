import { onScopeDispose, ref, watch, type Ref } from "vue";

/**
 * 数字滚动：源值从 null（未加载）变为数字，或数字变化时，
 * 用 rAF 在 duration 毫秒内从当前显示值缓动到目标值。
 * 演示场景保守实现：只做线性插值 + ease-out，无第三方依赖。
 */
export function useCountUp(
  source: Ref<number | null>,
  duration = 400,
): Ref<number | null> {
  const display = ref<number | null>(source.value);
  let raf = 0;

  function stop(): void {
    if (raf !== 0) {
      cancelAnimationFrame(raf);
      raf = 0;
    }
  }

  watch(source, (target, prev) => {
    stop();
    if (target === null) {
      display.value = null;
      return;
    }
    const from = typeof prev === "number" ? prev : 0;
    const start = performance.now();
    const step = (now: number): void => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3); // ease-out cubic
      display.value = Math.round(from + (target - from) * eased);
      if (t < 1) {
        raf = requestAnimationFrame(step);
      } else {
        raf = 0;
      }
    };
    raf = requestAnimationFrame(step);
  });

  /* 用 `onScopeDispose` 而不是 `onBeforeUnmount`（2026-12-11）。
   *
   * ## 为什么
   *
   * `onBeforeUnmount` **要求当前有组件实例**。composable 被一个不挂组件的
   * `effectScope` 调用时（单测正是这样），它拿不到实例 —— Vue 打警告后
   * **静默不注册**，清理逻辑等于不存在。而清理的是 rAF：漏掉会让动画
   * 在组件销毁后继续跑，每帧写一个已销毁的 ref。
   *
   * `onScopeDispose` 是 composable 的官方清理钩子，语义是「当前 scope 停止时」。
   * 组件 setup 里的 scope 就是组件 scope，所以**生产中行为完全等价**；
   * 而在裸 `effectScope()` 里也能正常工作 —— 测试里那条「卸载后不再写
   * 已销毁的 ref」才真的在测清理，而不是测一个没注册的回调。
   *
   * ## 这不是「为测试改生产代码」
   *
   * 改的是「清理挂在哪」这个实现细节，对外行为不变，且修掉了一个真实缺陷：
   * 原写法在被非组件上下文复用时清理失效。测试只是把它暴露出来。 */
  onScopeDispose(stop);
  return display;
}
