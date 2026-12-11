/**
 * 工作台外壳的唯一性（L2 收尾，2026-12-11）。
 *
 * ## 为什么要一条测试守住
 *
 * 四个工作台最初是**刻意复制**的（那时不知道共同部分是什么）。
 * 抽成 `WorkbenchShell` 之后，最容易发生的退化是：
 * 有人为了给某个工作台改点样式，直接把 CSS 复制回那个文件里改 ——
 * 于是又回到四份发散的状态，而且**没有任何检查会发现**。
 *
 * 四条判据：
 * ① 四个工作台都必须用 `WorkbenchShell`（不许自己写页头）
 * ② 四个工作台都不许自带 `<style>`（样式归外壳）
 * ③ 外壳必须是全站唯一提供 `workbenchEmbedded` 的地方
 * ④ `PageShell` 必须能 inject 到这个标记（否则双层页头会回来）
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const SRC = join(__dirname, "..", "src");

const WORKBENCHES = [
  "views/MaterialWorkbench.vue",
  "views/IdeateWorkbench.vue",
  "views/VerifyWorkbench.vue",
  "views/WriteWorkbench.vue",
];

function read(rel: string): string {
  return readFileSync(join(SRC, rel), "utf8");
}

describe("工作台外壳", () => {
  it("四个工作台都挂 WorkbenchShell", () => {
    const missing = WORKBENCHES.filter((f) => !read(f).includes("<WorkbenchShell"));
    expect(missing, `这些工作台没挂外壳：\n${missing.join("\n")}`).toEqual([]);
  });

  it("四个工作台都不许自带 style 块", () => {
    /* 样式归外壳。某个工作台要特殊样式时，正确做法是给外壳加 prop 或插槽，
       而不是在自己的文件里再写一份 —— 那正是发散的开始。 */
    const withStyle = WORKBENCHES.filter((f) => /<style/.test(read(f)));
    expect(
      withStyle,
      `这些工作台自带样式（应交给外壳）：\n${withStyle.join("\n")}`,
    ).toEqual([]);
  });

  it("workbenchEmbedded 只由外壳提供", () => {
    /* 多个地方 provide 会让"谁说了算"变得不确定 ——
       而这件事的表现是"某个页面突然又长出页头"，很难查。 */
    const providers: string[] = [];
    const { readdirSync, statSync } = require("node:fs") as typeof import("node:fs");
    const walk = (dir: string): void => {
      for (const name of readdirSync(dir)) {
        const full = join(dir, name);
        if (statSync(full).isDirectory()) walk(full);
        else if (name.endsWith(".vue") || name.endsWith(".ts")) {
          const text = readFileSync(full, "utf8");
          if (/provide\(\s*["']workbenchEmbedded["']/.test(text)) {
            providers.push(full.replace(SRC, "").replace(/\\/g, "/"));
          }
        }
      }
    };
    walk(SRC);
    expect(providers).toEqual(["/components/WorkbenchShell.vue"]);
  });

  it("PageShell 会 inject 这个标记", () => {
    const shell = read("components/PageShell.vue");
    expect(shell).toContain('inject<boolean>("workbenchEmbedded"');
    /* 三个骨架档都要受它控制，否则某种骨架在工作台里会露出页头 */
    expect(shell).toContain("isEmbedded");
    const guards = (shell.match(/!isEmbedded/g) ?? []).length;
    expect(guards, "三个骨架档都要用 !isEmbedded 守卫页头").toBeGreaterThanOrEqual(3);
  });
});
