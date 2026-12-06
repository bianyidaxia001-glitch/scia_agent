/**
 * 任务轮询（B2-8）。
 *
 * ## 为什么这几条必须钉死
 *
 * 轮询写错的三种形态，全都不会报错、只会让界面"看起来卡了"：
 *
 * 1. **请求叠加**：用 `setInterval` 不等返回就发下一次。后端慢时第 3 次的响应
 *    比第 1 次先到，进度会**跳回去**（用户看到 5/6 变成 3/6）。
 * 2. **终态不停**：任务已 succeeded 还在每 1.5s 打接口，5 个用户 5 分钟就是
 *    1000 次无用请求，而且后端要为此扫表。
 * 3. **卸载不停 / 不中断在途请求**：切页后仍在打接口，若响应写回状态，
 *    就是往已卸载的组件上写数据。
 *
 * 这里用假时钟（`vi.useFakeTimers`）+ 可控的 api 桩，把三种形态都钉住。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { POLL_INTERVAL, formatElapsed, jobErrorHint, watchJob } from "@/composables/useJob";
import type { Job } from "@/types/api";

/** 造一个任务快照。默认「运行中」。 */
function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-1",
    kind: "review",
    status: "running",
    title: "生成文献综述：增材制造",
    stage: "正在生成正文",
    progress_current: 4,
    progress_total: 5,
    result_ref: null,
    result_meta: null,
    error: null,
    error_code: null,
    cancel_requested: false,
    started_at: "2026-12-04T07:30:00Z",
    finished_at: null,
    created_at: "2026-12-04T07:30:00Z",
    elapsed_seconds: 38,
    ...overrides,
  };
}

const getJob = vi.fn();
const cancelJob = vi.fn();

vi.mock("@/api/jobs", () => ({
  apiGetJob: (...args: unknown[]) => getJob(...args),
  apiCancelJob: (...args: unknown[]) => cancelJob(...args),
}));

beforeEach(() => {
  vi.useFakeTimers();
  getJob.mockReset();
  cancelJob.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("watchJob", () => {
  it("首次立即拉一次，之后按 POLL_INTERVAL 递归排下一次", async () => {
    getJob.mockResolvedValue(makeJob({ progress_current: 1 }));

    const w = watchJob("job-1", undefined, { autoStopOnUnmount: false });
    // 第一次是同步发起的（不等 1.5s），需要把微任务跑完
    await vi.advanceTimersByTimeAsync(0);
    expect(getJob).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(POLL_INTERVAL);
    expect(getJob).toHaveBeenCalledTimes(2);

    await vi.advanceTimersByTimeAsync(POLL_INTERVAL);
    expect(getJob).toHaveBeenCalledTimes(3);

    w.stop();
  });

  it("请求未返回时不会叠加下一次（setTimeout 递归，不是 setInterval）", async () => {
    // 第一次请求永远不 resolve，模拟后端卡住
    let release: (job: Job) => void = () => {};
    getJob.mockImplementationOnce(
      () => new Promise<Job>((resolve) => { release = resolve; }),
    );

    const w = watchJob("job-1", undefined, { autoStopOnUnmount: false });
    await vi.advanceTimersByTimeAsync(0);
    expect(getJob).toHaveBeenCalledTimes(1);

    // 卡住期间推进 10 个周期：不能发新请求
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL * 10);
    expect(getJob).toHaveBeenCalledTimes(1);

    // 放行后才会排下一次
    getJob.mockResolvedValue(makeJob());
    release(makeJob({ progress_current: 2 }));
    await vi.advanceTimersByTimeAsync(0);
    expect(getJob).toHaveBeenCalledTimes(1); // 还没到下一个周期
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL);
    expect(getJob).toHaveBeenCalledTimes(2);

    w.stop();
  });

  it("终态停止轮询，并只回调一次 onDone", async () => {
    getJob.mockResolvedValue(
      makeJob({ status: "succeeded", progress_current: 5, result_ref: "r-1" }),
    );

    const done = vi.fn();
    const w = watchJob("job-1", done, { autoStopOnUnmount: false });
    await vi.advanceTimersByTimeAsync(0);

    expect(done).toHaveBeenCalledTimes(1);
    expect(done.mock.calls[0][0].status).toBe("succeeded");

    // 终态后不再请求
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL * 5);
    expect(getJob).toHaveBeenCalledTimes(1);
    expect(done).toHaveBeenCalledTimes(1);

    w.stop();
  });

  it("单次请求失败不终止轮询（网络抖一下不该让浮窗卡死）", async () => {
    getJob.mockRejectedValueOnce(new Error("network"));
    const w = watchJob("job-1", undefined, { autoStopOnUnmount: false });
    await vi.advanceTimersByTimeAsync(0);
    expect(getJob).toHaveBeenCalledTimes(1);

    getJob.mockResolvedValue(makeJob());
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL);
    expect(getJob).toHaveBeenCalledTimes(2);

    w.stop();
  });

  it("stop() 之后不再发请求", async () => {
    getJob.mockResolvedValue(makeJob());
    const w = watchJob("job-1", undefined, { autoStopOnUnmount: false });
    await vi.advanceTimersByTimeAsync(0);
    expect(getJob).toHaveBeenCalledTimes(1);

    w.stop();
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL * 5);
    expect(getJob).toHaveBeenCalledTimes(1);
  });

  it("每次轮询都把最新状态交给 onUpdate", async () => {
    const seen: number[] = [];
    getJob
      .mockResolvedValueOnce(makeJob({ progress_current: 1 }))
      .mockResolvedValueOnce(makeJob({ progress_current: 2 }));

    const w = watchJob("job-1", undefined, {
      autoStopOnUnmount: false,
      onUpdate: (job) => seen.push(job.progress_current),
    });
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL);

    expect(seen).toEqual([1, 2]);
    w.stop();
  });

  it("cancel() 走到 apiCancelJob，queued 任务立刻变 cancelled 就停", async () => {
    getJob.mockResolvedValue(makeJob({ status: "queued", progress_current: 0 }));
    cancelJob.mockResolvedValue(makeJob({ status: "cancelled", progress_current: 0 }));

    const done = vi.fn();
    const w = watchJob("job-1", done, { autoStopOnUnmount: false });
    await vi.advanceTimersByTimeAsync(0);

    await w.cancel();
    expect(cancelJob).toHaveBeenCalledWith("job-1");
    expect(done).toHaveBeenCalledTimes(1);
    expect(done.mock.calls[0][0].status).toBe("cancelled");

    w.stop();
  });

  it("cancel() 期间 cancelling 为真，结束后复位", async () => {
    getJob.mockResolvedValue(makeJob());
    let release: (job: Job) => void = () => {};
    cancelJob.mockImplementation(
      () => new Promise<Job>((resolve) => { release = resolve; }),
    );

    const w = watchJob("job-1", undefined, { autoStopOnUnmount: false });
    await vi.advanceTimersByTimeAsync(0);

    const pending = w.cancel();
    await Promise.resolve();
    expect(w.cancelling.value).toBe(true);

    release(makeJob({ status: "running", cancel_requested: true }));
    await pending;
    expect(w.cancelling.value).toBe(false);

    w.stop();
  });
});

describe("格式化与文案", () => {
  it("formatElapsed 说人话", () => {
    expect(formatElapsed(0)).toBe("0 秒");
    expect(formatElapsed(42)).toBe("42 秒");
    expect(formatElapsed(60)).toBe("1 分");
    expect(formatElapsed(192)).toBe("3 分 12 秒");
  });

  it("每个已知错误码都有可执行的下一步，不是「请联系管理员」", () => {
    for (const code of [
      "MODEL_NOT_CONFIGURED",
      "NO_DOCUMENTS",
      "NO_CHUNKS",
      "LLM_CALL_FAILED",
      "SERVICE_RESTARTED",
    ]) {
      const hint = jobErrorHint(code);
      expect(hint.length).toBeGreaterThan(10);
      expect(hint).not.toContain("联系管理员");
    }
    expect(jobErrorHint("MODEL_NOT_CONFIGURED")).toContain("backend/.env");
    expect(jobErrorHint(null)).toBe("");
  });
});
