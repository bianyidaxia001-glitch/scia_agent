import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/**
 * 可撤销操作（P3-⑱）。
 *
 * 这套逻辑的失败模式很隐蔽：撤销按钮点了没反应、或者 5 秒后请求悄悄没发 ——
 * 两种都不会报错，只是数据悄悄地没变 / 变了。所以必须用假定时器把时间轴钉住。
 *
 * 钉住四件事：
 * 1. `hold`：窗口内不发请求，到期才发；
 * 2. `hold`：点了撤销就**永远不发**（不是发出去再撤回 —— 硬删除撤不回）；
 * 3. `run`：正向已完成，撤销跑反向请求；
 * 4. 同一 key 重复登记：先提交上一次，不留两个定时器抢同一份数据。
 */

// ElMessage 会往 DOM 里挂节点，单测里不需要，直接打桩
const messages: { type?: string; text: string }[] = [];
vi.mock("element-plus", () => {
  const ElMessage = (opts: any) => {
    // message 是 VNode，取它的 children 拼个字符串方便断言
    const kids = opts?.message?.children;
    const text = Array.isArray(kids)
      ? kids.map((c: any) => (typeof c === "string" ? c : c?.children ?? "")).join("")
      : String(opts?.message ?? "");
    messages.push({ type: opts?.type, text });
  };
  (ElMessage as any).closeAll = () => undefined;
  (ElMessage as any).error = (t: string) => messages.push({ type: "error", text: t });
  (ElMessage as any).info = (t: string) => messages.push({ type: "info", text: t });
  (ElMessage as any).success = (t: string) => messages.push({ type: "success", text: t });
  return { ElMessage };
});

const { useUndoable, UNDO_WINDOW_MS, pendingCount } = await import(
  "@/composables/useUndoable"
);

describe("useUndoable", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    messages.length = 0;
    // 清掉上一条用例可能残留的待办
    useUndoable().flush();
    vi.runOnlyPendingTimers();
  });

  afterEach(() => {
    useUndoable().flush();
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
  });

  it("hold：窗口内不发请求，到期才发", async () => {
    const commit = vi.fn();
    useUndoable().hold({ key: "d1", message: "已删除《甲》", commit });

    await vi.advanceTimersByTimeAsync(UNDO_WINDOW_MS - 100);
    expect(commit).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(200);
    expect(commit).toHaveBeenCalledTimes(1);
    expect(pendingCount()).toBe(0);
  });

  it("hold：点撤销后请求永远不发（硬删除撤不回，只能不发）", async () => {
    const commit = vi.fn();
    const handle = useUndoable().hold({ key: "d2", message: "已删除《乙》", commit });

    await vi.advanceTimersByTimeAsync(1000);   // 用户在第 1 秒点了撤销
    handle.undo();

    await vi.advanceTimersByTimeAsync(UNDO_WINDOW_MS * 2);
    expect(commit).not.toHaveBeenCalled();
    expect(pendingCount()).toBe(0);
  });

  it("run：正向已完成，撤销跑反向请求而不是发正向请求", async () => {
    const onUndo = vi.fn();
    const handle = useUndoable().run({
      key: "b1",
      message: "已把 3 篇移到「缺陷」",
      onUndo,
    });

    handle.undo();
    await vi.runOnlyPendingTimersAsync();

    expect(onUndo).toHaveBeenCalledTimes(1);
    expect(pendingCount()).toBe(0);
  });

  it("run：不撤销时反向请求不会被触发", async () => {
    const onUndo = vi.fn();
    useUndoable().run({ key: "b2", message: "已移动", onUndo });

    await vi.advanceTimersByTimeAsync(UNDO_WINDOW_MS + 50);
    expect(onUndo).not.toHaveBeenCalled();
  });

  it("同一 key 重复登记：先把上一次提交，不留两个定时器", async () => {
    const first = vi.fn();
    const second = vi.fn();
    const u = useUndoable();

    u.hold({ key: "same", message: "第一次", commit: first });
    u.hold({ key: "same", message: "第二次", commit: second });

    // 第二次登记时第一次应立刻提交
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(UNDO_WINDOW_MS + 50);
    expect(second).toHaveBeenCalledTimes(1);
  });

  it("flush：页面卸载前把待办全部发出去", async () => {
    const a = vi.fn();
    const b = vi.fn();
    const u = useUndoable();
    u.hold({ key: "f1", message: "a", commit: a });
    u.hold({ key: "f2", message: "b", commit: b });

    u.flush();
    await vi.runOnlyPendingTimersAsync();

    expect(a).toHaveBeenCalledTimes(1);
    expect(b).toHaveBeenCalledTimes(1);
  });

  it("撤销句柄在窗口过期后无效（不能把已提交的再撤一次）", async () => {
    const commit = vi.fn();
    const handle = useUndoable().hold({ key: "late", message: "x", commit });

    await vi.advanceTimersByTimeAsync(UNDO_WINDOW_MS + 50);
    expect(commit).toHaveBeenCalledTimes(1);

    handle.undo();
    await vi.runOnlyPendingTimersAsync();
    // 仍然是 1 次，撤销无副作用
    expect(commit).toHaveBeenCalledTimes(1);
  });
});
