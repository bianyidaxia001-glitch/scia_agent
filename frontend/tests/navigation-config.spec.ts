/**
 * 全局导航配置（L1-1）。
 *
 * ## 为什么这些判断值得单测
 *
 * 侧栏的错误都是**看起来很对**的那种：
 *
 * 1. 同一个旧路径被两个工作台吸收 → 点进去侧栏亮两项，或者亮错一项。
 *    这种错在 26 页验收里看不出来（那只测主区域）。
 * 2. 某个旧路径谁都没吸收 → 点进去侧栏一项都不亮，用户以为"我离开系统了"。
 * 3. 工作台自己的地址出现在 `absorbs` 里 → 高亮逻辑打架（两处命中）。
 * 4. `/admin/*` 这类不该归任何工作台的路径被误吸收 → 管理端侧栏高亮错位。
 */

import { describe, expect, it } from "vitest";

import {
  NAV_ITEMS,
  pagesOf,
  REDIRECT_TO,
  workbenchOf,
  type NavKey,
} from "@/config/navigation";

/** 所有被吸收的旧路径（展平）。 */
const allAbsorbed = NAV_ITEMS.flatMap((item) =>
  item.absorbs.map((path) => ({ path, from: item.key })),
);

describe("NAV_ITEMS 结构", () => {
  it("恰好 6 项，顺序固定", () => {
    expect(NAV_ITEMS.map((item) => item.key)).toEqual([
      "home",
      "material",
      "ideate",
      "verify",
      "write",
      "message",
    ]);
  });

  it("每项都有非空 label / icon / path", () => {
    for (const item of NAV_ITEMS) {
      expect(item.label.length, `${item.key} 缺 label`).toBeGreaterThan(0);
      expect(item.icon.length, `${item.key} 缺 icon`).toBeGreaterThan(0);
      expect(item.path.startsWith("/"), `${item.key} 的 path 不以 / 开头`).toBe(true);
    }
  });

  it("路径不重复", () => {
    const paths = NAV_ITEMS.map((item) => item.path);
    expect(new Set(paths).size).toBe(paths.length);
  });

  it("【关键】同一旧路径不许被两个工作台吸收", () => {
    /* 这守的是「点进去亮两项 / 亮错一项」。
       历史上有过同类错：`/figures` 同时出现在「验证」组与扩展组，
       渲染不去重 → 侧栏出现两个「科研绘图」，而所有验收都绿。 */
    const seen = new Map<string, NavKey>();
    for (const { path, from } of allAbsorbed) {
      const prev = seen.get(path);
      expect(prev, `${path} 同时被 ${prev} 和 ${from} 吸收`).toBeUndefined();
      seen.set(path, from);
    }
  });

  it("【关键】工作台自己的地址不许出现在自己的 absorbs 里", () => {
    // 否则 workbenchOf 的"先查地址、再查吸收"两条分支会互相打架
    for (const item of NAV_ITEMS) {
      expect(item.absorbs.includes(item.path), `${item.key} 吸收了自己`).toBe(false);
    }
  });

  it("工作台 / 消息不吸收任何页面", () => {
    expect(pagesOf("home")).toEqual([]);
    expect(pagesOf("message")).toEqual([]);
  });

  it("材料 10 页、构思 3 页、验证 2 页、写作 4 页", () => {
    /* 验证是 2 而不是 3：`/schematic` 是重定向到 `/figures?tab=schematic` 的
       兼容路由，没有自己的页面，不该算作「被吸收的页面」。 */
    expect(pagesOf("material").length).toBe(10);
    expect(pagesOf("ideate").length).toBe(3);
    expect(pagesOf("verify").length).toBe(2);
    expect(pagesOf("write").length).toBe(4);
  });

  it("共吸收 19 个旧页面", () => {
    /* 账：路由表里 21 个业务页面（不含 `/schematic` 这个重定向），
       其中 `/llm-compare` 走用户菜单、`/feedback` 就是「消息」项本身、
       `/` 是工作台 —— 剩下的 19 个被四个工作台吸收。 */
    expect(allAbsorbed.length).toBe(19);
  });
});

describe("workbenchOf", () => {
  it("工作台自己的地址 → 自己", () => {
    expect(workbenchOf("/")).toBe("home");
    expect(workbenchOf("/material")).toBe("material");
    expect(workbenchOf("/ideate")).toBe("ideate");
    expect(workbenchOf("/verify")).toBe("verify");
    expect(workbenchOf("/write")).toBe("write");
    expect(workbenchOf("/feedback")).toBe("message");
  });

  it("【关键】过渡态：旧路径要归到吸收它的工作台", () => {
    /* `/material` 现在重定向到 `/library`，`route.path` 是 `/library`。
       不做反向映射的话，侧栏会一项都不亮 —— 用户以为"我离开系统了"。 */
    expect(workbenchOf("/library")).toBe("material");
    expect(workbenchOf("/reader")).toBe("material");
    expect(workbenchOf("/topics")).toBe("ideate");
    expect(workbenchOf("/experiments")).toBe("verify");
    expect(workbenchOf("/papers")).toBe("write");
  });

  it("每个被吸收的路径都能找回工作台", () => {
    for (const { path, from } of allAbsorbed) {
      expect(workbenchOf(path), `${path} 找不回工作台`).toBe(from);
    }
  });

  it("不归任何工作台的路径 → null", () => {
    // 这些走用户菜单或独立路由，侧栏本来就该无高亮
    expect(workbenchOf("/llm-compare")).toBeNull();
    expect(workbenchOf("/admin/users")).toBeNull();
    expect(workbenchOf("/admin/audit-logs")).toBeNull();
    expect(workbenchOf("/login")).toBeNull();
  });

  it("不存在的路径 → null（不是抛错）", () => {
    expect(workbenchOf("/nope")).toBeNull();
    expect(workbenchOf("")).toBeNull();
  });
});

describe("REDIRECT_TO 过渡映射", () => {
  it("四个工作台都有重定向目标", () => {
    expect(Object.keys(REDIRECT_TO).sort()).toEqual([
      "/ideate",
      "/material",
      "/verify",
      "/write",
    ]);
  });

  it("每个目标都指向真实存在的旧路径", () => {
    for (const [from, to] of Object.entries(REDIRECT_TO)) {
      expect(allAbsorbed.map((a) => a.path), `${from} → ${to} 的目标不存在`).toContain(to);
    }
  });

  it("重定向目标属于该工作台自己（不能把材料指到写作页）", () => {
    for (const [from, to] of Object.entries(REDIRECT_TO)) {
      expect(workbenchOf(to), `${from} 指到了别人的页面`).toBe(workbenchOf(from));
    }
  });
});
