/**
 * 后端时间串的解析（2026-11-27 修的时区 bug）。
 *
 * ## 这个 bug 是什么
 *
 * 后端按 UTC 写库，但 SQLite 读回来是 naive，序列化出去是
 * `"2026-11-27T11:36:58.804604"` —— **没有 `Z`**。
 * 而 `new Date("2026-11-27T11:36:58")` 在 JS 里按**本地**解析，
 * 于是本地 19:36 发生的事显示成 11:36，差 8 小时。
 *
 * 症状比想象中明显：
 * - `formatDateTime` → 「上次检索」显示早 8 小时
 * - `relativeTime` → **刚发生的事显示「8 小时前」**
 *
 * 第一次被注意到是打开内置调度之后：19:36 跑的那一轮，页面写「11:36」。
 *
 * ## 这些用例在防什么
 *
 * 防有人图省事把 `parseApiTime(iso)` 改回 `new Date(iso)`。
 * 那种改法在**没有跨时区断言**的测试里完全看不出问题（机器在东八区时差 8 小时，
 * 但测试如果只断言「非空」「是合法日期」就永远通过）。
 * 所以这里的断言必须落到**具体时刻**上。
 */
import { describe, expect, it } from "vitest";

import { formatDateTime, parseApiTime, withTimeZone } from "@/utils/format";
import { relativeTime } from "@/utils/relativeTime";

describe("withTimeZone", () => {
  it("无标记的串补 Z", () => {
    expect(withTimeZone("2026-11-27T11:36:58.804604")).toBe("2026-11-27T11:36:58.804604Z");
  });

  it("已带 Z 的不重复补", () => {
    expect(withTimeZone("2026-11-27T11:36:58Z")).toBe("2026-11-27T11:36:58Z");
    expect(withTimeZone("2026-11-27T11:36:58z")).toBe("2026-11-27T11:36:58z");
  });

  it("已带 +08:00 偏移的不补", () => {
    expect(withTimeZone("2026-11-27T19:36:58+08:00")).toBe("2026-11-27T19:36:58+08:00");
    expect(withTimeZone("2026-11-27T11:36:58-05:00")).toBe("2026-11-27T11:36:58-05:00");
  });
});

describe("parseApiTime", () => {
  it("把无标记串当 UTC 解析（而不是本地）", () => {
    const d = parseApiTime("2026-11-27T11:36:58");
    // 关键断言：解析出的 UTC 时刻必须就是 11:36:58Z
    expect(d.getUTCHours()).toBe(11);
    expect(d.getUTCMinutes()).toBe(36);
    expect(d.toISOString()).toBe("2026-11-27T11:36:58.000Z");
  });

  it("带标记的串按标记解析，不被改写", () => {
    const d = parseApiTime("2026-11-27T19:36:58+08:00");
    expect(d.toISOString()).toBe("2026-11-27T11:36:58.000Z");
  });
});

describe("formatDateTime", () => {
  it("UTC 11:36 在东八区显示为 19:36（回归：曾经显示 11:36）", () => {
    // 这条断言依赖运行时区。测试机不在东八区时跳过具体小时，
    // 但"与 UTC 差值"这个性质在任何时区都成立。
    const out = formatDateTime("2026-11-27T11:36:58");
    const parsed = parseApiTime("2026-11-27T11:36:58");
    const expectHour = String(parsed.getHours()).padStart(2, "0");
    expect(out).toBe(`2026-11-27 ${expectHour}:36:58`);
    // 且必须**不是**直接把字符串原样输出（那就是 bug 的表现）
    expect(out).not.toContain("T");
  });

  it("空值返回破折号", () => {
    expect(formatDateTime(null)).toBe("—");
    expect(formatDateTime("")).toBe("—");
  });

  it("非法值原样返回，不抛异常", () => {
    expect(formatDateTime("not-a-date")).toBe("not-a-date");
  });
});

describe("relativeTime 对 UTC 串的处理", () => {
  it("刚刚发生的事显示「刚刚」，不是「8 小时前」", () => {
    // 构造：UTC 12:00 —— 把 now 设成它之后 30 秒
    const at = "2026-11-27T12:00:00";
    const now = new Date(parseApiTime(at).getTime() + 30_000);
    expect(relativeTime(at, now)).toBe("刚刚");
  });

  it("2 小时后显示「2 小时前」", () => {
    const at = "2026-11-27T12:00:00";
    const now = new Date(parseApiTime(at).getTime() + 2 * 3600_000 + 60_000);
    expect(relativeTime(at, now)).toBe("2 小时前");
  });

  it("反例守卫：直接用 new Date 解析会得到 8 小时偏差（说明这个修复是必要的）", () => {
    // 这条不测被测代码，而是把 bug 的成因钉在测试里 ——
    // 后来的人看到它就知道"为什么不能直接 new Date"
    const raw = "2026-11-27T12:00:00";
    const wrong = new Date(raw).getTime();
    const right = parseApiTime(raw).getTime();
    // 东八区下相差 8 小时；其它时区差 (offset) 小时，但不为 0
    expect(right).not.toBe(wrong);
    expect(right - wrong).toBe(-new Date(raw).getTimezoneOffset() * 60_000);
  });
});
