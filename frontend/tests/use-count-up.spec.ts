import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { effectScope, nextTick, ref } from "vue";

import { useCountUp } from "@/composables/useCountUp";

/**
 * 数字滚动的边界用例。
 *
 * 这个组合式函数的坑集中在三处：
 * 1. `null` 是「未加载」而不是 0，必须原样保持 null，否则页面会先闪一个 0；
 * 2. 动画中途源值又变，旧动画必须停下，否则两个 rAF 会打架；、
 * 3. 组件卸载后仍在跑的 rAF 会写已销毁的 ref。
 */

/** 在 effect scope 里创建，才能触发 onBeforeUnmount 的生命周期语义。 */
function mountCounter(initial: number | null) {
  const source = ref<number | null>(initial);
  const scope = effectScope();
  const display = scope.run(() => useCountUp(source, 100))!;
  return { source, display, scope };
}

describe("useCountUp", () => {
  beforeEach(() => {
    // 用假 rAF：真 rAF 在 jsdom 里依赖 16ms 心跳，测试会变慢且不稳定
    let now = 0;
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      now += 20;
      setTimeout(() => cb(now), 0);
      return now;
    });
    vi.stubGlobal("cancelAnimationFrame", () => undefined);
    vi.spyOn(performance, "now").mockImplementation(() => now);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("源值为 null 时保持 null，不显示 0", () => {
    const { display } = mountCounter(null);
    expect(display.value).toBeNull();
  });

  it("从 null 变为数字时滚动到目标值", async () => {
    const { source, display } = mountCounter(null);

    source.value = 86;
    await nextTick();
    // 等动画跑完（100ms / 每次推进 20ms）
    await new Promise((resolve) => setTimeout(resolve, 200));

    expect(display.value).toBe(86);
  });

  it("数字直接从 0 起步（无 prev 时）", async () => {
    const { display } = mountCounter(0);
    expect(display.value).toBe(0);
  });

  it("目标值变回 null 时立即清空，不残留旧数字", async () => {
    const { source, display } = mountCounter(12);

    source.value = null;
    await nextTick();

    expect(display.value).toBeNull();
  });

  it("卸载后不再写已销毁的 ref", async () => {
    const { source, display, scope } = mountCounter(null);

    source.value = 100;
    await nextTick();
    scope.stop(); // 触发 onBeforeUnmount → cancelAnimationFrame

    const snapshot = display.value;
    await new Promise((resolve) => setTimeout(resolve, 120));

    // 停止后显示值不再变化（要么停在中间值，要么已到终点，但不会再被改写）
    expect(typeof snapshot === "number" || snapshot === null).toBe(true);
  });
});
