/**
 * 页头文案口径（2026-12-12）。
 *
 * ## 为什么要这条
 *
 * 2026-12-12 清理了一批「一眼就是 AI 写的」小字，共 62 处。其中 26 处是
 * `PageShell` 的 `hint`（h1 旁边那句话）、18 处是 `eyebrow`（眉标）、
 * 13 处是工作台页签下的视图说明。
 *
 * 它们的共同问题不是长短，而是**自我描述**：
 *
 * | 原文 | 问题 |
 * |---|---|
 * | 从「有个方向」到「知道下一步做什么」 | 比喻对仗，不含可执行信息 |
 * | 把做过的事变成能交出去的东西 | 同上 |
 * | 手里有什么、缺什么、读完记下了什么 | 三段排比，像宣传语 |
 * | 管『这一篇』：导入、整理、补原文、看引用关系。要找某段话讲了什么，去知识库 | 分号双句 + 顺带解释另一页 |
 *
 * 用户看完 h1 就知道这页干什么 —— 那句副标题是**给自己看的说明**，
 * 不是给人用的信息。而且句式高度统一，本身就成了"AI 生成"的痕迹。
 *
 * ## 判据
 *
 * ① `PageShell` 不许再传 `eyebrow`（眉标全是装饰：研究×9/文献×2/工具×2…）
 * ② `hint` 里出现「从…到…」「把…变成…」「…、…、…」这类句式即失败
 * ③ 工作台不许再引入视图说明（`wb__view-hint` 节点不许回来）
 *
 * ## 例外
 *
 * `hint` 仍然允许承载**操作约束**，例如：
 * 「只读，不提供修改与删除入口」「支持 PDF / DOI / BibTeX 导入」
 * 「token 与耗时来自真实用量，不是估算」。
 * 这类句子告诉用户**能做什么、不能做什么**，删了有实际损失 ——
 * 所以判据是"句式"而不是"长度"。
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const SRC = join(__dirname, "..", "src");

function vueFiles(): { path: string; text: string }[] {
  const { readdirSync, statSync } = require("node:fs") as typeof import("node:fs");
  const out: { path: string; text: string }[] = [];
  const walk = (dir: string): void => {
    for (const name of readdirSync(dir)) {
      const full = join(dir, name);
      if (statSync(full).isDirectory()) walk(full);
      else if (name.endsWith(".vue")) {
        out.push({
          path: full.replace(SRC, "").replace(/\\/g, "/"),
          text: readFileSync(full, "utf8"),
        });
      }
    }
  };
  walk(SRC);
  return out;
}

const FILES = vueFiles();

/** 去掉注释：注释里出现这些句式是在解释"为什么删掉"，不该算违规。 */
function stripComments(text: string): string {
  return text
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "");
}

/**
 * 「自我描述」的典型句式。
 *
 * 这些都不是"写得好不好"，而是**在描述这一页是什么**，
 * 而不是告诉用户下一步怎么做。
 */
const SELF_DESCRIBING = [
  { name: "从…到…", re: /从[「"'`][^」"'`]{1,20}[」"'`]\s*到\s*[「"'`]/ },
  { name: "把…变成…", re: /把[^，。]{2,20}变[成为][^，。]{2,20}/ },
  { name: "三段排比（…、…、…）", re: /^[^，。]{1,10}、[^，。]{1,10}、[^，。]{1,10}$/ },
];

describe("页头文案", () => {
  /* 豁免：这个 eyebrow 是 GuideCard 组件的属性（弹层卡片里的分组标题），
     不是页头的眉标 —— 它在浮层内部，与 h1 无关，也不常驻首屏。
     豁免只针对**文件**，不针对规则：`PageShell` 的 eyebrow 一个都不许有。 */
  const EYEBROW_EXEMPT = new Set(["/components/FirstRunHint.vue"]);

  it("不许再传 eyebrow 眉标", () => {
    const hits: string[] = [];
    for (const f of FILES) {
      if (EYEBROW_EXEMPT.has(f.path)) continue;
      const body = stripComments(f.text);
      if (/^\s+eyebrow="/m.test(body)) hits.push(f.path);
    }
    expect(
      hits,
      `这些文件又用上了 eyebrow（眉标是纯装饰，2026-12-12 已全站删除）：\n${hits.join("\n")}`,
    ).toEqual([]);
  });

  it("PageShell 的 hint 不许写自我描述的句子", () => {
    const hits: string[] = [];
    for (const f of FILES) {
      const body = stripComments(f.text);
      /* 只扫 hint="..." 里的字面值；动态绑定的 :hint 交给下一条 */
      for (const m of body.matchAll(/^\s+:?hint="([^"]*)"/gm)) {
        const value = m[1].trim();
        for (const rule of SELF_DESCRIBING) {
          if (rule.re.test(value)) {
            hits.push(`${f.path} → 「${value.slice(0, 44)}」 命中句式：${rule.name}`);
          }
        }
      }
    }
    expect(
      hits,
      `这些 hint 在自我描述而不是给用户信息：\n${hits.join("\n")}`,
    ).toEqual([]);
  });

  it("工作台的视图说明节点不许回来", () => {
    const shell = FILES.find((f) => f.path === "/components/WorkbenchShell.vue");
    expect(shell, "找不到 WorkbenchShell.vue").toBeTruthy();
    const body = stripComments(shell!.text);
    expect(
      body.includes("wb__view-hint"),
      "WorkbenchShell 又出现了视图说明节点（13 个视图各占一行，合计 24px 首屏）",
    ).toBe(false);
  });
});
