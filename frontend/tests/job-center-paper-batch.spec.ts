/**
 * 任务中心接入论文批量（B2-7）。
 *
 * ## 为什么单独一组
 *
 * 论文批量与综述/讲解稿的差别不在「调哪个接口」，在**结果的读法**：
 * 单章失败是 `succeeded` + `result_meta.failed`，不是 `failed`。
 * 如果前端照综述的写法处理（只要 succeeded 就弹「全部生成成功」），
 * 用户会以为 6 章都齐了，实际少一章 —— 而这章可能是他明天要交的结果章。
 *
 * 所以这里钉三件事：
 * 1. 调的是 `apiStartPaperBatchAsync(draftId, payload)`，参数不丢；
 * 2. 202 的 kind 原样进 state（不被写死成 review）；
 * 3. `result_meta` 一路透传到终态快照（页面靠它算「几成几败」）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { __resetJobCenterForTest, useJobCenter } from "@/composables/useJobCenter";
import type { Job } from "@/types/api";

const startPaperBatch = vi.fn();
const getJob = vi.fn();
const cancelJob = vi.fn();

vi.mock("@/api/papers", () => ({
  apiStartPaperBatchAsync: (...args: unknown[]) => startPaperBatch(...args),
}));

vi.mock("@/api/jobs", () => ({
  apiGetJob: (...args: unknown[]) => getJob(...args),
  apiCancelJob: (...args: unknown[]) => cancelJob(...args),
}));

function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-paper-1",
    kind: "paper_batch",
    status: "succeeded",
    title: "批量生成论文章节：增材制造论文（3 章）",
    stage: null,
    progress_current: 3,
    progress_total: 3,
    result_ref: "draft-9",
    result_meta: { generated: 2, failed: [{ section_kind: "results", reason: "超时" }] },
    error: null,
    error_code: null,
    cancel_requested: false,
    started_at: "2026-12-04T12:00:00Z",
    finished_at: "2026-12-04T12:02:00Z",
    created_at: "2026-12-04T12:00:00Z",
    elapsed_seconds: 120,
    ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  startPaperBatch.mockReset();
  getJob.mockReset();
  cancelJob.mockReset();
  __resetJobCenterForTest();
});

afterEach(() => {
  vi.useRealTimers();
  __resetJobCenterForTest();
});

describe("jobCenter.startPaperBatch", () => {
  it("draftId 与章节一起透传（丢了会变成「生成全部 6 章」）", async () => {
    startPaperBatch.mockResolvedValue({
      job_id: "job-paper-1",
      kind: "paper_batch",
      status: "queued",
      title: "批量生成论文章节",
      message: "已受理",
    });
    getJob.mockResolvedValue(makeJob());

    const done: Job[] = [];
    const center = useJobCenter();
    center.setOnDone((job) => done.push(job));
    await center.startPaperBatch({
      draftId: "draft-9",
      include_sections: ["abstract", "results"],
      instruction: "只写结果",
    });
    await vi.advanceTimersByTimeAsync(0);

    expect(startPaperBatch).toHaveBeenCalledWith("draft-9", {
      include_sections: ["abstract", "results"],
      instruction: "只写结果",
      document_ids: undefined,
    });
    expect(center.state.job?.kind).toBe("paper_batch");
  });

  it("终态快照带着 result_meta（页面靠它区分「3 成 1 败」与「全部成功」）", async () => {
    startPaperBatch.mockResolvedValue({
      job_id: "job-paper-1",
      kind: "paper_batch",
      status: "queued",
      title: "批量生成论文章节",
      message: "已受理",
    });
    getJob.mockResolvedValue(makeJob());

    const done: Job[] = [];
    const center = useJobCenter();
    center.setOnDone((job) => done.push(job));
    await center.startPaperBatch({ draftId: "draft-9", include_sections: ["abstract"] });
    await vi.advanceTimersByTimeAsync(0);

    expect(done).toHaveLength(1);
    expect(done[0].result_ref).toBe("draft-9");
    expect(done[0].result_meta).toEqual({
      generated: 2,
      failed: [{ section_kind: "results", reason: "超时" }],
    });
    // 单章失败仍是 succeeded —— 这个语义不能被前端「自动纠正」成 failed
    expect(done[0].status).toBe("succeeded");
  });
});
