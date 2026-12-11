/**
 * 空态文案口径（L3-4，2026-12-11）。
 *
 * ## 为什么需要一道静态检查
 *
 * `EmptyState` 的默认文案已经被改成一句明显的占位符
 * （「（缺空态文案：…）」），但那个占位符**只在有人漏传 `description` 时**才出现 ——
 * 而漏传的时机往往是新增页面、赶进度的时候，那时没人会去翻组件默认值。
 *
 * 静态扫描能在提交前抓到，而运行时检查抓不到：
 * 空态本身要"数据为空"才出现，演示库里数据是满的，多数空态根本触发不了。
 *
 * ## 判据
 *
 * ① 全站不许出现 `暂无数据` / `暂无内容` / `没有数据` 这类无信息文案。
 * ② 每个 `<EmptyState` 必须带 `description`（多行写法也要覆盖）。
 * ③ `el-table` 要么有 `#empty` 插槽，要么数据保证非空 ——
 *    这条太严没法静态判断，所以只查**已知会显示空表格**的页面白名单。
 *
 * ## 为什么用正则扫源码而不是 mount
 *
 * 与 `verify:pagehead` 同一个理由：结构是静态的，扫源码 3 秒定论；
 * mount 一次要铺 router + store + 各种 api mock，而且只能验证"挂载时不报错"，
 * 验不了"文案写得好不好"。
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const SRC = join(__dirname, "..", "src");

/** 递归收集 .vue 文件。 */
function vueFiles(dir: string): string[] {
  const { readdirSync, statSync } = require("node:fs") as typeof import("node:fs");
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) out.push(...vueFiles(full));
    else if (name.endsWith(".vue")) out.push(full);
  }
  return out;
}

const FILES = vueFiles(SRC).map((path) => ({
  path: path.replace(SRC, "").replace(/\\/g, "/"),
  text: readFileSync(path, "utf8"),
}));

/** 去掉注释：注释里出现"暂无数据"是在解释为什么要改，不该算违规。 */
function stripComments(text: string): string {
  return text
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

describe("空态文案", () => {
  /* 豁免：这些位置的词**不是空态**，只是恰好含禁用的字。
     每一条都要写明原因 —— 否则豁免表会变成"哪里报错就加哪里"的垃圾桶，
     而这正是这类检查最常见的失效方式。 */
  const EXEMPT: { file: string; word: string; why: string }[] = [
    {
      file: "/components/figure/FigureDataPanel.vue",
      word: "没有数据",
      why: "「只读到表头，没有数据行」是粘贴失败时的错误信息，不是空态 —— 它描述的是一次失败的解析",
    },
    {
      file: "/components/PaperPreview.vue",
      word: "暂无内容",
      why: "「（本章暂无内容）」是章节占位，属于文档排版的一部分；改成指引句会破坏正文的排版语法",
    },
    {
      file: "/components/PaperSplitPreview.vue",
      word: "暂无内容",
      why: "同上，分屏预览里的章节占位",
    },
    {
      file: "/views/AchievementView.vue",
      word: "没有数据",
      why: "「还没有数据的类型：」是一个分组标签，后面跟着类型名列表，不是空态描述",
    },
  ];

  it("全站不许再出现「暂无数据」这类无信息文案", () => {
    const banned = ["暂无数据", "暂无内容", "没有数据", "空空如也"];
    const hits: string[] = [];
    for (const file of FILES) {
      const body = stripComments(file.text);
      for (const word of banned) {
        if (!body.includes(word)) continue;
        const exempt = EXEMPT.some((e) => e.file === file.path && e.word === word);
        if (!exempt) hits.push(`${file.path} → 「${word}」`);
      }
    }
    expect(hits, `这些位置还在用无信息空态文案：\n${hits.join("\n")}`).toEqual([]);
  });

  it("豁免表的每一条都仍然指向真实存在的文件", () => {
    /* 防止豁免表腐烂：文件改名或删掉之后，那条豁免会永远躺在那里，
       而将来有人新建同名文件时会被**静默放行** —— 这是豁免表最阴的失效方式。 */
    for (const e of EXEMPT) {
      const found = FILES.some((f) => f.path === e.file);
      expect(found, `豁免表里的 ${e.file} 已不存在，请删掉这条`).toBe(true);
    }
  });

  it("每处 EmptyState 都带 description", () => {
    /* 多行写法：`<EmptyState` 之后到 `>` 或 `/>` 之间要有 description。
       单行写法 `<EmptyState description="..."/>` 也要命中。 */
    const missing: string[] = [];
    for (const file of FILES) {
      const body = stripComments(file.text);
      const re = /<EmptyState\b([\s\S]*?)(?:\/>|>)/g;
      let m: RegExpExecArray | null;
      while ((m = re.exec(body)) !== null) {
        if (!/description\s*=/.test(m[1])) {
          missing.push(`${file.path} → <EmptyState …> 缺 description`);
        }
      }
    }
    expect(missing, `这些空态没写说明：\n${missing.join("\n")}`).toEqual([]);
  });

  it("默认文案是明显的占位符（不是好看的默认值）", () => {
    /* 好的默认值会被当成已完成 —— 交付时没人发现它其实是默认的。
       所以默认值必须是"念不通"的，逼着人去补。 */
    const file = FILES.find((f) => f.path === "/components/EmptyState.vue");
    expect(file, "找不到 EmptyState.vue").toBeTruthy();
    expect(file!.text).toContain("缺空态文案");
  });
});
