/**
 * 进展信号（B2 导师端停滞预警）。
 *
 * 这些用例存在的理由：`hint` 是**给导师看的结论**，它错了比数字错更糟 ——
 * 数字错了导师自己会算，结论错了导师会直接相信并据此约人谈话。
 * 所以边界（7 天 / 30 天）、空数据、断在第一段、八段全满，全部钉住。
 */
import { describe, expect, it } from "vitest";

import {
  ACTIVITY_IDLE_DAYS,
  ACTIVITY_LABEL,
  ACTIVITY_WATCH_DAYS,
  activityLevel,
  attentionSummary,
  progressSignal,
  sortRows,
} from "@/utils/progress";

/** 固定"现在"，避免用例随真实时间漂移。 */
const NOW = Date.parse("2026-11-27T12:00:00Z");

/** 造一个「N 天前」的接口时间串（后端返回的就是这种无时区标记的 UTC）。 */
function daysAgo(days: number): string {
  return new Date(NOW - days * 86_400_000).toISOString().replace("Z", "");
}

describe("activityLevel 档位边界", () => {
  it("null 单独一档 empty —— 不是 idle（「刚建账号」和「两个月没动」是两件事）", () => {
    expect(activityLevel(null)).toBe("empty");
  });

  it("7 天整还算活跃，第 8 天才算放缓（边界用 <=，与 daysBetween 的向下取整配套）", () => {
    expect(activityLevel(0)).toBe("active");
    expect(activityLevel(ACTIVITY_WATCH_DAYS)).toBe("active");
    expect(activityLevel(ACTIVITY_WATCH_DAYS + 1)).toBe("watch");
  });

  it("30 天整还算放缓，第 31 天才算久未推进", () => {
    expect(activityLevel(ACTIVITY_IDLE_DAYS)).toBe("watch");
    expect(activityLevel(ACTIVITY_IDLE_DAYS + 1)).toBe("idle");
  });

  it("四档都有中文名（漏一个界面上就会显示 undefined）", () => {
    for (const level of ["active", "watch", "idle", "empty"] as const) {
      expect(ACTIVITY_LABEL[level]).toBeTruthy();
    }
  });
});

describe("progressSignal：没有任何记录", () => {
  it("账号完全没动静：说「没有任何动作」，不编造「停在第 1 步」", () => {
    const signal = progressSignal({ counts: {}, lastRecordAt: null, lastActivityAt: null, now: NOW });

    expect(signal.level).toBe("empty");
    expect(signal.days).toBeNull();
    expect(signal.doneCount).toBe(0);
    expect(signal.breakStage).toBeNull();
    expect(signal.hint).toBe("账号还没有任何动作");
  });

  it("登录过但没产出：「在用系统」和「有推进」必须分开说（这是 last_record_at 存在的理由）", () => {
    const signal = progressSignal({
      counts: {},
      lastRecordAt: null,
      lastActivityAt: daysAgo(1),
      now: NOW,
    });

    expect(signal.level).toBe("empty");
    expect(signal.hint).toBe("登录过，但还没有留下任何记录");
    expect(signal.suggest).toContain("检索词");
  });
});

describe("progressSignal：断点定位", () => {
  it("有文献没选题：说清「有 12 篇、卡在选题」，而不是只报一个数字", () => {
    const signal = progressSignal({
      counts: { document_count: 12 },
      lastRecordAt: daysAgo(9),
      now: NOW,
    });

    expect(signal.breakStage).toEqual({ key: "topic", label: "选题" });
    expect(signal.hint).toBe("已有 12 篇文献，选题还没开始");
    expect(signal.suggest).toContain("切口");
    expect(signal.days).toBe(9);
    expect(signal.level).toBe("watch");
  });

  it("有研究方案没实验：量词跟着段走（「2 个研究方案」不是「2 篇研究方案」）", () => {
    const signal = progressSignal({
      counts: { document_count: 8, topic_count: 3, idea_count: 2 },
      lastRecordAt: daysAgo(2),
      now: NOW,
    });

    expect(signal.breakStage?.key).toBe("experiment");
    expect(signal.hint).toBe("已有 2 个研究方案，实验还没开始");
  });

  it("有文献有选题但还没研究方案：以最靠近的上一段（文献处理）为准，不跳回去说选题", () => {
    // 八段是阶梯：研究方案的上一段是「文献处理」，所以「已有」说的是文献数。
    // 选题方案数在表格的「选题」列里另有显示，不该在这句话里挤进去。
    const signal = progressSignal({
      counts: { document_count: 8, topic_count: 3 },
      lastRecordAt: daysAgo(2),
      now: NOW,
    });

    expect(signal.breakStage?.key).toBe("idea");
    expect(signal.hint).toBe("已有 8 篇文献，研究方案还没开始");
  });

  it("一条文献都没有但已有选题（手工建的）：如实说「还没有文献」，不硬凑前一段", () => {
    const signal = progressSignal({
      counts: { topic_count: 2 },
      lastRecordAt: daysAgo(3),
      now: NOW,
    });

    expect(signal.breakStage?.key).toBe("search");
    expect(signal.hint).toBe("还没有文献");
  });

  it("九段都有记录：没有断点，也不给建议（没有可指的下一步）", () => {
    const signal = progressSignal({
      counts: {
        document_count: 30,
        topic_count: 4,
        idea_count: 6,
        experiment_count: 5,
        // B6-1：九段里的综述段。漏了它断点会停在这一段，
        // 而 which 恰好说明这条用例守的是「全都有记录」这个终态
        review_count: 2,
        paper_count: 2,
        submission_count: 1,
        achievement_count: 1,
      },
      lastRecordAt: daysAgo(1),
      now: NOW,
    });

    expect(signal.breakStage).toBeNull();
    expect(signal.hint).toBe("九段都有记录");
    expect(signal.suggest).toBe("");
    expect(signal.doneCount).toBe(9);
  });

  it("断点与时间轴的三态是同一口径（不能出现「导师说第 3 步、学生说第 5 步」）", () => {
    const counts = { document_count: 5, topic_count: 1, idea_count: 2 };
    const signal = progressSignal({ counts, lastRecordAt: daysAgo(1), now: NOW });

    // 只有前三段有记录（检索/选题/文献处理），第 4 段 IDR 有记录 → 断点应是「实验」
    expect(signal.doneCount).toBe(4);
    expect(signal.breakStage?.key).toBe("experiment");
  });
});

describe("progressSignal：时间只影响档位，不影响断点", () => {
  it("同样的数据，31 天前 vs 1 天前：断点不变，档位从活跃变久未推进", () => {
    const counts = { document_count: 4, topic_count: 1 };
    const fresh = progressSignal({ counts, lastRecordAt: daysAgo(1), now: NOW });
    const stale = progressSignal({ counts, lastRecordAt: daysAgo(31), now: NOW });

    expect(fresh.breakStage).toEqual(stale.breakStage);
    expect(fresh.hint).toBe(stale.hint);
    expect(fresh.level).toBe("active");
    expect(stale.level).toBe("idle");
    expect(stale.days).toBe(31);
  });
});

/** 造一个「N 天没有记录」的信号；`null` = 一条记录都没有。 */
function mk(days: number | null) {
  return progressSignal({
    counts: { document_count: 3 },
    lastRecordAt: days === null ? null : daysAgo(days),
    now: NOW,
  });
}

describe("attentionSummary 顶部摘要", () => {

  it("全在 30 天内：整条不显示（text 为空串，不是「0 位」）", () => {
    const summary = attentionSummary([mk(1), mk(9), mk(30)]);
    expect(summary.total).toBe(0);
    expect(summary.text).toBe("");
  });

  it("watch 档不报：8~30 天属于正常节奏，报出来就是噪音", () => {
    expect(attentionSummary([mk(8)]).text).toBe("");
    expect(attentionSummary([mk(30)]).text).toBe("");
  });

  it("分开报「久未推进」和「没有记录」：处理方式不同，不能合成一个数", () => {
    const summary = attentionSummary([mk(45), mk(60), mk(null)]);
    expect(summary.idle).toBe(2);
    expect(summary.empty).toBe(1);
    expect(summary.text).toBe("3 位可以先聊一句：2 位超过 30 天没有新记录，1 位还没有留下记录");
  });

  it("只有一种情况时句子不留空（不会出现「1 位可以先聊一句：」后面什么都没有）", () => {
    expect(attentionSummary([mk(40)]).text).toBe("1 位可以先聊一句：1 位超过 30 天没有新记录");
    expect(attentionSummary([mk(null)]).text).toBe("1 位可以先聊一句：1 位还没有留下记录");
  });

  it("空列表也不崩，且不显示（无学生时不该出现摘要条）", () => {
    const summary = attentionSummary([]);
    expect(summary).toEqual({ idle: 0, empty: 0, total: 0, text: "" });
  });
});

describe("sortRows 排序（2026-11-28 截图抓到的 bug）", () => {
  const a = { id: "a", name: "甲", days: 11 };
  const b = { id: "b", name: "乙", days: 60 };
  const c = { id: "c", name: "丙", days: null };
  const rows = [a, b, c];

  it("stale（最久没动）= 天数**降序**：60 天必须在 11 天之前", () => {
    // 第一版写成 daysOf(a) - daysOf(b)，实际是升序，和这个排序的名字正好相反。
    // 只跑类型检查和单测都发现不了，只能靠截图看出来。
    expect(sortRows(rows, "stale").map((r) => r.id)).toEqual(["b", "a", "c"]);
  });

  it("recent（最近有动静）= 天数升序", () => {
    expect(sortRows(rows, "recent").map((r) => r.id)).toEqual(["a", "b", "c"]);
  });

  it("两个方向都不把「没有记录」翻到最前（第一版用 reverse() 就翻上去了）", () => {
    expect(sortRows(rows, "stale")[2]?.days).toBeNull();
    expect(sortRows(rows, "recent")[2]?.days).toBeNull();
  });

  it("name 按中文排序，与天数无关", () => {
    expect(sortRows([b, c, a], "name").map((r) => r.name)).toEqual(["丙", "甲", "乙"]);
  });

  it("天数相同时按姓名稳定排序（不依赖 Array.sort 的稳定性）", () => {
    const x = { id: "x", name: "张三", days: 5 };
    const y = { id: "y", name: "李四", days: 5 };
    expect(sortRows([x, y], "stale").map((r) => r.name)).toEqual(["李四", "张三"]);
    expect(sortRows([y, x], "stale").map((r) => r.name)).toEqual(["李四", "张三"]);
  });

  it("不改入参数组（组件里是 computed，原地排序会让依赖它的其他视图错乱）", () => {
    const input = [a, b, c];
    sortRows(input, "stale");
    expect(input.map((r) => r.id)).toEqual(["a", "b", "c"]);
  });

  it("空列表返回空数组（无学生时不崩）", () => {
    expect(sortRows([], "stale")).toEqual([]);
  });
});
