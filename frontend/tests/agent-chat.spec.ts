/**
 * 多智能体「讨论」页的纯逻辑（I3-3，2026-12-20）。
 *
 * 钉住四件「错了不报错、只是不好用」的事：
 * 1. 能不能发（按钮 / Ctrl+Enter / chip 共用一套校验，文案与旧页面一致）；
 * 2. 耗时的三种写法（毫秒 / 秒 / 分秒，且不会出现「1 分 60 秒」）；
 * 3. 历史行上「谁干的」—— 协作链不能写成第一步 Agent 的名字；
 * 4. 进行中的 Job → 一行进度、以及从 job 标题还原「你问的那一句」。
 */

import { describe, expect, it } from "vitest";

import {
  canStartDiscussion,
  formatDuration,
  isRunOk,
  jobProgressText,
  runWho,
  taskFromJobTitle,
  validateDiscussion,
  type DiscussionDraft,
} from "@/utils/agentChat";

function draft(patch: Partial<DiscussionDraft> = {}): DiscussionDraft {
  return { task: "写一篇关于企业违规的综述", mode: "auto", selectedAgent: "", chain: [], ...patch };
}

describe("validateDiscussion", () => {
  it("智能路由 + 有任务 → 可以发（null）", () => {
    expect(validateDiscussion(draft())).toBeNull();
  });

  it("任务为空 / 空白 / 只有 1 个字 → 请先填写任务描述", () => {
    for (const task of ["", "   ", "\n\t", "看"]) {
      expect(validateDiscussion(draft({ task }))).toBe("请先填写任务描述");
    }
  });

  it("两个字符是边界值（「查重」可以发）", () => {
    expect(validateDiscussion(draft({ task: "查重" }))).toBeNull();
  });

  it("指定 Agent 但没选 → 请选择要调用的 Agent", () => {
    expect(validateDiscussion(draft({ mode: "single", selectedAgent: "" }))).toBe("请选择要调用的 Agent");
    expect(validateDiscussion(draft({ mode: "single", selectedAgent: "review" }))).toBeNull();
  });

  it("协作链但没选 Agent → 请至少选择一个 Agent 组成协作链", () => {
    expect(validateDiscussion(draft({ mode: "chain", chain: [] }))).toBe(
      "请至少选择一个 Agent 组成协作链",
    );
    expect(validateDiscussion(draft({ mode: "chain", chain: ["search", "qa"] }))).toBeNull();
  });

  it("任务为空优先于没选 Agent（先填任务再说）", () => {
    expect(validateDiscussion(draft({ task: "", mode: "single", selectedAgent: "" }))).toBe(
      "请先填写任务描述",
    );
  });
});

describe("canStartDiscussion", () => {
  it("校验不过 → 不能发", () => {
    expect(canStartDiscussion(draft({ task: "" }), false)).toBe(false);
    expect(canStartDiscussion(draft({ mode: "single" }), false)).toBe(false);
    expect(canStartDiscussion(draft({ mode: "chain" }), false)).toBe(false);
  });

  it("校验通过但有任务在跑（busy）→ 不能发", () => {
    expect(canStartDiscussion(draft(), true)).toBe(false);
  });

  it("校验通过且空闲 → 能发", () => {
    expect(canStartDiscussion(draft(), false)).toBe(true);
    expect(canStartDiscussion(draft({ mode: "single", selectedAgent: "review" }), false)).toBe(true);
    expect(canStartDiscussion(draft({ mode: "chain", chain: ["search"] }), false)).toBe(true);
  });
});

describe("formatDuration", () => {
  it("不到 1 秒用毫秒", () => {
    expect(formatDuration(0)).toBe("0 ms");
    expect(formatDuration(850)).toBe("850 ms");
  });

  it("1 秒到 1 分钟用秒（一位小数）", () => {
    expect(formatDuration(1000)).toBe("1.0 s");
    expect(formatDuration(7577)).toBe("7.6 s");
    expect(formatDuration(26207)).toBe("26.2 s");
  });

  it("1 分钟以上用「N 分 M 秒」", () => {
    expect(formatDuration(60000)).toBe("1 分 0 秒");
    expect(formatDuration(128849)).toBe("2 分 9 秒");
  });

  it("59.6 秒四舍五入到 60 秒 → 1 分 0 秒（不出现 59.9 s 与 60 s 混着）", () => {
    expect(formatDuration(59600)).toBe("1 分 0 秒");
  });

  it("119.6 秒 → 2 分 0 秒（不会出现「1 分 60 秒」）", () => {
    expect(formatDuration(119600)).toBe("2 分 0 秒");
  });

  it("非法值给「—」，不显示 NaN", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(undefined)).toBe("—");
    expect(formatDuration(Number.NaN)).toBe("—");
  });
});

describe("isRunOk", () => {
  it("只有 succeeded 算成功", () => {
    expect(isRunOk("succeeded")).toBe(true);
    expect(isRunOk("failed")).toBe(false);
    expect(isRunOk("cancelled")).toBe(false);
    expect(isRunOk(null)).toBe(false);
  });
});

describe("runWho", () => {
  const nameOf = (key: string): string => ({ search: "检索 Agent", qa: "问答 Agent" })[key] ?? key;

  it("单 Agent（steps_count=1）→ Agent 名", () => {
    expect(runWho({ agent: "search", steps_count: 1 }, nameOf)).toBe("检索 Agent");
  });

  it("协作链（steps_count>1）→ 「协作链 · N 步」，不写成第一步的名字", () => {
    expect(runWho({ agent: "search", steps_count: 2 }, nameOf)).toBe("协作链 · 2 步");
    expect(runWho({ agent: "search", steps_count: 3 }, nameOf)).toBe("协作链 · 3 步");
  });

  it("旧数据没有 steps_count → 退回 Agent 名，不猜", () => {
    expect(runWho({ agent: "qa" }, nameOf)).toBe("问答 Agent");
    expect(runWho({ agent: "qa", steps_count: 0 }, nameOf)).toBe("问答 Agent");
  });
});

describe("jobProgressText", () => {
  it("进行中的 agent_chain → 透传 stage（后端已带步数）", () => {
    expect(
      jobProgressText({
        kind: "agent_chain",
        status: "running",
        stage: "正在执行：问答 Agent（2/2）",
      }),
    ).toBe("正在执行：问答 Agent（2/2）");
  });

  it("排队中且没有 stage → 「正在协作…」", () => {
    expect(jobProgressText({ kind: "agent_chain", status: "queued", stage: null })).toBe("正在协作…");
  });

  it("终态（succeeded / failed / cancelled）→ 空串（不再显示转圈）", () => {
    for (const status of ["succeeded", "failed", "cancelled"]) {
      expect(jobProgressText({ kind: "agent_chain", status, stage: "x" })).toBe("");
    }
  });

  it("别的任务类型（ideas / reviews）→ 空串，不算在讨论页的进度里", () => {
    expect(jobProgressText({ kind: "review_generate", status: "running", stage: "正在生成" })).toBe("");
    expect(jobProgressText(null)).toBe("");
  });
});

describe("taskFromJobTitle", () => {
  it("剥掉「多智能体协作：」前缀", () => {
    expect(taskFromJobTitle("多智能体协作：写一篇企业违规与公司治理的综述")).toBe(
      "写一篇企业违规与公司治理的综述",
    );
  });

  it("没有前缀原样返回；空 / null → 空串", () => {
    expect(taskFromJobTitle("普通标题")).toBe("普通标题");
    expect(taskFromJobTitle("多智能体协作：")).toBe("");
    expect(taskFromJobTitle(null)).toBe("");
  });
});
