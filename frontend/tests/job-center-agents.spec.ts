/**
 * 任务中心接入多智能体（B2-7）。
 *
 * ## 为什么这条要单独测
 *
 * `AgentsView.run()` 原来直接 `await apiRunAgents(...)` 拿回结果。改成 job 后，
 * 最容易出的错是**两条路都走**（既 await 同步接口又提交任务）——
 * 那会跑两遍 Agent：一遍在请求里、一遍在后台，两边的模型调用都计费，
 * 而用户只在运行历史里看到两条记录。
 *
 * 所以这里钉：调的是 `apiStartAgentsAsync`，`chain` 与 `params` 不丢
 * （链少一环 = 少跑一个 Agent，而界面上的链还是用户选的那条）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { __resetJobCenterForTest, useJobCenter } from "@/composables/useJobCenter";
import type { Job } from "@/types/api";

const startAgents = vi.fn();
const getJob = vi.fn();
const cancelJob = vi.fn();

vi.mock("@/api/agents", () => ({
  apiStartAgentsAsync: (...args: unknown[]) => startAgents(...args),
}));

vi.mock("@/api/jobs", () => ({
  apiGetJob: (...args: unknown[]) => getJob(...args),
  apiCancelJob: (...args: unknown[]) => cancelJob(...args),
}));

function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-agent-1",
    kind: "agent_chain",
    status: "succeeded",
    title: "多智能体协作：先检索再综述",
    stage: null,
    progress_current: 2,
    progress_total: 2,
    result_ref: "run-3",
    result_meta: null,
    error: null,
    error_code: null,
    cancel_requested: false,
    started_at: "2026-12-04T12:00:00Z",
    finished_at: "2026-12-04T12:03:00Z",
    created_at: "2026-12-04T12:00:00Z",
    elapsed_seconds: 180,
    ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  startAgents.mockReset();
  getJob.mockReset();
  cancelJob.mockReset();
  __resetJobCenterForTest();
});

afterEach(() => {
  vi.useRealTimers();
  __resetJobCenterForTest();
});

describe("jobCenter.startAgents", () => {
  it("chain 整条透传（少一环 = 少跑一个 Agent，界面上还看不出来）", async () => {
    startAgents.mockResolvedValue({
      job_id: "job-agent-1",
      kind: "agent_chain",
      status: "queued",
      title: "多智能体协作",
      message: "已受理",
    });
    getJob.mockResolvedValue(makeJob());

    await useJobCenter().startAgents({
      task: "先检索再综述",
      agent: null,
      chain: ["search", "review"],
      params: { max_documents: 8 },
    });
    await vi.advanceTimersByTimeAsync(0);

    expect(startAgents).toHaveBeenCalledWith({
      task: "先检索再综述",
      agent: null,
      chain: ["search", "review"],
      params: { max_documents: 8 },
    });
  });

  it("终态把 run id 交给回调（页面据此打开轨迹）", async () => {
    startAgents.mockResolvedValue({
      job_id: "job-agent-1",
      kind: "agent_chain",
      status: "queued",
      title: "多智能体协作",
      message: "已受理",
    });
    getJob.mockResolvedValue(makeJob());

    const done: Job[] = [];
    const center = useJobCenter();
    center.setOnDone((job) => done.push(job));
    await center.startAgents({ task: "查文献", chain: ["search"] });
    await vi.advanceTimersByTimeAsync(0);

    expect(done).toHaveLength(1);
    expect(done[0].kind).toBe("agent_chain");
    expect(done[0].result_ref).toBe("run-3");
  });

  it("取消终态也带 result_ref（取消会留一条 run，页面能点开看跑到哪步）", async () => {
    startAgents.mockResolvedValue({
      job_id: "job-agent-1",
      kind: "agent_chain",
      status: "queued",
      title: "多智能体协作",
      message: "已受理",
    });
    getJob.mockResolvedValue(
      makeJob({
        status: "cancelled",
        result_ref: "run-partial",
        error: null,
        error_code: null,
      }),
    );

    const done: Job[] = [];
    const center = useJobCenter();
    center.setOnDone((job) => done.push(job));
    await center.startAgents({ task: "查文献", chain: ["search", "review"] });
    await vi.advanceTimersByTimeAsync(0);

    expect(done[0].status).toBe("cancelled");
    expect(done[0].result_ref).toBe("run-partial");
  });
});
