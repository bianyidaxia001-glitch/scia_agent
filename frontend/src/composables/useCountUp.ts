import { onBeforeUnmount, ref, watch, type Ref } from "vue";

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

  onBeforeUnmount(stop);
  return display;
}
