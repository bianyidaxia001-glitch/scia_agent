/**
 * 任务中心接入第二种任务（B2-7 / B5-25）。
 *
 * ## 为什么要单独钉这一条
 *
 * `useJobCenter` 原来只有一个入口（综述）。加讲解稿时最容易犯的错是
 * **复制一段 startReview 改两行**：某个字段忘了改（例如 `kind` 还是 review），
 * 浮窗显示「文献综述」而实际在跑讲解稿 —— 不报错，只是标签错了。
 *
 * 所以这里断言的是「接线」本身：
 * 1. 调的是讲解稿的接口，不是综述的；
 * 2. 202 返回的 kind 原样进 state（不被写死成 review）；
 * 3. `project_id` 一路透传到请求体（丢了的话切课题后看不到刚生成的稿子）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { __resetJobCenterForTest, useJobCenter } from "@/composables/useJobCenter";
import type { Job } from "@/types/api";

const startScript = vi.fn();
const startReview = vi.fn();
const getJob = vi.fn();
const cancelJob = vi.fn();

vi.mock("@/api/achievements", () => ({
  apiStartScriptAsync: (...args: unknown[]) => startScript(...args),
}));

vi.mock("@/api/jobs", () => ({
  apiGenerateReviewAsync: (...args: unknown[]) => startReview(...args),
  apiGetJob: (...args: unknown[]) => getJob(...args),
  apiCancelJob: (...args: unknown[]) => cancelJob(...args),
}));

function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-script-1",
    kind: "achievement_script",
    status: "running",
    title: "生成组会讲解稿：工艺窗口",
    stage: "生成讲解稿",
    progress_current: 2,
    progress_total: 3,
    result_ref: null,
    result_meta: null,
    error: null,
    error_code: null,
    cancel_requested: false,
    started_at: "2026-12-04T12:00:00Z",
    finished_at: null,
    created_at: "2026-12-04T12:00:00Z",
    elapsed_seconds: 3,
    ...overrides,
  };
}

function accepted(overrides: Record<string, unknown> = {}) {
  return {
    job_id: "job-script-1",
    kind: "achievement_script",
    status: "queued",
    title: "生成组会讲解稿：工艺窗口",
    message: "已受理",
    ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  startScript.mockReset();
  startReview.mockReset();
  getJob.mockReset();
  cancelJob.mockReset();
  __resetJobCenterForTest();
});

afterEach(() => {
  vi.useRealTimers();
  __resetJobCenterForTest();
});

describe("jobCenter.startScript", () => {
  it("调讲解稿接口，kind 不被写死成 review", async () => {
    startScript.mockResolvedValue(accepted());
    getJob.mockResolvedValue(makeJob({ status: "succeeded", result_ref: "s-1" }));

    await useJobCenter().startScript({
      focus: "工艺窗口",
      only_include_in_ppt: true,
      project_id: "p-1",
    });

    expect(startReview).not.toHaveBeenCalled();
    expect(startScript).toHaveBeenCalledTimes(1);
    const center = useJobCenter();
    expect(center.state.job?.kind).toBe("achievement_script");
    // 首次轮询是立即发起的，await 之后状态可能已被推进到终态 ——
    // 这里只钉「不是 review、且状态来自服务端」这两件事
    expect(["queued", "running", "succeeded"]).toContain(center.state.job?.status);
  });

  it("project_id 原样透传（丢了会让稿子落进未分类）", async () => {
    startScript.mockResolvedValue(accepted());
    getJob.mockResolvedValue(makeJob({ status: "succeeded", result_ref: "s-1" }));

    await useJobCenter().startScript({
      focus: "",
      only_include_in_ppt: false,
      project_id: "project-42",
    });

    expect(startScript).toHaveBeenCalledWith({
      focus: "",
      only_include_in_ppt: false,
      project_id: "project-42",
    });
  });

  it("轮询到 succeeded 时触发 onDone，并把 result_ref 交出去", async () => {
    startScript.mockResolvedValue(accepted());
    getJob.mockResolvedValue(makeJob({ status: "succeeded", result_ref: "script-9" }));

    const done: Job[] = [];
    const center = useJobCenter();
    center.setOnDone((job) => done.push(job));
    await center.startScript({ focus: "x" });

    // 首次轮询是立即发起的，推进 0ms 让微任务跑完
    await vi.advanceTimersByTimeAsync(0);

    expect(done).toHaveLength(1);
    expect(done[0].result_ref).toBe("script-9");
    expect(center.state.job?.status).toBe("succeeded");
  });
});
