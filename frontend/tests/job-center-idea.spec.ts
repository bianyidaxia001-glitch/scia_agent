/**
 * 任务中心接入研究方案（B2-7）。
 *
 * ## 为什么这条要单独测
 *
 * Idea 页的 `generate()` 是**分叉**的：单方向走异步、多方向走串行同步。
 * 分叉最容易出的错是「两条路都跑了」或「都没跑」——
 * 前者重复烧 token，后者点了没反应。所以这里钉：
 * 1. 调的是 `apiStartIdeaAsync`（不是同步的 `apiGenerateIdea`）；
 * 2. `max_chunks` 等参数一路透传（丢了会退化成默认值，多抓一堆无关片段）；
 * 3. 202 的 kind 原样进 state。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { __resetJobCenterForTest, useJobCenter } from "@/composables/useJobCenter";
import type { Job } from "@/types/api";

const startIdea = vi.fn();
const getJob = vi.fn();
const cancelJob = vi.fn();

vi.mock("@/api/ideas", () => ({
  apiStartIdeaAsync: (...args: unknown[]) => startIdea(...args),
}));

vi.mock("@/api/jobs", () => ({
  apiGetJob: (...args: unknown[]) => getJob(...args),
  apiCancelJob: (...args: unknown[]) => cancelJob(...args),
}));

function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-idea-1",
    kind: "idea",
    status: "succeeded",
    title: "生成研究方案：激光增材制造致密度",
    stage: null,
    progress_current: 3,
    progress_total: 3,
    result_ref: "idea-7",
    result_meta: null,
    error: null,
    error_code: null,
    cancel_requested: false,
    started_at: "2026-12-04T12:00:00Z",
    finished_at: "2026-12-04T12:01:20Z",
    created_at: "2026-12-04T12:00:00Z",
    elapsed_seconds: 80,
    ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  startIdea.mockReset();
  getJob.mockReset();
  cancelJob.mockReset();
  __resetJobCenterForTest();
});

afterEach(() => {
  vi.useRealTimers();
  __resetJobCenterForTest();
});

describe("jobCenter.startIdea", () => {
  it("参数透传（max_chunks 丢了会多抓无关片段）", async () => {
    startIdea.mockResolvedValue({
      job_id: "job-idea-1",
      kind: "idea",
      status: "queued",
      title: "生成研究方案",
      message: "已受理",
    });
    getJob.mockResolvedValue(makeJob());

    await useJobCenter().startIdea({
      topic: "激光增材制造致密度",
      tag: "工艺",
      year: 2025,
      category: "工艺优化",
      max_documents: 10,
      max_chunks: 12,
    });
    await vi.advanceTimersByTimeAsync(0);

    expect(startIdea).toHaveBeenCalledWith({
      topic: "激光增材制造致密度",
      tag: "工艺",
      year: 2025,
      category: "工艺优化",
      max_documents: 10,
      max_chunks: 12,
    });
  });

  it("终态把 idea id 交给回调（页面据此打开详情抽屉）", async () => {
    startIdea.mockResolvedValue({
      job_id: "job-idea-1",
      kind: "idea",
      status: "queued",
      title: "生成研究方案",
      message: "已受理",
    });
    getJob.mockResolvedValue(makeJob());

    const done: Job[] = [];
    const center = useJobCenter();
    center.setOnDone((job) => done.push(job));
    await center.startIdea({ topic: "激光增材制造致密度" });
    await vi.advanceTimersByTimeAsync(0);

    expect(done).toHaveLength(1);
    expect(done[0].kind).toBe("idea");
    expect(done[0].result_ref).toBe("idea-7");
  });

  it("失败终态的错误码可区分「去配模型」与「重试」", async () => {
    startIdea.mockResolvedValue({
      job_id: "job-idea-1",
      kind: "idea",
      status: "queued",
      title: "生成研究方案",
      message: "已受理",
    });
    getJob.mockResolvedValue(
      makeJob({
        status: "failed",
        result_ref: null,
        error: "还没有配置大模型",
        error_code: "MODEL_NOT_CONFIGURED",
      }),
    );

    const done: Job[] = [];
    const center = useJobCenter();
    center.setOnDone((job) => done.push(job));
    await center.startIdea({ topic: "x" });
    await vi.advanceTimersByTimeAsync(0);

    expect(done[0].status).toBe("failed");
    expect(done[0].error_code).toBe("MODEL_NOT_CONFIGURED");
  });
});
