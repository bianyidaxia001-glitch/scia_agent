/**
 * 导航结构（L1-1 重写 2026-12-11；2026-12-14 侧栏改为可展开后又改了一轮）。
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
 *
 * ## 2026-12-14 加了什么
 *
 * 侧栏从「6 项 + 头像菜单里的『全部页面』弹层」改成「6 项可展开 + 底部两项」，
 * 弹层组件删除。所以这一轮：
 *   · 加断言：模板必须用 `el-sub-menu` + `unique-opened` + `default-openeds`；
 *   · 加断言：「全部页面」的痕迹必须消失（组件文件不存在、模板里没有入口）；
 *   · 保留：文案覆盖、唯一数据源、同路径不重复。
 *
 * ## 2026-12-16 又改了一轮：四组平铺，只有「工具」仍折叠
 *
 * 用户看后要求「不要点开的」：材料 / 构思 / 验证 / 写作 的子项改为直接列出
 * （组标题只是一个不可点的 li），只有材料组的「工具」还是 el-sub-menu。
 * 所以「可展开子菜单（2026-12-14）」那组断言改成了「侧栏平铺」那一组：
 * <el-sub-menu 只能出现 2 次（工具 + 系统管理），组标题走 layout__menu-heading。
 */

import { existsSync, readFileSync } from "node:fs";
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
    expect(LAYOUT).not.toContain('v-for="stage in MENU_STAGES"');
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

describe("侧栏平铺：四组的子项直接列出，只有「工具」还折叠（2026-12-16）", () => {
  /* 2026-12-14 的版本四个工作台各是一个 el-sub-menu；用户看后要求「不要点开的」。
     平铺 = 组标题只是一个 li（不可点），子项直接跟在下面 —— 一次看全 16 个子项。
     唯一保留折叠的是材料组的「工具」（7 个低频工具页，摊开会把侧栏拉高 270px）。 */

  it("四组用「组标题 li + 平铺子项」，不是 el-sub-menu", () => {
    expect(LAYOUT).toContain('class="layout__menu-heading"');
    expect(LAYOUT).toContain('class="layout__menu-leaf"');
    // 组标题不再是可点的折叠头：它不该带 el-sub-menu 的标题槽
    expect(LAYOUT).not.toContain("<el-menu-item-group");
    /* 全模板只剩两处 <el-sub-menu：材料组的「工具」+ 底部「系统管理」。
       多一处就说明有人又把某个工作台做回了折叠树。 */
    expect(LAYOUT.split("<el-sub-menu").length - 1).toBe(2);
  });

  it("「工具」一行仍是可展开的一行（el-sub-menu + 自己的 index）", () => {
    expect(LAYOUT).toContain('class="layout__menu-tools"');
    expect(LAYOUT).toContain("toolsMenuIndex(item.key)");
    expect(LAYOUT).toContain("item.tools");
    expect(LAYOUT).toContain("<template #title>工具</template>");
  });

  it("el-menu 仍带 unique-opened + default-openeds + menuRef（工具 / 系统管理不会同时开）", () => {
    expect(LAYOUT).toContain("unique-opened");
    expect(LAYOUT).toContain(":default-openeds");
    expect(LAYOUT).toContain("ref=\"menuRef\"");
    expect(LAYOUT).toContain(".open(group)");
    // 展开哪一组的判断走 subMenuOf —— 写死组名就又会把四组当折叠组
    expect(LAYOUT).toContain("subMenuOf(activeMenu.value)");
  });

  it("底部项来自 visibleFooter（按角色过滤），不是硬编码在模板里", () => {
    expect(LAYOUT).toContain("visibleFooter");
    expect(LAYOUT).toContain("footerNav");
    expect(LAYOUT).toContain("layout__menu-sep");
  });
});

describe("「全部页面」弹层已删除（2026-12-14）", () => {
  /* 侧栏能展开之后，10 个藏在弹层里的页面全在左侧，
     弹层就成了重复入口；同时删掉头像下拉里那四项
     （同一个页面只留一个入口，免得让人怀疑「两处是不是不一样」）。 */
  it("AllPagesDialog.vue 文件已不存在", () => {
    expect(existsSync(resolve(__dirname, "../src/components/AllPagesDialog.vue"))).toBe(false);
  });

  it("模板里没有它的引用与入口", () => {
    expect(LAYOUT).not.toContain("AllPagesDialog");
    expect(LAYOUT).not.toContain('command="pages"');
    expect(LAYOUT).not.toContain("allPagesOpen");
  });

  it("头像下拉不再重复列那四个入口（管理页 / 大模型对比）", () => {
    expect(LAYOUT).not.toContain('command="go:/admin/users"');
    expect(LAYOUT).not.toContain('command="go:/llm-compare"');
  });
});

describe("文案覆盖", () => {
  it("每个导航项都有文案（含工作台与四个工作台地址）", () => {
    for (const item of NAV_ITEMS) {
      expect(MENU_LABELS[item.path], `${item.path} 缺文案`).toBeTruthy();
    }
  });

  it("每个被吸收的旧页面都有文案", () => {
    // 缺了会在面包屑 / 搜索里显示成 /briefs 这种英文路径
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
    // 它们不在 NAV_ITEMS.absorbs 里（是底部项 / 工具项），但名字必须有
    for (const path of ["/llm-compare", "/admin/users", "/admin/mentor", "/admin/audit-logs"]) {
      expect(MENU_LABELS[path], `${path} 缺文案`).toBeTruthy();
    }
  });

  it("材料那 6 个工具的子项文案与 MENU_LABELS 一致（两处同名才不会让人以为两个页面）", () => {
    const material = NAV_ITEMS.find((item) => item.key === "material");
    for (const leaf of material?.tools ?? []) {
      expect(leaf.label, `${leaf.to} 的侧栏名与 MENU_LABELS 不一致`).toBe(
        MENU_LABELS[leaf.to],
      );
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
       才谈得上写自己的。 */
    const write = NAV_ITEMS.find((item) => item.key === "write");
    expect(write?.absorbs[0]).toBe("/reviews");
    // 页签的第一个也必须是综述（默认视角）
    expect(write?.views?.[0]?.to).toBe("/write?view=review");
  });

  it("材料工作台的第一个是文献库", () => {
    // 进材料先看"我有什么"，不是"去搜什么"
    const material = NAV_ITEMS.find((item) => item.key === "material");
    expect(material?.absorbs[0]).toBe("/library");
    expect(material?.views?.[0]?.to).toBe("/material?view=list");
  });

  it("综述归写作、不像上一版那样挂在成果页", () => {
    // 历史上它挂在成果页（语义错位：综述是过程材料不是成果）
    expect(workbenchOf("/reviews")).toBe("write");
    expect(workbenchOf("/achievements")).toBe("write");
  });
});
