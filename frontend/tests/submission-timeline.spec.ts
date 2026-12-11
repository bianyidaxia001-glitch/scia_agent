/**
 * 投稿状态时间线的纯逻辑单测（E1）。
 *
 * 重点在四个边界：
 * 1. 倒序（最近的在最前，且只有它 `latest`）；
 * 2. 草稿没投稿时间时不算「第 N 天」，也不拿 created_at 顶替；
 * 3. 时间戳坏掉的条目不能让整块崩；
 * 4. 相邻间隔是「到前一个节点」，不是「到后一个」—— 这个最容易写反。
 */

import { describe, expect, it } from "vitest";

import { buildTimeline, latestHeadline } from "@/utils/submissionTimeline";
import type { SubmissionEvent } from "@/types/research";

const LABELS: Record<string, string> = {
  draft: "草稿",
  submitted: "已提交",
  under_review: "外审中",
  major_revision: "大修",
  accepted: "已录用",
};

function ev(from: string | null, to: string, at: string, note: string | null = null): SubmissionEvent {
  return { from, to, at, note };
}

const DAY = 86_400_000;
const T0 = "2026-11-01T00:00:00+00:00";
const t = (days: number) => new Date(Date.parse(T0) + days * DAY).toISOString();

describe("buildTimeline", () => {
  it("倒序，最新一条标 latest", () => {
    const nodes = buildTimeline(
      [
        ev(null, "submitted", t(0)),
        ev("submitted", "under_review", t(3)),
        ev("under_review", "major_revision", t(15)),
      ],
      t(0),
      LABELS,
    );
    expect(nodes.map((n) => n.status)).toEqual([
      "major_revision",
      "under_review",
      "submitted",
    ]);
    expect(nodes[0].latest).toBe(true);
    expect(nodes[1].latest).toBe(false);
    expect(nodes[2].latest).toBe(false);
  });

  it("「投稿后第 N 天」：投稿当天是第 1 天", () => {
    const nodes = buildTimeline(
      [ev(null, "submitted", t(0)), ev("submitted", "under_review", t(3))],
      t(0),
      LABELS,
    );
    // 倒序：under_review 在前
    expect(nodes[0].dayOffset).toBe(4); // 第 0 天投稿 → 3 天后是第 4 天
    expect(nodes[1].dayOffset).toBe(1);
  });

  it("没有投稿时间（草稿）时不算天数，不用创建时间顶替", () => {
    const nodes = buildTimeline([ev(null, "draft", t(0))], null, LABELS);
    expect(nodes).toHaveLength(1);
    expect(nodes[0].dayOffset).toBeNull();
  });

  it("早于投稿时间的节点不算天数（不出现负数）", () => {
    const nodes = buildTimeline(
      [ev(null, "draft", t(0)), ev("draft", "submitted", t(5))],
      t(5),
      LABELS,
    );
    expect(nodes.find((n) => n.status === "draft")?.dayOffset).toBeNull();
    expect(nodes.find((n) => n.status === "submitted")?.dayOffset).toBe(1);
  });

  it("相邻间隔指向「前一个节点」而不是后一个", () => {
    const nodes = buildTimeline(
      [
        ev(null, "submitted", t(0)),
        ev("submitted", "under_review", t(3)),
        ev("under_review", "major_revision", t(15)),
      ],
      t(0),
      LABELS,
    );
    // major_revision 距 under_review 12 天
    expect(nodes[0].daysSincePrevious).toBe(12);
    // under_review 距 submitted 3 天
    expect(nodes[1].daysSincePrevious).toBe(3);
    // 首条没有前一个
    expect(nodes[2].daysSincePrevious).toBeNull();
  });

  it("输入乱序也能排对（手工改库后顺序不可信）", () => {
    const nodes = buildTimeline(
      [ev("under_review", "major_revision", t(15)), ev(null, "submitted", t(0))],
      t(0),
      LABELS,
    );
    expect(nodes.map((n) => n.status)).toEqual(["major_revision", "submitted"]);
  });

  it("时间戳坏掉的条目被丢掉，不让整块崩", () => {
    const nodes = buildTimeline(
      [ev(null, "submitted", t(0)), ev("submitted", "under_review", "not-a-date")],
      t(0),
      LABELS,
    );
    expect(nodes).toHaveLength(1);
    expect(nodes[0].status).toBe("submitted");
  });

  it("空历史返回空数组", () => {
    expect(buildTimeline([], t(0), LABELS)).toEqual([]);
    expect(buildTimeline(null, null, LABELS)).toEqual([]);
  });

  it("不认识的 status 原样显示，不丢节点", () => {
    const nodes = buildTimeline([ev(null, "weird_state", t(0))], t(0), LABELS);
    expect(nodes[0].label).toBe("weird_state");
  });

  it("保留备注，供时间线里显示说明", () => {
    const nodes = buildTimeline(
      [ev("under_review", "major_revision", t(10), "两位审稿人意见冲突")],
      t(0),
      LABELS,
    );
    expect(nodes[0].note).toBe("两位审稿人意见冲突");
  });

  it("submitted_at 无时区、at 带时区时不偏 8 小时", () => {
    /* 真实数据就是这样两种格式混着：
     *   submitted_at   "2026-11-11T04:57:35.213718"        ← 库里取出来，无时区（UTC）
     *   history[].at   "2026-12-11T04:52:17.973832+00:00"  ← JSON 里存的 ISO 串
     * 直接 `new Date()` 会把前者按本地时区解析（+8），整段偏 8 小时，
     * 「第 N 天」多算 1 天 —— 接口 200、页面正常、只有数字错。
     */
    const nodes = buildTimeline(
      [
        {
          from: null,
          to: "under_review",
          at: "2026-11-11T04:57:35.213645+00:00",
          note: null,
        },
        {
          from: "under_review",
          to: "major_revision",
          at: "2026-12-11T04:52:17.973832+00:00",
          note: null,
        },
      ],
      "2026-11-11T04:57:35.213718",
      LABELS,
    );
    // 30 天差 5 分 18 秒 → floor 29 → 第 30 天（当天算第 1 天）
    expect(nodes[0].dayOffset).toBe(30);
    // 首条（外审中）是投稿当下，第 1 天
    expect(nodes[1].dayOffset).toBe(1);
  });
});

describe("latestHeadline", () => {
  const nodes = buildTimeline(
    [ev(null, "submitted", t(0))],
    t(0),
    LABELS,
  );

  it("今天显示「今天」", () => {
    const now = Date.parse(t(0)) + 3_600_000;
    expect(latestHeadline(nodes, now)).toBe("已提交 · 今天");
  });

  it("一天前显示「昨天」", () => {
    const now = Date.parse(t(1)) + 3_600_000;
    expect(latestHeadline(nodes, now)).toBe("已提交 · 昨天");
  });

  it("多天前显示天数", () => {
    const now = Date.parse(t(12));
    expect(latestHeadline(nodes, now)).toBe("已提交 · 12 天前");
  });

  it("空时间线返回空串", () => {
    expect(latestHeadline([], Date.now())).toBe("");
  });
});
