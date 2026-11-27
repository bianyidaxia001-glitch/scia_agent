/**
 * 操作历史面板的纯逻辑（C2）。
 *
 * 三种"错了不报错"的地方：
 * ① `detail` 每个模块结构不同 —— 取法写错只是面板出现空行；
 * ② `target_type` → 路由映射错了，点进去 404；
 * ③ 按天分组用了 `toISOString()`（UTC）—— 晚上 8 点后的记录会被分到"明天"。
 */
import { describe, expect, it } from "vitest";

import type { ActivityItem } from "@/types/api";
import {
  detailSummary,
  groupByDay,
  resultMeta,
  summaryText,
  targetRoute,
} from "@/utils/activity";

function item(overrides: Partial<ActivityItem> = {}): ActivityItem {
  return {
    id: "a1",
    action: "document.create",
    result: "success",
    target_type: "document",
    target_id: "d1",
    reason: null,
    detail: null,
    created_at: "2026-11-27T12:00:00",
    ...overrides,
  };
}

describe("targetRoute 目标路由", () => {
  it("已知类型给出对应页面", () => {
    expect(targetRoute("document")).toBe("/library");
    expect(targetRoute("idea")).toBe("/ideas");
    expect(targetRoute("experiment")).toBe("/experiments");
    expect(targetRoute("paper_draft")).toBe("/papers");
  });

  it("没有单条详情页的类型不给链接（硬造会让用户以为能定位到那一条）", () => {
    expect(targetRoute("document_set")).toBeNull();
    expect(targetRoute("graph")).toBeNull();
    expect(targetRoute("feedback")).toBeNull();
  });

  it("null 与未知类型都返回 null，不抛错", () => {
    expect(targetRoute(null)).toBeNull();
    expect(targetRoute("brand_new_type")).toBeNull();
  });
});

describe("detailSummary 从 detail 捞摘要", () => {
  it("优先取标题类字段（比数字有用得多）", () => {
    expect(detailSummary({ title: "激光熔覆工艺参数优化" })).toBe("激光熔覆工艺参数优化");
  });

  it("没有 title 时试 paper_title / name / filename", () => {
    expect(detailSummary({ paper_title: "某论文" })).toBe("某论文");
    expect(detailSummary({ filename: "a.docx" })).toBe("a.docx");
  });

  it("标题数组：两条以内全列", () => {
    expect(detailSummary({ merged_titles: ["甲", "乙"] })).toBe("甲、乙");
  });

  it("标题数组：超过两条用「等 N 个」收起，不铺满一行", () => {
    expect(detailSummary({ merged_titles: ["甲", "乙", "丙"] })).toBe("甲、乙 等 3 个");
  });

  it("标题优先于数量（merge 的 detail 里两者都有）", () => {
    const summary = detailSummary({ merged_titles: ["甲"], count: 3 });
    expect(summary).toBe("甲");
  });

  it("只有数量时翻译成中文，**不能出现英文键名**", () => {
    // 实测踩到：第一版直接拼 `${key} ${value}`，导出记录显示成「count 1」
    expect(detailSummary({ count: 12 })).toBe("涉及 12 项");
    expect(detailSummary({ bytes: 1805 })).toBe("1805 字节");
    expect(detailSummary({ samples: 30 })).toBe("30 条样本");
    for (const detail of [{ count: 1 }, { bytes: 37243 }, { samples: 5 }]) {
      const text = detailSummary(detail);
      expect(text).not.toMatch(/[a-z]{3,}/i);
    }
  });

  it("未登记的数字键不产生摘要（不猜，也不拼英文）", () => {
    // 猜"取第一个数字"会踩到 auto_imported: 0 那种坑（见下一条）
    expect(detailSummary({ weird_new_key: 7 })).toBe("");
  });

  it("数字 0 不产生摘要 —— 一条「0」的信息量约等于没有，误解却是实打实的", () => {
    /* 实测踩到：search.scheduled_run 的 detail 是
       `{result, sources, results, auto_imported: 0}`，没有一个登记过的键。
       第一版兜底"取第一个数字"取到 auto_imported=0，整行摘要就是「0」，
       而实际 results.crossref 是 50 条命中。 */
    expect(
      detailSummary({ result: "success", sources: ["crossref"], results: { crossref: 50 }, auto_imported: 0 }),
    ).toBe("");
    expect(detailSummary({ auto_imported: 0 })).toBe("");
  });

  it("检索式优先于数量：search.run 里 query 才是最想看的", () => {
    const detail = {
      batch_id: "fba8bd09-cabe-4c53-8371-dd26bad42828",
      query: "(residual stress) AND (additive manufacturing)",
      hits: 12,
    };
    const text = detailSummary(detail);
    expect(text).toContain("residual stress");
    expect(text).not.toContain("fba8bd09"), "batch_id 是给程序员排查用的，不该出现在摘要里";
  });

  it("超长检索式被截断（布尔组合能有几百字）", () => {
    const long = "a".repeat(200);
    const text = detailSummary({ query: long });
    expect(text.length).toBeLessThan(80);
    expect(text.endsWith("…")).toBe(true);
  });

  it("空 detail / null 返回空串（模板据此不渲染）", () => {
    expect(detailSummary(null)).toBe("");
    expect(detailSummary({})).toBe("");
  });

  it("类型不对的值被跳过，不抛错", () => {
    // title 该是字符串却是数字：不当作标题
    expect(detailSummary({ title: 123 })).toBe("");
    // 该是数组却是字符串 / 数组里没有字符串：跳过
    expect(detailSummary({ merged_titles: "不是数组" })).toBe("");
    expect(detailSummary({ merged_titles: [1, 2] })).toBe("");
  });

  it("数组里混入非字符串时只取字符串", () => {
    expect(detailSummary({ merged_titles: ["甲", 42, "乙"] })).toBe("甲、乙");
  });
});

describe("resultMeta 结果展示", () => {
  it("success 是正常色", () => {
    expect(resultMeta("success").tone).toBe("ok");
    expect(resultMeta("success").label).toBe("成功");
  });

  it("denied 与 failure 都要能被一眼看出，且各有说明", () => {
    const denied = resultMeta("denied");
    const failure = resultMeta("failure");
    expect(denied.tone).toBe("bad");
    expect(failure.tone).toBe("bad");
    expect(denied.hint).toContain("权限");
    expect(failure.hint).toContain("报错");
  });

  it("未知结果类型原样显示，不吞掉", () => {
    expect(resultMeta("partial").label).toBe("partial");
  });
});

describe("groupByDay 按天分组", () => {
  // 固定"现在"为本地时间 2026-11-27 21:00
  const now = new Date(2026, 10, 27, 21, 0, 0);

  it("今天与昨天用中文标签", () => {
    const groups = groupByDay(
      [
        item({ id: "t", created_at: "2026-11-27T10:00:00" }),
        item({ id: "y", created_at: "2026-11-26T10:00:00" }),
      ],
      now,
    );
    expect(groups.map((g) => g.label)).toEqual(["今天", "昨天"]);
  });

  it("更早的用日期", () => {
    const groups = groupByDay([item({ created_at: "2026-11-20T10:00:00" })], now);
    expect(groups[0]?.label).toBe("2026-11-20");
  });

  it("同一天的多条归到一组，且保持后端给的顺序（不重排）", () => {
    const groups = groupByDay(
      [
        item({ id: "a", created_at: "2026-11-27T18:00:00" }),
        item({ id: "b", created_at: "2026-11-27T09:00:00" }),
      ],
      now,
    );
    expect(groups).toHaveLength(1);
    expect(groups[0]?.items.map((x) => x.id)).toEqual(["a", "b"]);
  });

  it("**不能用 UTC 分组**：本地晚上 8 点后的记录不能被算成明天", () => {
    /* 这是本文件最重要的一条。
       后端给的是无时区标记的 UTC 串，`new Date(...)` 按本地解析 ——
       若用 `toISOString().slice(0,10)`，本地 2026-11-27 23:30 会被写成
       `2026-11-28`（UTC 是 15:30 同一天，但若换算方向相反就会错）。
       真正的坑：UTC 时间 2026-11-27T20:00 在本地是 11-28 04:00，
       用户看到的是"明天"，而"今天"的分类里没有它。 */
    const lateNight = new Date(2026, 10, 27, 23, 30, 0);
    const groups = groupByDay(
      [item({ created_at: "2026-11-27T15:30:00" })], // UTC 15:30 = 本地 23:30
      lateNight,
    );
    expect(groups[0]?.label).toBe("今天");
  });

  it("解析不出来的时间归到「时间未知」而不是丢掉", () => {
    const groups = groupByDay([item({ created_at: "不是时间" })], now);
    expect(groups[0]?.label).toBe("时间未知");
    expect(groups[0]?.items).toHaveLength(1);
  });

  it("空列表返回空数组", () => {
    expect(groupByDay([], now)).toEqual([]);
  });

  it("组 key 是日期串，可用于 v-for（同一天不会出现两个相同 key）", () => {
    const groups = groupByDay(
      [
        item({ id: "1", created_at: "2026-11-27T10:00:00" }),
        item({ id: "2", created_at: "2026-11-27T11:00:00" }),
        item({ id: "3", created_at: "2026-11-26T11:00:00" }),
      ],
      now,
    );
    const keys = groups.map((g) => g.key);
    expect(new Set(keys).size).toBe(keys.length);
  });
});

describe("summaryText 顶部统计", () => {
  it("没有记录时不显示", () => {
    expect(summaryText(0, 0)).toBe("");
  });

  it("全成功时只说总数（提失败是多余信息）", () => {
    expect(summaryText(12, 0)).toBe("共 12 条记录");
  });

  it("有失败时必须说出来 —— 用户最需要知道的就是这个", () => {
    expect(summaryText(12, 3)).toBe("共 12 条，其中 3 条没有成功");
  });
});
