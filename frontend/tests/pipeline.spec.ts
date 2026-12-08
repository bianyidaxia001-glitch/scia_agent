/**
 * 八段流程状态推导（P5-㉖）。
 *
 * 这些用例的来历：`deriveStates` 里第三条规则（全完成时不能有 current）
 * 是 2026-11-27 修一个真 bug 得来的 —— 原来 8 段全部有数据时，最后一段
 * 被同时标成 done 与 current，页面顶部于是写「第 8/8 步 · 已完成 7 步」。
 *
 * **没有测试的话这个 bug 会悄悄回来**，因为它只在"全部完成"这一种边界出现，
 * 而演示账号恰好就是全完成态 —— 手测很容易看漏。
 */
import { describe, expect, it } from "vitest";

import {
  buildPipeline,
  deriveStates,
  doneFlagsFromCounts,
  PIPELINE_STAGES,
  type StageState,
} from "@/utils/pipeline";

describe("deriveStates", () => {
  it("全未完成：第 1 段是 current，其余 todo", () => {
    expect(deriveStates([false, false, false])).toEqual<StageState[]>([
      "current",
      "todo",
      "todo",
    ]);
  });

  it("中间部分完成：前 done / 当前 current / 后 todo", () => {
    expect(deriveStates([true, true, false, false, false])).toEqual<StageState[]>([
      "done",
      "done",
      "current",
      "todo",
      "todo",
    ]);
  });

  it("全部完成：全是 done，且**没有 current**（回归：修过的 bug）", () => {
    const states = deriveStates([true, true, true, true]);
    expect(states).toEqual<StageState[]>(["done", "done", "done", "done"]);
    expect(states).not.toContain("current");
  });

  it("跳跃：前面没做后面做了，仍按「第一个未完成」定位 current", () => {
    // 第 2 段没做、第 3 段做完了 —— 不算 skipped，后面的仍算 todo。
    // 这是"导航不是考核"的直接体现：不评判用户跳过了哪一步。
    expect(deriveStates([true, false, true])).toEqual<StageState[]>([
      "done",
      "current",
      "todo",
    ]);
  });

  it("空数组返回空（而不是抛错或返回 [undefined]）", () => {
    expect(deriveStates([])).toEqual([]);
  });

  it("单段：未完成是 current，完成是 done", () => {
    expect(deriveStates([false])).toEqual<StageState[]>(["current"]);
    expect(deriveStates([true])).toEqual<StageState[]>(["done"]);
  });
});

describe("buildPipeline", () => {
  it("输出 9 段，顺序与命名与 PIPELINE_STAGES 一致（段名必须对得上侧栏菜单）", () => {
    const stages = buildPipeline({ done: {} });
    expect(stages).toHaveLength(9);
    /* 顺序不是随便排的（B6-1）：综述在实验之后、论文之前 ——
       它是「成稿」段的第一份产出，侧栏「成稿」分组也是这个顺序。
       两处不一致时用户看完时间轴去侧栏要往下多看一行才找到。 */
    expect(stages.map((s) => s.label)).toEqual([
      "检索",
      "选题",
      "精读",
      "研究方案",
      "实验",
      "综述",
      "论文",
      "投稿",
      "成果",
    ]);
    expect(stages.map((s) => s.key)).toEqual(PIPELINE_STAGES.map((s) => s.key));
  });

  it("done 里缺省的键当作未完成（接口失败时不该点亮）", () => {
    const stages = buildPipeline({ done: { search: true } });
    expect(stages[0]?.done).toBe(true);
    expect(stages[1]?.done).toBe(false);
    expect(stages[1]?.state).toBe("current");
  });

  it("done 为 undefined 也当作未完成，不是「未知」", () => {
    const stages = buildPipeline({ done: { search: undefined } });
    expect(stages[0]?.done).toBe(false);
  });

  it("toOverride 覆盖所有段去向（导师端：无正文权限，全指向工作台）", () => {
    const stages = buildPipeline({ done: {}, toOverride: "/admin/mentor" });
    expect(stages.every((s) => s.to === "/admin/mentor")).toBe(true);
  });

  it("徽标只在 count > 0 时挂上；0 不渲染（「0 项待办」不是有用信息）", () => {
    const stages = buildPipeline({
      done: {},
      badges: {
        paper: { count: 3, hint: "3 篇草稿待定稿" },
        submit: { count: 0, hint: "0 条投稿在审" },
      },
    });
    const paper = stages.find((s) => s.key === "paper");
    const submit = stages.find((s) => s.key === "submit");
    expect(paper?.badge).toBe(3);
    expect(paper?.badgeHint).toBe("3 篇草稿待定稿");
    expect(submit?.badge).toBeUndefined();
    expect(submit?.badgeHint).toBeUndefined();
  });

  it("徽标不会挂在没有积压概念的段上（只保留传进来的那两段）", () => {
    const stages = buildPipeline({ done: {}, badges: { paper: { count: 1, hint: "1 篇" } } });
    const withBadge = stages.filter((s) => s.badge !== undefined);
    expect(withBadge).toHaveLength(1);
    expect(withBadge[0]?.key).toBe("paper");
  });

  it("全完成时 8 段都是 done（端到端重现演示账号的状态）", () => {
    const done = Object.fromEntries(PIPELINE_STAGES.map((s) => [s.key, true]));
    const stages = buildPipeline({ done });
    expect(stages.every((s) => s.state === "done")).toBe(true);
    expect(stages.some((s) => s.state === "current")).toBe(false);
  });

  it("只完成前 3 段时，第 4 段是 current（member-b 的形态）", () => {
    const stages = buildPipeline({
      done: { search: true, topic: true, reader: true },
    });
    expect(stages.slice(0, 3).every((s) => s.state === "done")).toBe(true);
    expect(stages[3]?.state).toBe("current");
    expect(stages[3]?.label).toBe("研究方案");
    expect(stages.slice(4).every((s) => s.state === "todo")).toBe(true);
  });
});

describe("doneFlagsFromCounts", () => {
  it("全空 / 全缺省都算未完成（接口没返回时不该点亮任何一段）", () => {
    const empty = doneFlagsFromCounts({});
    const nulls = doneFlagsFromCounts({
      document_count: null,
      topic_count: null,
      experiment_count: null,
    });
    expect(Object.values(empty).every((flag) => flag === false)).toBe(true);
    expect(Object.values(nulls).every((flag) => flag === false)).toBe(true);
    expect(Object.keys(empty).sort()).toEqual(PIPELINE_STAGES.map((s) => s.key).sort());
  });

  it("有文献就同时点亮「检索」和「精读」（两段共用文献数，是刻意的一致）", () => {
    const flags = doneFlagsFromCounts({ document_count: 3 });
    expect(flags.search).toBe(true);
    expect(flags.reader).toBe(true);
    expect(flags.topic).toBe(false);
  });

  it("计数 0 与缺省等价，都算未完成（0 不是「有」）", () => {
    const flags = doneFlagsFromCounts({ document_count: 0, idea_count: 0 });
    expect(flags.search).toBe(false);
    expect(flags.idea).toBe(false);
  });

  it("七个计数各点亮各自的一段（含检索/精读共用的那两段）", () => {
    const flags = doneFlagsFromCounts({
      document_count: 1,
      topic_count: 1,
      idea_count: 1,
      experiment_count: 1,
      review_count: 1,
      paper_count: 1,
      submission_count: 1,
      achievement_count: 1,
    });
    expect(Object.values(flags).every((flag) => flag === true)).toBe(true);
  });

  it("综述计数单独点亮综述段，不影响论文段（B6-1）", () => {
    // 只有综述、没有论文：第六段 done，第七段 current
    const flags = doneFlagsFromCounts({
      document_count: 1,
      topic_count: 1,
      idea_count: 1,
      experiment_count: 1,
      review_count: 2,
      paper_count: 0,
    });
    expect(flags.review).toBe(true);
    expect(flags.paper).toBe(false);

    const stages = buildPipeline({ done: flags });
    expect(stages.find((s) => s.key === "review")?.state).toBe("done");
    expect(stages.find((s) => s.key === "paper")?.state).toBe("current");
  });
});
