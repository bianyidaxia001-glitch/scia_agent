/**
 * 组会历史（P2-2）的纯逻辑用例。
 *
 * 重点守三件事：
 * 1. 同一次组会反复调勾选，不能记成三条流水账；
 * 2. 差异必须能算出「这次没讲的那条」—— 这是整个功能唯一的真价值；
 * 3. 存储里的脏数据不能让抽屉打不开。
 */
import { beforeEach, describe, expect, it } from "vitest";

import {
  MEETING_REPORTS_KEY,
  MAX_REPORTS,
  clearReports,
  diffReports,
  groupCounts,
  loadReports,
  newReportId,
  saveReport,
  type MeetingReport,
} from "@/utils/meetingHistory";

function report(overrides: Partial<MeetingReport> = {}): MeetingReport {
  return {
    id: "r1",
    createdAt: "2026-11-17T10:00:00.000Z",
    since: "2026-11-10",
    items: [
      { group: "成果", title: "最佳论文提名" },
      { group: "论文", title: "投出去的那一版" },
    ],
    focus: "上次组会以来的进展。",
    ...overrides,
  };
}

beforeEach(() => {
  window.localStorage.clear();
});

describe("saveReport / loadReports", () => {
  it("首次保存后能读回来，字段不丢", () => {
    saveReport(report());

    const list = loadReports();
    expect(list).toHaveLength(1);
    expect(list[0].since).toBe("2026-11-10");
    expect(list[0].items).toHaveLength(2);
  });

  it("同一个「上次组会」日期覆盖而不是追加", () => {
    // 学生组会前会反复调勾选：每调一次就多一条，第二天打开全是重复项
    saveReport(report({ id: "old", items: [{ group: "成果", title: "旧的一条" }] }));
    saveReport(report({ id: "new" }));

    const list = loadReports();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe("new");
  });

  it("不同日期各自留一条，且最新在前", () => {
    saveReport(report({ id: "a", since: "2026-11-03", createdAt: "2026-11-04T10:00:00.000Z" }));
    saveReport(report({ id: "b", since: "2026-11-10", createdAt: "2026-11-11T10:00:00.000Z" }));

    expect(loadReports().map((item) => item.id)).toEqual(["b", "a"]);
  });

  it("超过上限时丢最旧的一条，不是丢新的", () => {
    for (let i = 0; i < MAX_REPORTS + 3; i += 1) {
      const day = String(i + 1).padStart(2, "0");
      saveReport(
        report({
          id: `r-${day}`,
          since: `2026-09-${day}`,
          createdAt: `2026-09-${day}T10:00:00.000Z`,
        }),
      );
    }

    const list = loadReports();
    expect(list).toHaveLength(MAX_REPORTS);
    // 最新的那条在，最早的那几条被裁掉
    expect(list[0].id).toBe(`r-${String(MAX_REPORTS + 3).padStart(2, "0")}`);
    expect(list.some((item) => item.id === "r-01")).toBe(false);
  });

  it("存储里是坏 JSON 时返回空数组，不抛异常", () => {
    window.localStorage.setItem(MEETING_REPORTS_KEY, "{ 不是数组");

    expect(loadReports()).toEqual([]);
  });

  it("结构不对的条目被丢掉，好的留下", () => {
    window.localStorage.setItem(
      MEETING_REPORTS_KEY,
      JSON.stringify([
        { id: "ok", createdAt: "2026-11-17T10:00:00.000Z", since: "2026-11-10", items: [], focus: "" },
        { id: 123, createdAt: 5 },
        null,
        "字符串",
      ]),
    );

    const list = loadReports();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe("ok");
  });

  it("items 里的坏条目也会被过滤，不会渲染出 undefined", () => {
    window.localStorage.setItem(
      MEETING_REPORTS_KEY,
      JSON.stringify([
        {
          id: "x",
          createdAt: "2026-11-17T10:00:00.000Z",
          since: "2026-11-10",
          items: [{ group: "成果", title: "好的" }, { group: "成果" }, 42],
          focus: "",
        },
      ]),
    );

    expect(loadReports()[0].items).toEqual([{ group: "成果", title: "好的" }]);
  });

  it("clearReports 清空历史", () => {
    saveReport(report());
    clearReports();

    expect(loadReports()).toEqual([]);
  });
});

describe("diffReports", () => {
  it("第一次汇报：全部算新增，没有「相比上次」", () => {
    const diff = diffReports(null, report());

    expect(diff.added).toHaveLength(2);
    expect(diff.kept).toEqual([]);
    expect(diff.dropped).toEqual([]);
  });

  it("算出新增 / 保留 / 这次没讲三组", () => {
    const prev = report({
      id: "prev",
      items: [
        { group: "成果", title: "最佳论文提名" },
        { group: "实验", title: "退火温度对比" },
      ],
    });
    const curr = report({
      id: "curr",
      items: [
        { group: "成果", title: "最佳论文提名" },
        { group: "论文", title: "投出去的那一版" },
      ],
    });

    const diff = diffReports(prev, curr);

    expect(diff.added.map((item) => item.title)).toEqual(["投出去的那一版"]);
    expect(diff.kept.map((item) => item.title)).toEqual(["最佳论文提名"]);
    // 这条才是关键：上次讲了、这次没勾 —— 界面要把它显式列出来
    expect(diff.dropped.map((item) => item.title)).toEqual(["退火温度对比"]);
  });

  it("同组同名视为同一条，标题两端空格不影响判断", () => {
    const prev = report({ items: [{ group: "成果", title: "最佳论文提名" }] });
    const curr = report({ items: [{ group: "成果", title: "  最佳论文提名  " }] });

    const diff = diffReports(prev, curr);

    expect(diff.added).toHaveLength(0);
    expect(diff.kept).toHaveLength(1);
    expect(diff.dropped).toHaveLength(0);
  });

  it("同名但分组不同算两条：论文和成果里的同名条目不是一件事", () => {
    const prev = report({ items: [{ group: "论文", title: "同题目" }] });
    const curr = report({ items: [{ group: "成果", title: "同题目" }] });

    const diff = diffReports(prev, curr);

    expect(diff.added).toHaveLength(1);
    expect(diff.dropped).toHaveLength(1);
  });
});

describe("groupCounts / newReportId", () => {
  it("按分组计数，顺序按首次出现", () => {
    const counts = groupCounts([
      { group: "成果", title: "a" },
      { group: "论文", title: "b" },
      { group: "成果", title: "c" },
    ]);

    expect(counts).toEqual([
      { group: "成果", count: 2 },
      { group: "论文", count: 1 },
    ]);
  });

  it("id 不重复", () => {
    const ids = new Set(Array.from({ length: 200 }, () => newReportId()));
    expect(ids.size).toBe(200);
  });
});
