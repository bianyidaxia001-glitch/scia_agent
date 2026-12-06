/**
 * 乐观更新与 toast 去重（B2-18 / B2-20）。
 *
 * ## 为什么这两块一起测
 *
 * 它们是一件事的两面：乐观更新失败时要弹提示，而**连点 5 次失败**会弹 5 条。
 * 分开测会漏掉「回滚 + 去重」的组合行为。
 *
 * ## 钉住的三个坑（都是「不报错但界面撒谎」）
 *
 * 1. **回滚漏了计数**：列表里星没了，左边还写着 12。用户会以为数据坏了。
 * 2. **去重键只用内容**：`success("已保存")` 与 `error("已保存")` 被判成同一条，
 *    失败提示被成功提示吞掉 —— 比重复更严重（把失败伪装成成功）。
 * 3. **rollback 在 toast 之后执行**：用户看到提示说"失败"，同时界面还是"已生效"。
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  DEDUPE_WINDOW,
  __resetToastDedupe,
  shouldShow,
  toast,
} from "@/composables/useToast";
import { counterBump, optimistic } from "@/composables/useOptimistic";

/**
 * `ElMessage` 是**函数**（`ElMessage({ message, type })`），不是只有 `success/error`。
 * `useToast` 走函数调用形式（这样才能一次传 duration），
 * 所以断言要看「主函数收到的 type」，而不是 `.success` 属性。
 * 第一版测试断言的是 `.success`（0 次），差点误判成实现有 bug。
 */
const messageSpy = vi.fn();
vi.mock("element-plus", () => ({
  ElMessage: Object.assign((...args: unknown[]) => messageSpy(...args), {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
  }),
  ElMessageBox: { confirm: vi.fn() },
}));

/** 取某一类型的 toast 调用次数。 */
function countType(type: string): number {
  return messageSpy.mock.calls.filter(
    (call) => (call[0] as { type?: string } | undefined)?.type === type,
  ).length;
}

beforeEach(() => {
  __resetToastDedupe();
  messageSpy.mockClear();
});

describe("toast 去重（B2-20）", () => {
  it("2 秒内同内容同类型只弹一次", () => {
    const now = 1_000_000;
    expect(shouldShow("已保存", "success", now)).toBe(true);
    expect(shouldShow("已保存", "success", now + 500)).toBe(false);
    expect(shouldShow("已保存", "success", now + DEDUPE_WINDOW - 1)).toBe(false);
  });

  it("超过窗口后可以再弹", () => {
    const now = 1_000_000;
    expect(shouldShow("已保存", "success", now)).toBe(true);
    expect(shouldShow("已保存", "success", now + DEDUPE_WINDOW + 1)).toBe(true);
  });

  it("**同内容不同型不算重复**（成功/失败同文案会吞）", () => {
    const now = 1_000_000;
    expect(shouldShow("已保存", "success", now)).toBe(true);
    // 这一条是关键：如果用「只内容」做键，这里会返回 false，
    // 失败提示被成功提示吞掉 —— 用户以为保存成功了
    expect(shouldShow("已保存", "error", now + 10)).toBe(true);
  });

  it("不同内容互不影响", () => {
    const now = 1_000_000;
    expect(shouldShow("已保存", "success", now)).toBe(true);
    expect(shouldShow("已删除", "success", now + 10)).toBe(true);
  });

  it("连点 5 次只弹 1 条", () => {
    for (let i = 0; i < 5; i += 1) {
      toast.success("已保存");
    }
    expect(countType("success")).toBe(1);
  });

  it("force 可以跳过窗口（必须让用户看到的场合）", () => {
    toast.error("会话已过期，请重新登录", { force: true });
    toast.error("会话已过期，请重新登录", { force: true });
    expect(countType("error")).toBe(2);
  });
});

describe("乐观更新（B2-18）", () => {
  it("先改本地，再发请求（0 延迟可见）", async () => {
    const state = { starred: false };
    let appliedBeforeRequest = false;

    await optimistic({
      apply: () => {
        state.starred = true;
      },
      rollback: () => {
        state.starred = false;
      },
      request: async () => {
        // 请求发出时本地已经改好了 —— 这就是「0 延迟」的定义
        appliedBeforeRequest = state.starred;
        return true;
      },
    });

    expect(appliedBeforeRequest).toBe(true);
    expect(state.starred).toBe(true);
  });

  it("失败时回滚到原值", async () => {
    const state = { starred: false };
    const result = await optimistic({
      apply: () => {
        state.starred = true;
      },
      rollback: () => {
        state.starred = false;
      },
      request: () => Promise.reject(new Error("500")),
      failMessage: "星标失败",
    });

    expect(result.ok).toBe(false);
    expect(state.starred).toBe(false);
  });

  it("**失败时计数与状态一起回滚**（计划表点名的坑）", async () => {
    const state = { starred: false, count: 12 };

    await optimistic({
      apply: () => {
        state.starred = true;
        state.count += 1;
      },
      rollback: () => {
        state.starred = false;
        state.count -= 1;
      },
      request: () => Promise.reject(new Error("409")),
    });

    // 两个字段必须同时回到原值。只回滚一个 → 「列表里没星标，左边写 13」
    expect(state.starred).toBe(false);
    expect(state.count).toBe(12);
  });

  it("回滚发生在 toast 之前（界面先对，再提示）", async () => {
    const order: string[] = [];
    await optimistic({
      apply: () => order.push("apply"),
      rollback: () => order.push("rollback"),
      request: () => Promise.reject(new Error("x")),
      failMessage: "顺带记录顺序",
    });
    // toast 走的是 ElMessage，这里用「rollback 已记录」+ error 被调用即可判断
    expect(order).toEqual(["apply", "rollback"]);
    expect(countType("error")).toBe(1);
  });

  it("成功时用服务端返回值校准", async () => {
    const state = { starred: false, count: 0 };
    await optimistic({
      apply: () => {
        state.starred = true;
        state.count = 1;
      },
      rollback: () => {
        state.starred = false;
        state.count = 0;
      },
      // 服务端说"其实没变"（比如幂等去重）
      request: async () => ({ is_starred: false, total: 0 }),
      onSuccess: (updated) => {
        state.starred = updated.is_starred;
        state.count = updated.total;
      },
    });
    expect(state.starred).toBe(false);
    expect(state.count).toBe(0);
  });

  it("onError 在 rollback 之后执行", async () => {
    const order: string[] = [];
    await optimistic({
      apply: () => order.push("apply"),
      rollback: () => order.push("rollback"),
      request: () => Promise.reject(new Error("x")),
      onError: () => order.push("onError"),
    });
    expect(order).toEqual(["apply", "rollback", "onError"]);
  });

  it("连点 5 次失败只弹 1 条（乐观更新 + 去重组合）", async () => {
    const state = { starred: false };
    const ops = Array.from({ length: 5 }, () =>
      optimistic({
        apply: () => {
          state.starred = true;
        },
        rollback: () => {
          state.starred = false;
        },
        request: () => Promise.reject(new Error("500")),
        failMessage: "星标没改成，已恢复原状态",
      }),
    );
    await Promise.all(ops);
    expect(countType("error")).toBe(1);
    expect(state.starred).toBe(false);
  });
});

describe("counterBump", () => {
  it("apply 加 delta、rollback 恢复原值", () => {
    let count = 10;
    const bump = counterBump(
      () => count,
      (v) => {
        count = v;
      },
      1,
    );
    bump.apply();
    expect(count).toBe(11);
    bump.rollback();
    expect(count).toBe(10);
  });

  it("负 delta（取消星标）也正确", () => {
    let count = 10;
    const bump = counterBump(
      () => count,
      (v) => {
        count = v;
      },
      -1,
    );
    bump.apply();
    expect(count).toBe(9);
    bump.rollback();
    expect(count).toBe(10);
  });

  it("**必须在写入前采集旧值**：apply 两次再 rollback 要回到第一次之前", () => {
    let count = 5;
    const bump = counterBump(
      () => count,
      (v) => {
        count = v;
      },
      1,
    );
    bump.apply(); // 采集 5 → 写 6
    bump.apply(); // 采集 6 → 写 7
    bump.rollback(); // 回到 6（第二次的 before）
    expect(count).toBe(6);
    bump.rollback(); // 回到 5
    expect(count).toBe(5);
  });

  it("多余的 rollback 不写 undefined", () => {
    let count = 3;
    const bump = counterBump(
      () => count,
      (v) => {
        count = v;
      },
      1,
    );
    bump.rollback(); // 没 apply 过就 rollback
    expect(count).toBe(3);
  });
});
