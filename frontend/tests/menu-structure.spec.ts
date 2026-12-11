/**
 * 导航结构（L1-1 重写，2026-12-11）。
 *
 * ## 这个文件的历史
 *
 * 原版静态扫描 `DefaultLayout.vue` 里的 `MENU_STAGES` / `EXTRA_MENU_ORDER` /
 * `MENU_LABELS` / `MENU_ICONS` 四个常量。侧栏收敛为 6 项后，这些常量迁到
 * `config/navigation.ts` 与 `config/menuLabels.ts`，扫描目标随之改变。
 *
 * **但四条断言的意图全部保留**，它们是两次真实事故的产物：
 *
 * 1. `/figures` 同时写在「验证」组和扩展组，渲染不去重 → 侧栏出现两个「科研绘图」，
 *    而 26 页验收只测主区域、不测侧栏，两边都没报错。
 * 2. 某个 path 只加了 `MENU_STAGES`、忘了 `MENU_LABELS` → 侧栏出现一行空白
 *    （模板回落到 `MENU_LABELS[path] ?? path`，显示的是 `/figures` 这种英文路径）。
 *
 * 现在「同一路径不被两处吸收」在 `navigation-config.spec.ts` 里（它 import 真实模块，
 * 比正则扫源码更硬）。本文件补的是**跨两个文件的覆盖性检查**：
 * `NAV_ITEMS` 与 `MENU_LABELS` 是否对得上，以及**模板是否真的换成了新数据源**。
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { NAV_ITEMS, workbenchOf } from "@/config/navigation";
import { MENU_LABELS } from "@/config/menuLabels";

const LAYOUT = readFileSync(resolve(__dirname, "../src/layouts/DefaultLayout.vue"), "utf8");

/** 所有被吸收的旧路径。 */
const absorbed = NAV_ITEMS.flatMap((item) =>
  item.absorbs.map((path) => ({ path, from: item.key })),
);

describe("侧栏渲染来源", () => {
  it("模板从 NAV_ITEMS 渲染，不再内联菜单数组", () => {
    /* 这条防的是「改了 navigation.ts 但模板还在用旧常量」。
       若有人把旧常量留着同时加新循环，侧栏会渲染两遍（15 + 6 = 21 行），
       而类型检查全过 —— 只有真看侧栏才发现。 */
    expect(LAYOUT).toContain('v-for="item in NAV_ITEMS"');
    expect(LAYOUT).not.toContain("v-for=\"stage in MENU_STAGES\"");
    /* 检查「定义」而不是「提及」：迁移说明的注释里会出现这些名字
       （"这里原来有 MENU_ICONS / MENU_STAGES / EXTRA_MENU_ORDER"），
       用裸 contains 会把这句说明当成违规。 */
    expect(LAYOUT).not.toMatch(/const EXTRA_MENU_ORDER/);
    expect(LAYOUT).not.toMatch(/const ADMIN_MENU_ORDER/);
  });

  it("侧栏不再有阶段分组标签与折叠行", () => {
    // 6 项在 1280×800 下不需要滚动，分组标签与折叠都是多余层级
    expect(LAYOUT).not.toContain("v2-stage");
    expect(LAYOUT).not.toContain("layout__menu-group--toggle");
    expect(LAYOUT).not.toMatch(/function toggleExtra/);
  });

  it("旧的折叠状态 key 已从代码里消失", () => {
    /* `scia_extra_menu_open:<role>` 那套按角色分键的复杂度是为「17 项溢出」付的。
       6 项之后问题消失，key 也该消失 —— 留着会让接手的人以为还有折叠。 */
    expect(LAYOUT).not.toContain("scia_extra_menu_open");
    expect(LAYOUT).not.toMatch(/const EXTRA_OPEN_KEY_PREFIX/);
  });
});

describe("文案覆盖", () => {
  it("每个导航项都有文案（含工作台与四个工作台地址）", () => {
    for (const item of NAV_ITEMS) {
      expect(MENU_LABELS[item.path], `${item.path} 缺文案`).toBeTruthy();
    }
  });

  it("每个被吸收的旧页面都有文案", () => {
    // 缺了会在「全部页面」弹层里显示成 /briefs 这种英文路径
    for (const { path } of absorbed) {
      expect(MENU_LABELS[path], `${path} 缺文案`).toBeTruthy();
    }
  });

  it("文案不是路径本身（防「忘了加所以回落」被当成正常）", () => {
    for (const [path, label] of Object.entries(MENU_LABELS)) {
      expect(label, `${path} 的文案就是路径`).not.toBe(path);
      expect(label.trim().length, `${path} 的文案为空`).toBeGreaterThan(0);
    }
  });

  it("三端各自的管理页与开发者工具仍在文案表里", () => {
    // 它们不在 NAV_ITEMS.absorbs 里（走「全部页面」的「其他」组），但名字必须有
    for (const path of ["/llm-compare", "/admin/users", "/admin/mentor", "/admin/audit-logs"]) {
      expect(MENU_LABELS[path], `${path} 缺文案`).toBeTruthy();
    }
  });
});

describe("四个工作台的完整性", () => {
  it("每个工作台至少吸收 1 页（除工作台与消息）", () => {
    for (const item of NAV_ITEMS) {
      if (item.key === "home" || item.key === "message") continue;
      expect(item.absorbs.length, `${item.key} 是空的`).toBeGreaterThan(0);
    }
  });

  it("写作工作台的第一个是综述（不是论文）", () => {
    /* 原断言「综述在成稿组第一个」的等价形式。
       依据：综述是成稿段的第一份产出 —— 先把别人的工作梳理成文，
       才谈得上写自己的。而且 /write 重定向到 /reviews，
       这条同时守着「进写作工作台先看到综述」。 */
    const write = NAV_ITEMS.find((item) => item.key === "write");
    expect(write?.absorbs[0]).toBe("/reviews");
  });

  it("材料工作台的第一个是文献库", () => {
    // /material 重定向到 /library：进材料先看"我有什么"，不是"去搜什么"
    const material = NAV_ITEMS.find((item) => item.key === "material");
    expect(material?.absorbs[0]).toBe("/library");
  });

  it("综述归写作、不像上一版那样挂在成果页", () => {
    // 历史上它挂在成果页（语义错位：综述是过程材料不是成果）
    expect(workbenchOf("/reviews")).toBe("write");
    expect(workbenchOf("/achievements")).toBe("write");
  });
});
