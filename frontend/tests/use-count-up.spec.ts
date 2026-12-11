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

/**
 * 在 effect scope 里创建。
 *
 * 注释原来写的是「才能触发 onBeforeUnmount 的生命周期语义」—— **错**：
 * `effectScope` 不提供组件实例，`onBeforeUnmount` 在它里面拿不到实例、
 * 打一条警告后静默不注册。所以清理逻辑现在是 `onScopeDispose`（见 composable），
 * 而 `effectScope` 正好是它的原生上下文。
 *
 * `duration` 可调：测清理需要一段**跑不完**的动画，否则动画在 stop 之前
 * 就结束了，清理有没有生效看不出差别。
 */
function mountCounter(initial: number | null, duration = 100) {
  const source = ref<number | null>(initial);
  const scope = effectScope();
  const display = scope.run(() => useCountUp(source, duration))!;
  return { source, display, scope };
}

describe("useCountUp", () => {
  beforeEach(() => {
    /* 用假 rAF：真 rAF 在 jsdom 里依赖 16ms 心跳，测试会变慢且不稳定。
     *
     * ## ⚠️ `cancelAnimationFrame` 必须**真的能取消**（2026-12-11）
     *
     * 原来它是 `() => undefined` —— 空实现。于是「动画被停下」这件事
     * 在测试里**根本无法观测**：已经排进 setTimeout 的回调照样会跑。
     * 底下那条「卸载后不再写已销毁的 ref」因此永远通过，
     * 哪怕把 `onScopeDispose(stop)` 整行注掉（实测：注掉后 5 条仍全绿）。
     *
     * 现在把「已排队的帧」记在 `pending` 里，cancel 真的 clearTimeout。
     * 这样清理生效与不生效才有可观测的差别。 */
    let now = 0;
    const pending = new Map<number, ReturnType<typeof setTimeout>>();
    let seq = 1;
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      now += 20;
      const id = seq++;
      pending.set(
        id,
        setTimeout(() => {
          pending.delete(id);
          cb(now);
        }, 0),
      );
      return id;
    });
    vi.stubGlobal("cancelAnimationFrame", (id: number) => {
      const timer = pending.get(id);
      if (timer !== undefined) {
        clearTimeout(timer);
        pending.delete(id);
      }
    });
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
    /* ## 旧版是假绿，记下来
     *
     * 原断言：`expect(typeof snapshot === "number" || snapshot === null).toBe(true)`
     * —— `snapshot` 取自 `display.value`，它**只可能**是 number 或 null。
     * 这个断言恒真，所以无论清理有没有注册都通过。
     * 实测：把 `onScopeDispose(stop)` 注掉，5 条测试照样全绿。
     *
     * ## 现在怎么测才有效
     *
     * ① 动画 duration 拉长到 10 秒（跑不完），保证 stop 的时候它**还在跑**；
     * ② 跑几帧拿到一个中间值；
     * ③ stop 之后等足够久，断言值**冻结在中间值**。
     *    若清理缺失，rAF 会继续推进 —— 值会变，测试红。 */
    const { source, display, scope } = mountCounter(null, 10000);

    source.value = 100;
    await nextTick();
    // 让动画真的跑起来几帧
    await new Promise((resolve) => setTimeout(resolve, 40));

    const mid = display.value;
    // 前置条件：必须真的在中间态，否则这条测试什么都没验到
    expect(typeof mid).toBe("number");
    expect(mid).toBeGreaterThan(0);
    expect(mid).toBeLessThan(100);

    scope.stop();

    const frozen = display.value;
    await new Promise((resolve) => setTimeout(resolve, 150));

    // 清理生效 → 冻结；清理缺失 → rAF 继续把值推向 100
    expect(display.value).toBe(frozen);
  });
});
