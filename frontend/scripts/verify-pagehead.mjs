/**
 * 页头结构校验（B2-4，2026-12-04）。
 *
 * ## 为什么单独立一个脚本，而不是塞进 `verify:style-dom`
 *
 * 计划表原文是「`verify:style-dom` 新增『不允许手写 page-head』」。实际做的时候
 * 改成了独立脚本，理由：
 *
 * - `verify-style-dom` 是**运行时**校验（起 Edge、登录取 token、读 computedStyle），
 *   它回答的是「渲染出来的字号/色值对不对」。
 * - 「有没有手写页头」是**源码结构**问题，静态扫描就能定论，不需要浏览器。
 *
 * 混在一起的代价是：一个 3 秒能跑完的结构检查，被迫依赖后端在跑 + Edge 可用。
 * 结构类规则一律静态，别塞进运行时脚本 —— 这条已记进 AGENTS。
 *
 * ## 规则
 *
 * 全站 26 页的页头只能由 `PageShell` 渲染。手写下列结构即为违规：
 *
 * | 违规写法 | 为什么不行 |
 * |---|---|
 * | `<header class="page-head">` | 绕过 PageShell，padding/margin/h1 字号全靠手写 |
 * | `<div class="page-head">` | 同上，且语义更差 |
 * | `<h1 class="page-title">` | 管理页旧写法，20px 灰标题，与全站 30px 衬线不一致 |
 * | `<header class="axis-head">` | 轴页旧写法 |
 *
 * **允许**：`page-head__text` / `page-head__actions` 这类**子元素类名**
 * （它们是 PageShell 内部结构，页面里出现 `page-head__trace` 是正常的）。
 *
 * ## 为什么会「绿得不对」
 *
 * 正则是「找违规字符串」。如果路径写错、扩展名写错、目录改名，
 * 扫描结果会是 0 个文件 → 0 个违规 → **打印通过**。
 * 这就是本仓库反复踩的假绿第 4 类。
 *
 * 所以脚本有三道自证：
 * 1. 扫到 0 个文件 → **判失败**
 * 2. 扫到的文件数少于下限（`MIN_FILES`）→ 判失败（防目录只扫到一部分）
 * 3. `--self-test` 模式：往临时文件里写一个违规样例，断言脚本能抓到
 *
 * 用法：
 *   node scripts/verify-pagehead.mjs            # 全量
 *   node scripts/verify-pagehead.mjs --list     # 连同合规文件一起列
 *   node scripts/verify-pagehead.mjs --self-test # 自测（CI 用）
 */

import { readFileSync, readdirSync, statSync, writeFileSync, unlinkSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

// 必须用 fileURLToPath：`.pathname` 返回的是 percent-encoded 的，
// 中文目录（科研辅助agent）会变成 %E7%A7%91... ，写文件时 ENOENT。
const ROOT = fileURLToPath(new URL("../src", import.meta.url));

/** 至少这么多 .vue 文件才算扫描成功。当前 26 页 + ~32 组件，给个保守下限。 */
const MIN_FILES = 40;

/**
 * 豁免清单：唯一合法「手写页头」的地方就是 PageShell 自己。
 *
 * **必须精确到文件路径，不能用目录通配**（如 `components/*`）：
 * 通配会让任何放进 components/ 的新组件都能手写页头，规则等于失效。
 * 加新豁免要在这里写一行并说明理由 —— 让「绕过校验」这个动作留下痕迹。
 */
const EXEMPT_FILES = new Set([
  "components/PageShell.vue", // 它就是页头的唯一实现
]);

/**
 * 违规模式。每条都带「为什么」—— 报错时直接打出来，不用去翻文档。
 *
 * 注意正则只匹配**开标签上的 class 属性**，不匹配子元素类名：
 * `class="page-head__trace"` 里 `page-head` 后面紧跟 `__`，用 `\b` 边界排除。
 */
const RULES = [
  {
    name: "手写 page-head",
    // class="page-head" 或 class="... page-head ..."，但排除 page-head__
    pattern: /class="[^"]*(?<![_-])\bpage-head\b(?![_-])[^"]*"/,
    why: "页头必须由 PageShell 渲染（B2-3，26 页已全部迁移）。手写会让 h1 字号、padding、墨线各页不一。",
  },
  {
    name: "手写 axis-head",
    pattern: /class="[^"]*(?<![_-])\baxis-head\b(?![_-])[^"]*"/,
    why: "轴页页头用 `<PageShell skeleton=\"axis\">`，不要手写。",
  },
  {
    name: "手写 page-title（管理页旧写法）",
    pattern: /class="[^"]*(?<![_-])\bpage-title\b(?![_-])[^"]*"/,
    why: "20px 灰标题是旧管理页写法，与全站 30px 衬线不一致。改用 PageShell。",
  },
];

/** 递归收集 .vue / .ts 文件。 */
function collect(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) {
      collect(full, out);
    } else if (/\.(vue|ts)$/.test(name)) {
      out.push(full);
    }
  }
  return out;
}

/** 扫描一批文件，返回 [{file, line, name, why, text}]。 */
function scan(files) {
  const hits = [];
  for (const file of files) {
    const rel = relative(ROOT, file).replace(/\\/g, "/");
    if (EXEMPT_FILES.has(rel)) {
      continue;
    }
    const lines = readFileSync(file, "utf8").split("\n");
    lines.forEach((line, i) => {
      // 跳过注释行：说明文字里提到 page-head 是正常的（本仓库注释很密）
      const trimmed = line.trim();
      if (
        trimmed.startsWith("//") ||
        trimmed.startsWith("*") ||
        trimmed.startsWith("/*") ||
        trimmed.startsWith("<!--")
      ) {
        return;
      }
      // 模板注释块里的内容也可能出现类名，简单判据：整行是注释
      for (const rule of RULES) {
        if (rule.pattern.test(line)) {
          hits.push({
            file: relative(ROOT, file).replace(/\\/g, "/"),
            line: i + 1,
            name: rule.name,
            why: rule.why,
            text: trimmed.slice(0, 100),
          });
        }
      }
    });
  }
  return hits;
}

// ---------------- 自测 ----------------

function selfTest() {
  // 写一个必然违规的临时文件，断言能抓到
  const tmp = join(ROOT, "__selftest_pagehead__.vue");
  const samples = [
    '<template><header class="page-head"><h1>x</h1></header></template>',
    '<template><div class="page-head"><h1>x</h1></div></template>',
    '<template><h1 class="page-title">x</h1></template>',
    '<template><header class="axis-head"><h1>x</h1></header></template>',
  ];
  writeFileSync(tmp, samples.join("\n"), "utf8");
  try {
    const hits = scan([tmp]);
    if (hits.length !== samples.length) {
      console.error(
        `✗ 自测失败：写了 ${samples.length} 条违规，只抓到 ${hits.length} 条。` +
          `规则写错了 —— 这种情况在真实扫描里会表现为「0 违规 = 通过」。`
      );
      process.exit(1);
    }
    // 反向自测：合规写法不能被误报
    const okTmp = join(ROOT, "__selftest_ok__.vue");
    writeFileSync(
      okTmp,
      [
        '<template><PageShell title="x" /></template>',
        '<template><div class="page-head__trace"><WorkTrace /></div></template>',
        '<template><PageShell skeleton="axis" title="x" /></template>',
      ].join("\n"),
      "utf8"
    );
    try {
      const falseHits = scan([okTmp]);
      if (falseHits.length > 0) {
        console.error(
          `✗ 自测失败：合规写法被误报 ${falseHits.length} 条：`,
          falseHits.map((h) => h.text)
        );
        process.exit(1);
      }
    } finally {
      unlinkSync(okTmp);
    }
    console.log(`✓ 自测通过：${samples.length} 条违规全抓到，3 条合规写法无误报`);
  } finally {
    unlinkSync(tmp);
  }
}

// ---------------- 主流程 ----------------

const args = process.argv.slice(2);
if (args.includes("--self-test")) {
  selfTest();
  process.exit(0);
}

const files = collect(ROOT);
if (args.includes("--list")) {
  console.log(`扫描 ${files.length} 个文件（${ROOT}）`);
}

// 自证 1：一个文件都没扫到说明路径错
if (files.length === 0) {
  console.error(`✗ 扫描到 0 个文件 —— 路径写错了：${ROOT}`);
  process.exit(1);
}
// 自证 2：文件数少于下限说明只扫到一部分（目录改名 / 过滤规则错）
if (files.length < MIN_FILES) {
  console.error(
    `✗ 只扫到 ${files.length} 个文件，低于下限 ${MIN_FILES}。` +
      `可能目录改名或过滤规则写错 —— 这种情况会「绿得不对」。`
  );
  process.exit(1);
}

const hits = scan(files);

if (hits.length === 0) {
  console.log(`✓ 页头结构校验通过：${files.length} 个文件，0 处手写页头`);
  process.exit(0);
}

console.error(`✗ 发现 ${hits.length} 处手写页头：\n`);
const byRule = new Map();
for (const hit of hits) {
  if (!byRule.has(hit.name)) byRule.set(hit.name, []);
  byRule.get(hit.name).push(hit);
}
for (const [name, list] of byRule) {
  console.error(`【${name}】${list[0].why}`);
  for (const hit of list) {
    console.error(`  ${hit.file}:${hit.line}  ${hit.text}`);
  }
  console.error("");
}
console.error(
  "正解：用 <PageShell>（plain / axis / canvas 三档）。见 frontend/src/components/PageShell.vue。"
);
process.exit(1);
