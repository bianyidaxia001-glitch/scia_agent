/**
 * 「继续上次」的本地记录（B6-2）。
 *
 * ## 守什么
 *
 * 这个工具的价值全在**边界**上：
 * 过期记录不能显示（一周前的「继续上次」是误导）、
 * 换账号要清空（不能把上一个人的论文标题显示给下一个人）、
 * 坏数据不能崩（它只是锦上添花，不能拖垮首页）。
 *
 * 正常路径（存了再读能拿到）反而没什么可测的。
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  LAST_VISIT_MAX_AGE_DAYS,
  clearLastVisit,
  describeVisit,
  readLastVisit,
  rememberVisit,
} from "@/utils/lastVisit";

const KEY = "scia_last_visit";
const DAY = 24 * 60 * 60 * 1000;

function isoDaysAgo(days: number, now: number = Date.now()): string {
  return new Date(now - days * DAY).toISOString();
}

beforeEach(() => {
  window.localStorage.clear();
});

describe("rememberVisit / readLastVisit", () => {
  it("存了再读能拿到同样的内容", () => {
    rememberVisit({ path: "/reviews", label: "综述", detail: "第 3 节" });
    const visit = readLastVisit();

    expect(visit).not.toBeNull();
    expect(visit!.path).toBe("/reviews");
    expect(visit!.label).toBe("综述");
    expect(visit!.detail).toBe("第 3 节");
  });

  it("home 不记（记了会变成「继续上次：工作台」，点了没反应）", () => {
    rememberVisit({ path: "/", label: "工作台", detail: "" });
    expect(readLastVisit()).toBeNull();
  });

  it("登录 / 注册不记（那不是工作内容）", () => {
    rememberVisit({ path: "/login", label: "登录", detail: "" });
    expect(readLastVisit()).toBeNull();

    rememberVisit({ path: "/register", label: "注册", detail: "" });
    expect(readLastVisit()).toBeNull();
  });

  it("后台管理页不记（运维动作不是「上次的工作」）", () => {
    rememberVisit({ path: "/admin/users", label: "会员审核", detail: "" });
    expect(readLastVisit()).toBeNull();
  });

  it("空 label 不记（没有名字就没法显示）", () => {
    rememberVisit({ path: "/papers", label: "   ", detail: "" });
    expect(readLastVisit()).toBeNull();
  });

  it("超过 7 天的记录当作没有（一周没来，「继续上次」已无意义）", () => {
    const now = Date.now();
    window.localStorage.setItem(
      KEY,
      JSON.stringify({
        path: "/reviews",
        label: "综述",
        detail: "",
        at: isoDaysAgo(LAST_VISIT_MAX_AGE_DAYS + 1, now),
      }),
    );

    expect(readLastVisit(now)).toBeNull();
  });

  it("刚好在 7 天内仍然有效", () => {
    const now = Date.now();
    window.localStorage.setItem(
      KEY,
      JSON.stringify({
        path: "/reviews",
        label: "综述",
        detail: "",
        at: isoDaysAgo(LAST_VISIT_MAX_AGE_DAYS - 0.1, now),
      }),
    );

    expect(readLastVisit(now)).not.toBeNull();
  });

  it("未来的时间当作过期（改了系统时钟的记录不可信）", () => {
    const now = Date.now();
    window.localStorage.setItem(
      KEY,
      JSON.stringify({
        path: "/papers",
        label: "论文",
        detail: "",
        at: new Date(now + 2 * DAY).toISOString(),
      }),
    );

    expect(readLastVisit(now)).toBeNull();
  });

  it("坏 JSON 返回 null，不抛异常", () => {
    window.localStorage.setItem(KEY, "{不是 JSON");
    expect(readLastVisit()).toBeNull();
  });

  it("字段缺失返回 null（不能让首页渲染出「继续上次：undefined」）", () => {
    window.localStorage.setItem(KEY, JSON.stringify({ path: "/papers" }));
    expect(readLastVisit()).toBeNull();
  });

  it("字段类型不对返回 null", () => {
    window.localStorage.setItem(
      KEY,
      JSON.stringify({ path: 123, label: "论文", detail: "", at: new Date().toISOString() }),
    );
    expect(readLastVisit()).toBeNull();
  });
});

describe("clearLastVisit", () => {
  it("清空之后读不到", () => {
    rememberVisit({ path: "/papers", label: "论文", detail: "" });
    expect(readLastVisit()).not.toBeNull();

    clearLastVisit();
    expect(readLastVisit()).toBeNull();
  });

  it("没存过时调用也不抛", () => {
    expect(() => clearLastVisit()).not.toThrow();
  });
});

describe("describeVisit", () => {
  it("有 detail 时用「· 」连接", () => {
    expect(
      describeVisit({ path: "/reviews", label: "综述", detail: "第 3 节", at: "" }),
    ).toBe("综述 · 第 3 节");
  });

  it("detail 为空时不留下悬空的点", () => {
    expect(describeVisit({ path: "/papers", label: "论文", detail: "", at: "" })).toBe("论文");
  });

  it("detail 只有空白也当作空", () => {
    expect(describeVisit({ path: "/papers", label: "论文", detail: "   ", at: "" })).toBe(
      "论文",
    );
  });
});

describe("localStorage 不可用时的降级", () => {
  it("写入抛异常不崩（隐私模式 / 配额满）", () => {
    const spy = vi.spyOn(window.localStorage, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });

    expect(() =>
      rememberVisit({ path: "/papers", label: "论文", detail: "" }),
    ).not.toThrow();

    spy.mockRestore();
  });

  it("读取抛异常返回 null", () => {
    const spy = vi.spyOn(window.localStorage, "getItem").mockImplementation(() => {
      throw new Error("SecurityError");
    });

    expect(readLastVisit()).toBeNull();

    spy.mockRestore();
  });
});
