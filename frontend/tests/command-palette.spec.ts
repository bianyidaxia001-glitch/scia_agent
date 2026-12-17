/**
 * 命令面板的注册表 / 页面组 / 最近访问（B2-13 / B2-14 / B2-15）。
 *
 * ## 为什么这三块要单测
 *
 * 它们的失败形态都是「面板打开着，但少了东西 / 点了没反应」——
 * 不报错、不白屏，肉眼要逐项对比才发现：
 *
 * 1. **注册表泄漏**：页面卸载没撤销 → 面板里出现别的页面的动作。
 *    HMR 重复注册 → 同一个动作出现两条。
 * 2. **页面组混进不可跳转的路由**：`/reviews/:id` 点了 404、`/forbidden` 跳错误页。
 * 3. **最近访问读坏数据**：localStorage 旧格式 → 面板渲染 `undefined`。
 *    而且这类错**只在升级过的浏览器里出现**，新装环境永远复现不了。
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  __clearActions,
  listActions,
  matchActions,
  registerActions,
  type CommandAction,
} from "@/composables/useCommandRegistry";
import { buildPageItems, matchPages } from "@/utils/commandPages";
import {
  MAX_RECENT,
  clearRecent,
  formatAgo,
  listRecent,
  pushRecent,
  recordPageVisit,
} from "@/utils/recentVisits";

function action(id: string, title: string, group = "测试", keywords: string[] = []): CommandAction {
  return { id, title, group, keywords, run: () => {} };
}

beforeEach(() => {
  __clearActions();
  localStorage.clear();
});

describe("动作注册表", () => {
  it("注册后能列出，撤销后消失", () => {
    const undo = registerActions([action("a.one", "生成文献综述")]);
    expect(listActions().map((item) => item.id)).toEqual(["a.one"]);

    undo();
    expect(listActions()).toEqual([]);
  });

  it("重复注册同一 id 不会出现两条（HMR 场景）", () => {
    registerActions([action("a.one", "生成文献综述")]);
    registerActions([action("a.one", "生成文献综述")]);
    expect(listActions()).toHaveLength(1);
  });

  it("重复注册时后者覆盖前者（拿最新闭包）", () => {
    const first = vi.fn();
    const second = vi.fn();
    registerActions([{ ...action("a.one", "生成"), run: first }]);
    registerActions([{ ...action("a.one", "生成"), run: second }]);

    listActions()[0].run();
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });

  it("部分撤销只删自己注册的那批", () => {
    const undoA = registerActions([action("a.one", "一")]);
    registerActions([action("b.two", "二")]);
    undoA();
    expect(listActions().map((item) => item.id)).toEqual(["b.two"]);
  });

  it("保持注册顺序（本页动作在前靠它）", () => {
    registerActions([action("a.one", "一"), action("a.two", "二")]);
    registerActions([action("b.three", "三")]);
    expect(listActions().map((item) => item.id)).toEqual(["a.one", "a.two", "b.three"]);
  });
});

describe("动作匹配", () => {
  it("空查询返回全部", () => {
    registerActions([action("a.one", "一"), action("a.two", "二")]);
    expect(matchActions("")).toHaveLength(2);
    expect(matchActions("   ")).toHaveLength(2);
  });

  it("匹配标题（大小写不敏感）", () => {
    registerActions([action("a.one", "导出组会 PPT")]);
    expect(matchActions("ppt")).toHaveLength(1);
    expect(matchActions("PPT")).toHaveLength(1);
    expect(matchActions("组会")).toHaveLength(1);
    expect(matchActions("不存在的词")).toHaveLength(0);
  });

  it("匹配 keywords（英文缩写也能搜到中文动作）", () => {
    registerActions([action("a.one", "文献检索", "检索", ["search", "联网"])]);
    expect(matchActions("search")).toHaveLength(1);
    expect(matchActions("联网")).toHaveLength(1);
  });

  it("匹配分组名", () => {
    registerActions([action("a.one", "生成", "综述")]);
    expect(matchActions("综述")).toHaveLength(1);
  });
});

describe("页面组", () => {
  /** 造一个最小 router 替身：只实现 getRoutes()。 */
  function fakeRouter(routes: Array<Record<string, unknown>>) {
    return { getRoutes: () => routes } as never;
  }

  it("抽出有 title 的路由", () => {
    const items = buildPageItems(
      fakeRouter([
        { path: "/library", meta: { title: "文献库" } },
        { path: "/papers", meta: { title: "论文撰写" } },
      ]),
    );
    expect(items.map((item) => item.title)).toEqual(["文献库", "论文撰写"]);
  });

  it("跳过 public / hidden / 动态路由 / 重定向 / 无 title", () => {
    const items = buildPageItems(
      fakeRouter([
        { path: "/login", meta: { title: "登录", public: true } },
        { path: "/forbidden", meta: { title: "无权访问", hidden: true } },
        { path: "/reviews/:id", meta: { title: "综述详情" } },
        { path: "/schematic", redirect: "/figures", meta: { title: "示意图" } },
        { path: "/no-title", meta: {} },
        { path: "/library", meta: { title: "文献库" } },
      ]),
    );
    // 只剩最后一个：这四条跳过规则都是「点了会 404 / 跳错误页」的真实原因
    expect(items.map((item) => item.path)).toEqual(["/library"]);
  });

  it("路径段进搜索词（记 URL 的人也能搜到）", () => {
    const items = buildPageItems(
      fakeRouter([{ path: "/admin/audit-logs", meta: { title: "审计日志" } }]),
    );
    expect(items[0].keywords).toContain("audit-logs");
    expect(matchPages(items, "audit")).toHaveLength(1);
    expect(matchPages(items, "审计")).toHaveLength(1);
  });

  it("按角色过滤：meta.roles 不含当前角色 → 不列（大模型对比 / 管理页学生搜不到）", () => {
    const routes = [
      { path: "/llm-compare", meta: { title: "大模型对比", roles: ["admin"] } },
      { path: "/admin/users", meta: { title: "会员审核", roles: ["admin"] } },
      { path: "/library", meta: { title: "文献库" } },
    ];
    expect(buildPageItems(fakeRouter(routes), "member").map((i) => i.path)).toEqual(["/library"]);
    expect(buildPageItems(fakeRouter(routes), "mentor").map((i) => i.path)).toEqual(["/library"]);
    expect(buildPageItems(fakeRouter(routes), "admin").map((i) => i.path)).toEqual([
      "/llm-compare",
      "/admin/users",
      "/library",
    ]);
  });

  it("不给角色时不过滤（老调用方保持原行为）", () => {
    const routes = [{ path: "/llm-compare", meta: { title: "大模型对比", roles: ["admin"] } }];
    expect(buildPageItems(fakeRouter(routes)).map((i) => i.path)).toEqual(["/llm-compare"]);
  });

  it("空查询返回全部页面", () => {
    const items = buildPageItems(
      fakeRouter([
        { path: "/a", meta: { title: "甲" } },
        { path: "/b", meta: { title: "乙" } },
      ]),
    );
    expect(matchPages(items, "")).toHaveLength(2);
  });
});

describe("最近访问", () => {
  it("push 后能读回，最新在前", () => {
    pushRecent({ kind: "page", id: "/a", title: "甲", route: "/a" });
    pushRecent({ kind: "page", id: "/b", title: "乙", route: "/b" });
    expect(listRecent().map((item) => item.id)).toEqual(["/b", "/a"]);
  });

  it("同 kind 同 id 只留一条（重复访问同一页不堆积）", () => {
    pushRecent({ kind: "page", id: "/a", title: "甲", route: "/a" });
    pushRecent({ kind: "page", id: "/a", title: "甲（改名后）", route: "/a" });
    const items = listRecent();
    expect(items).toHaveLength(1);
    // 标题要跟着更新：否则「最近」里显示旧名，点进去发现名字不对
    expect(items[0].title).toBe("甲（改名后）");
  });

  it("不同 kind 同 id 算两条（页面 /a 与某内容 id 恰为 /a 极少但要正确）", () => {
    pushRecent({ kind: "page", id: "x", title: "页", route: "/a" });
    pushRecent({ kind: "review", id: "x", title: "综述", route: "/reviews" });
    expect(listRecent()).toHaveLength(2);
  });

  it("超出上限时截断到 MAX_RECENT", () => {
    for (let i = 0; i < MAX_RECENT + 5; i += 1) {
      pushRecent({ kind: "page", id: `/p${i}`, title: `页 ${i}`, route: `/p${i}` });
    }
    expect(listRecent()).toHaveLength(MAX_RECENT);
  });

  it("localStorage 损坏时返回空数组，不抛异常", () => {
    localStorage.setItem("scia_recent_visits", "{ not json");
    expect(listRecent()).toEqual([]);
  });

  it("localStorage 里是对象不是数组时返回空数组", () => {
    localStorage.setItem("scia_recent_visits", JSON.stringify({ a: 1 }));
    expect(listRecent()).toEqual([]);
  });

  it("坏条目被过滤，好条目保留", () => {
    localStorage.setItem(
      "scia_recent_visits",
      JSON.stringify([
        { kind: "page", id: "/a", title: "甲", route: "/a", at: Date.now() },
        { kind: "page", id: "/b" }, // 缺 title/route/at
        null,
        "字符串",
      ]),
    );
    expect(listRecent()).toHaveLength(1);
    expect(listRecent()[0].id).toBe("/a");
  });

  it("clearRecent 清空", () => {
    pushRecent({ kind: "page", id: "/a", title: "甲", route: "/a" });
    clearRecent();
    expect(listRecent()).toEqual([]);
  });

  it("recordPageVisit 用 path 做去重键", () => {
    recordPageVisit("/library", "文献库");
    recordPageVisit("/library", "文献库");
    expect(listRecent()).toHaveLength(1);
    expect(listRecent()[0].kind).toBe("page");
  });

  it("最多只存 MAX_RECENT 条（写的时候就截断，不只是读的时候）", () => {
    for (let i = 0; i < MAX_RECENT + 5; i += 1) {
      pushRecent({ kind: "page", id: `/p${i}`, title: `页 ${i}`, route: `/p${i}` });
    }
    const stored = JSON.parse(localStorage.getItem("scia_recent_visits") ?? "[]");
    expect(stored).toHaveLength(MAX_RECENT);
  });
});

describe("formatAgo", () => {
  const now = Date.UTC(2026, 11, 4, 12, 0, 0);

  it("各档位说人话", () => {
    expect(formatAgo(now - 30 * 1000, now)).toBe("刚刚");
    expect(formatAgo(now - 3 * 60 * 1000, now)).toBe("3 分钟前");
    expect(formatAgo(now - 2 * 3600 * 1000, now)).toBe("2 小时前");
    expect(formatAgo(now - 5 * 86400 * 1000, now)).toBe("5 天前");
  });

  it("超过 30 天退回日期", () => {
    const old = Date.UTC(2026, 0, 15);
    expect(formatAgo(old, now)).toBe("2026-01-15");
  });

  it("未来时间不出现负数", () => {
    expect(formatAgo(now + 60 * 1000, now)).toBe("刚刚");
  });
});
