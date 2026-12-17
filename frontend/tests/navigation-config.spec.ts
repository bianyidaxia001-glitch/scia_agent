/**
 * 全局导航配置。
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
 *
 * ## 2026-12-14：侧栏改成可展开，多了一层「叶子」
 *
 * 每条叶子有自己的 `to`（`/material?view=list` 或 `/search`），
 * 新增的三个函数（`activeNavIndex` / `subMenuOf` / `visibleFooter`）各有边界情况，
 * 所以各补一组用例 —— 尤其是「旧路径 → 哪条叶子高亮」这张映射表：
 * 它是 19 个 absorbs 路径与 19 条叶子之间的一致性，靠人手维护，漏一条就是一处白屏。
 */

import { describe, expect, it } from "vitest";

import {
  FOOTER_NAV,
  NAV_ITEMS,
  activeNavIndex,
  pagesOf,
  subMenuOf,
  toolsMenuIndex,
  visibleFooter,
  workbenchOf,
  type NavKey,
} from "@/config/navigation";

/** 所有被吸收的旧路径（展平）。 */
const allAbsorbed = NAV_ITEMS.flatMap((item) =>
  item.absorbs.map((path) => ({ path, from: item.key })),
);

/** 全部叶子（views + tools + 底部项）的 `to`，去重前的原样清单。 */
const allLeafTos = [
  ...NAV_ITEMS.flatMap((item) => [...(item.views ?? []), ...(item.tools ?? [])].map((l) => l.to)),
  ...FOOTER_NAV.flatMap((item) =>
    item.to !== undefined ? [item.to] : (item.children ?? []).map((c) => c.to),
  ),
];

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

  it("材料 11 页、构思 3 页、验证 2 页、写作 4 页", () => {
    /* 验证是 2 而不是 3：`/schematic` 是重定向到 `/figures?tab=schematic` 的
       兼容路由，没有自己的页面，不该算作「被吸收的页面」。
       材料 11 = 原来 10 + 趋势雷达 `/trends`（P7，2026-12-16）。 */
    expect(pagesOf("material").length).toBe(11);
    expect(pagesOf("ideate").length).toBe(3);
    expect(pagesOf("verify").length).toBe(2);
    expect(pagesOf("write").length).toBe(4);
  });

  it("共吸收 20 个旧页面", () => {
    /* 账：路由表里 22 个业务页面（不含 `/schematic` 这个重定向），
       其中 `/llm-compare` 走底部独立项、`/feedback` 就是「消息」项本身、
       `/` 是工作台 —— 剩下的 20 个被四个工作台吸收（含 P7 的 `/trends`）。 */
    expect(allAbsorbed.length).toBe(20);
  });
});

describe("侧栏子项（views / tools，2026-12-14）", () => {
  it("四个工作台有 views，工作台与消息没有", () => {
    for (const item of NAV_ITEMS) {
      if (item.key === "home" || item.key === "message") {
        expect(item.views, `${item.key} 不该有 views`).toBeUndefined();
      } else {
        expect((item.views ?? []).length, `${item.key} 没有 views`).toBeGreaterThan(0);
      }
    }
  });

  it("各工作台的 views 顺序 = 页签顺序（第一个是默认视图）", () => {
    const tos = (k: NavKey) =>
      (NAV_ITEMS.find((i) => i.key === k)?.views ?? []).map((v) => v.to);
    expect(tos("material")).toEqual([
      "/material?view=list",
      "/material?view=read",
      "/material?view=ask",
      "/material?view=note",
    ]);
    expect(tos("ideate")).toEqual([
      "/ideate?view=topic",
      "/ideate?view=plan",
      "/ideate?view=discuss",
      // P3 开题报告（2026-12-16）：排最后
      "/ideate?view=proposal",
    ]);
    expect(tos("verify")).toEqual(["/verify?view=experiment", "/verify?view=figure"]);
    expect(tos("write")).toEqual([
      "/write?view=review",
      "/write?view=paper",
      "/write?view=submit",
      "/write?view=output",
      // P1 文献矩阵 / P2 答辩模拟（2026-12-16）：排最后，前四个的顺序有 menu-structure 测试钉着
      "/write?view=matrix",
      "/write?view=defense",
    ]);
  });

  it("【关键】所有叶子 to 互不重复（重复 = 点进去亮两项）", () => {
    expect(new Set(allLeafTos).size).toBe(allLeafTos.length);
  });

  it("views 的 to 都是「工作台地址?view=xxx」；tools 与底部都是纯路径", () => {
    for (const item of NAV_ITEMS) {
      for (const v of item.views ?? []) {
        expect(v.to.startsWith(`${item.path}?view=`), `${v.to} 不是 ${item.path} 的 view`).toBe(
          true,
        );
      }
      for (const t of item.tools ?? []) {
        expect(t.to.includes("?"), `工具 ${t.to} 不该带 query`).toBe(false);
      }
    }
    for (const f of FOOTER_NAV) {
      if (f.to !== undefined) expect(f.to.includes("?")).toBe(false);
      for (const c of f.children ?? []) expect(c.to.includes("?")).toBe(false);
    }
  });

  it("每条叶子都有非空 label", () => {
    for (const item of NAV_ITEMS) {
      for (const leaf of [...(item.views ?? []), ...(item.tools ?? [])]) {
        expect(leaf.label.trim().length, `${leaf.to} 缺 label`).toBeGreaterThan(0);
      }
    }
  });

  it("【关键】absorbs 里的每个旧路径，都被某个 view 的 aliases 或某个 tool 覆盖", () => {
    /* 漏一个的表现：从书签打开 /library 这种地址，侧栏一项都不亮。
       19 条 absorbs ↔ 19 条叶子（13 views + 6 tools）必须一一对上。 */
    for (const item of NAV_ITEMS) {
      const toolPaths = (item.tools ?? []).map((t) => t.to);
      const aliasPaths = (item.views ?? []).flatMap((v) => v.aliases ?? []);
      const rest = item.absorbs.filter((p) => !toolPaths.includes(p));
      expect(new Set(aliasPaths), `${item.key} 的 aliases 与 absorbs-tools 对不上`).toEqual(
        new Set(rest),
      );
    }
  });

  it("材料有 7 个工具，其余工作台没有 tools", () => {
    const material = NAV_ITEMS.find((i) => i.key === "material");
    expect((material?.tools ?? []).map((t) => t.to)).toEqual([
      "/search",
      "/knowledge",
      "/domain",
      "/briefs",
      "/graph",
      "/trends",
      "/vision",
    ]);
    for (const item of NAV_ITEMS) {
      if (item.key === "material") continue;
      expect(item.tools ?? [], `${item.key} 不该有 tools`).toEqual([]);
    }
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

describe("activeNavIndex（当前该高亮哪条叶子）", () => {
  it("工作台根 → 第一个页签", () => {
    expect(activeNavIndex("/")).toBe("/");
    expect(activeNavIndex("/material")).toBe("/material?view=list");
    expect(activeNavIndex("/ideate")).toBe("/ideate?view=topic");
    expect(activeNavIndex("/verify")).toBe("/verify?view=experiment");
    expect(activeNavIndex("/write")).toBe("/write?view=review");
  });

  it("带 ?view= 时落在对应页签", () => {
    expect(activeNavIndex("/material", "read")).toBe("/material?view=read");
    expect(activeNavIndex("/material", "note")).toBe("/material?view=note");
    expect(activeNavIndex("/ideate", "plan")).toBe("/ideate?view=plan");
    expect(activeNavIndex("/write", "output")).toBe("/write?view=output");
  });

  it("?view= 不认识 → 回落第一个页签（不是空串）", () => {
    expect(activeNavIndex("/material", "nope")).toBe("/material?view=list");
    expect(activeNavIndex("/material", "")).toBe("/material?view=list");
  });

  it("【关键】旧路径 → 对应的那一条页签（靠 aliases）", () => {
    expect(activeNavIndex("/library")).toBe("/material?view=list");
    expect(activeNavIndex("/reader")).toBe("/material?view=read");
    expect(activeNavIndex("/qa")).toBe("/material?view=ask");
    expect(activeNavIndex("/notes")).toBe("/material?view=note");
    expect(activeNavIndex("/topics")).toBe("/ideate?view=topic");
    expect(activeNavIndex("/ideas")).toBe("/ideate?view=plan");
    expect(activeNavIndex("/agents")).toBe("/ideate?view=discuss");
    expect(activeNavIndex("/experiments")).toBe("/verify?view=experiment");
    expect(activeNavIndex("/figures")).toBe("/verify?view=figure");
    expect(activeNavIndex("/reviews")).toBe("/write?view=review");
    expect(activeNavIndex("/papers")).toBe("/write?view=paper");
    expect(activeNavIndex("/submissions")).toBe("/write?view=submit");
    expect(activeNavIndex("/achievements")).toBe("/write?view=output");
  });

  it("工具页 / 底部项：index 就是路径（不回退到所属工作台）", () => {
    expect(activeNavIndex("/search")).toBe("/search");
    expect(activeNavIndex("/knowledge")).toBe("/knowledge");
    expect(activeNavIndex("/vision")).toBe("/vision");
    expect(activeNavIndex("/llm-compare")).toBe("/llm-compare");
    expect(activeNavIndex("/admin/users")).toBe("/admin/users");
    expect(activeNavIndex("/admin/mentor")).toBe("/admin/mentor");
    expect(activeNavIndex("/feedback")).toBe("/feedback");
  });

  it("认不出的地址 → 原样返回（侧栏不亮，不是乱亮）", () => {
    expect(activeNavIndex("/login")).toBe("/login");
    expect(activeNavIndex("/nope")).toBe("/nope");
  });

  it("【关键】19 个旧路径的返回值必须都是一条真实存在的叶子", () => {
    /* 这条把 aliases 与 views 钉在一起：若某条别名打错字，
       activeNavIndex 会返回一个「谁都不匹配」的字符串 → 侧栏空白。 */
    const leafSet = new Set(allLeafTos);
    for (const { path } of allAbsorbed) {
      expect(leafSet.has(activeNavIndex(path)), `${path} → ${activeNavIndex(path)} 不是叶子`).toBe(
        true,
      );
    }
  });
});

describe("subMenuOf（这条叶子在哪一行可折叠子菜单里，用于自动展开）", () => {
  it("2026-12-16 平铺之后，页签子项不再属于任何可折叠组", () => {
    /* 平铺：材料 / 构思 / 验证 / 写作 的子项直接列在组标题下 —— 没有「要不要展开」这回事。
       若这里回非 null，说明有人又把四组做回了折叠（或忘了删旧索引），
       DefaultLayout 会去 open() 一个不存在的 sub-menu。 */
    for (const t of ["/material?view=list", "/ideate?view=plan", "/verify?view=figure", "/write?view=output"]) {
      expect(subMenuOf(t), `${t} 不该在任何可折叠组里`).toBeNull();
    }
  });

  it("「工具」的 7 个页面 → 材料组下的工具折叠行", () => {
    const tools = NAV_ITEMS.find((item) => item.key === "material")?.tools ?? [];
    expect(tools).toHaveLength(7);
    for (const leaf of tools) {
      expect(subMenuOf(leaf.to), `${leaf.to} 没落到工具折叠行`).toBe(toolsMenuIndex("material"));
    }
    expect(toolsMenuIndex("material")).toBe("material:tools");
  });

  it("底部管理页 → 系统管理；大模型对比是独立项 → null", () => {
    expect(subMenuOf("/admin/users")).toBe("admin");
    expect(subMenuOf("/admin/mentor")).toBe("admin");
    expect(subMenuOf("/admin/audit-logs")).toBe("admin");
    expect(subMenuOf("/llm-compare")).toBeNull();
  });

  it("不属于任何可折叠组的叶子 → null", () => {
    expect(subMenuOf("/")).toBeNull();
    expect(subMenuOf("/feedback")).toBeNull();
    expect(subMenuOf("/nope")).toBeNull();
  });
});

describe("visibleFooter（底部项按角色过滤）", () => {
  const kids = (role: Parameters<typeof visibleFooter>[0]) =>
    visibleFooter(role).find((i) => i.key === "admin")?.children?.map((c) => c.to);

  it("学生 / 访客：底部整块为空 —— 「大模型对比」是开发工具，不给他们看（2026-12-17）", () => {
    for (const role of ["member", "guest", undefined] as const) {
      expect(visibleFooter(role)).toEqual([]);
    }
  });

  it("导师：看不到「大模型对比」，系统管理里只见「导师工作台」", () => {
    expect(visibleFooter("mentor").map((i) => i.key)).toEqual(["admin"]);
    expect(kids("mentor")).toEqual(["/admin/mentor"]);
  });

  it("管理员：大模型对比 + 系统管理三项全有", () => {
    expect(visibleFooter("admin").map((i) => i.key)).toEqual(["llm-compare", "admin"]);
    expect(kids("admin")).toEqual([
      "/admin/users",
      "/admin/mentor",
      "/admin/audit-logs",
    ]);
  });

  it("「大模型对比」的 roles 只含 admin（不是「谁都能看」）", () => {
    const item = FOOTER_NAV.find((f) => f.key === "llm-compare");
    expect(item?.roles).toEqual(["admin"]);
  });
});
