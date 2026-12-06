/**
 * 侧栏菜单结构（B4-6a）。
 *
 * ## 为什么用静态扫描而不是 mount 组件
 *
 * 历史上出过两次**验收抓不到**的菜单问题：
 *
 * 1. `/figures` 同时写在「验证」组和扩展组，渲染不去重 → 侧栏出现两个「科研绘图」。
 *    26 页验收只测主区域、不测侧栏，所以两边都没报错。
 * 2. 某个 path 只加了 `MENU_STAGES`、忘了 `MENU_LABELS` → 侧栏出现一行空白
 *    （模板回落到 `MENU_LABELS[path] ?? path`，那时显示的是 `/figures` 这种英文路径）。
 *
 * 这两类都是「页面上看得出来、测试全绿」。`DefaultLayout` 依赖 router + store，
 * mount 一次要铺一堆桩；而菜单结构本身是**静态常量**，扫源码更直接、也更难绕过。
 *
 * 这就是 AGENTS 里「结构校验用静态脚本」的口径（同 `verify:pagehead`）。
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const SOURCE = readFileSync(resolve(__dirname, "../src/layouts/DefaultLayout.vue"), "utf8");

/** 截一个 `const NAME = ...;` 常量块的源码。 */
function constBlock(name: string): string {
  const start = SOURCE.indexOf(`const ${name}`);
  if (start < 0) throw new Error(`DefaultLayout.vue 里找不到 ${name}`);
  const end = SOURCE.indexOf("];", start);
  return SOURCE.slice(start, end < 0 ? undefined : end);
}

/** 从一段源码里抠出所有 `"/xxx"` 形式的路径（去重前）。 */
function pathsIn(block: string): string[] {
  return [...block.matchAll(/"(\/[^"]*)"/g)].map((match) => match[1]);
}

/** `MENU_STAGES`：返回 `{ 阶段名: [路径] }`，顺序即渲染顺序。 */
function stages(): Record<string, string[]> {
  const block = constBlock("MENU_STAGES");
  const result: Record<string, string[]> = {};
  for (const match of block.matchAll(/label:\s*"([^"]+)",\s*paths:\s*\[([^\]]*)\]/g)) {
    result[match[1]] = pathsIn(match[2]);
  }
  return result;
}

const stagePaths = Object.values(stages()).flat();
const extraPaths = pathsIn(constBlock("EXTRA_MENU_ORDER"));
const adminPaths = pathsIn(constBlock("ADMIN_MENU_ORDER"));
const labelPaths = Object.keys(
  Object.fromEntries(pathsIn(constBlock("MENU_LABELS")).map((path) => [path, true])),
);
const iconPaths = Object.keys(
  Object.fromEntries(pathsIn(constBlock("MENU_ICONS")).map((path) => [path, true])),
);

describe("侧栏菜单结构", () => {
  it("同一路径不许出现在两处", () => {
    // `EXTRA_MENU_ORDER` 里有注释掉的旧路径，注释里的字符串也会被扫到 ——
    // 这里只比较「真实渲染序列」三组之间，注释文本不参与。
    const all = [...stagePaths, ...extraPaths, ...adminPaths];
    const duplicated = all.filter((path, index) => all.indexOf(path) !== index);
    expect(duplicated, `这些路径重复出现，侧栏会渲染两项：${duplicated.join("、")}`).toEqual([]);
  });

  it("每个路径都有文案与图标", () => {
    const rendered = [...stagePaths, ...extraPaths, ...adminPaths];
    const missingLabel = rendered.filter((path) => !labelPaths.includes(path));
    const missingIcon = rendered.filter((path) => !iconPaths.includes(path));
    expect(missingLabel, `缺 MENU_LABELS：${missingLabel.join("、")}`).toEqual([]);
    expect(missingIcon, `缺 MENU_ICONS：${missingIcon.join("、")}`).toEqual([]);
  });

  it("综述在「成稿」组的第一个（B4-6a）", () => {
    // 位置不是随手放的：综述是成稿段的第一份产出，先梳理别人的工作才谈得上写论文。
    // 它原先挂在成果页上（语义错位），后来从菜单摘掉只留路由 → 「功能齐全但找不到」。
    expect(stages()["成稿"]?.[0]).toBe("/reviews");
  });

  it("四个阶段各自非空且不重叠", () => {
    const groups = stages();
    expect(Object.keys(groups)).toEqual(["收集", "构思", "验证", "成稿"]);
    for (const [label, paths] of Object.entries(groups)) {
      expect(paths.length, `「${label}」组是空的`).toBeGreaterThan(0);
    }
  });
});
