#!/usr/bin/env node
/**
 * 浮层层级口径校验（G3，2026-12-10 立）。
 *
 * ## 为什么需要一条机械防线
 *
 * 全站此前有 11 个不同的 z-index 值（0/1/2/3/6/10/20/2000/2001/2100/2200/
 * 2599/2600/3000）。数字本身不携带语义，新写浮层只能「猜一个更大的数」——
 * 于是每加一层往上飘 100，最后没人知道谁该盖住谁。
 *
 * 光把现有值改成变量不够：**下一个人照样可以写 `z-index: 3500`**，
 * 而且写完之后一切正常，没有任何测试会红。所以需要这条静态校验。
 *
 * ## 口径
 *
 * | 写法 | 允许？ | 理由 |
 * |---|---|---|
 * | `z-index: var(--z-*)` | ✅ | 唯一正解 |
 * | `z-index: 0` ~ `20` | ✅ | 页内叠放（批注层、图片遮罩、抽屉内），不脱离容器 |
 * | `z-index: 100` 以上裸数字 | ❌ | 浮层必须走变量 |
 * | `z-index: auto / inherit / unset` | ✅ | 等价于不设 |
 * | `calc(var(--z-*) ± n)` | ✅ | 卡片遮罩那种「比卡片低 1」的写法 |
 * | `z-index: -1` | ✅ | 放到父元素背后（伪元素的常规用法） |
 *
 * ## 为什么用 postcss 而不是 grep
 *
 * 与 `verify-radius.mjs` 同一个理由：注释里的 `z-index: 3000` 会被 grep 抓到，
 * 而那行注释恰恰是**说明为什么不用硬编码**的。用解析器只拿真声明。
 *
 * ## 用法
 *
 * ```bash
 * cd frontend && npm run verify:zindex
 * cd frontend && node scripts/verify-zindex.mjs --list
 * ```
 */

import { readFileSync, readdirSync, statSync } from "node:fs";
import { extname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

let postcss;
try {
  postcss = (await import("postcss")).default;
} catch {
  console.error(
    "✗ 找不到 postcss 解析器。\n" +
      "  它本应随 vue 一起装上（vue → @vue/compiler-sfc → postcss）。\n" +
      "  若确实缺失，在 frontend/ 下执行：npm install --no-save postcss",
  );
  process.exit(2);
}

const ROOT = join(fileURLToPath(new URL(".", import.meta.url)), "..", "src");
const LIST = process.argv.includes("--list");

/**
 * 页内叠放的上限。
 *
 * 20 是实测的最大值（`PdfViewer.vue` 里浮在批注层上的原文层）。
 * 允许一整段 0–20 而不是逐个枚举：页内层级是**相对**的，
 * 只要不脱离容器，具体数字不影响任何人 —— 限定枚举只会制造无意义的改动。
 */
const INLINE_MAX = 20;

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === "dist") continue;
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, out);
    else if ([".vue", ".css"].includes(extname(name))) out.push(full);
  }
  return out;
}

/** 从 .vue 抠出 <style> 块。锚行首，理由见 verify-radius.mjs 同名函数。 */
function extractStyles(file) {
  const src = readFileSync(file, "utf8");
  if (extname(file) === ".css") return [{ code: src, offsetLine: 0 }];
  const blocks = [];
  const re = /^[ \t]*<style[^>]*>([\s\S]*?)^[ \t]*<\/style>/gm;
  let m;
  while ((m = re.exec(src))) {
    blocks.push({ code: m[1], offsetLine: src.slice(0, m.index).split("\n").length });
  }
  return blocks;
}

const found = []; // 所有 z-index 声明
const parsedFiles = [];

for (const file of walk(ROOT)) {
  const rel = relative(ROOT, file).replace(/\\/g, "/");
  for (const { code, offsetLine } of extractStyles(file)) {
    let root;
    try {
      root = postcss.parse(code, { from: file });
    } catch (e) {
      console.error(`[解析失败] ${rel}: ${e.message}`);
      process.exitCode = 1;
      continue;
    }
    parsedFiles.push(rel);
    root.walkDecls((decl) => {
      if (decl.prop.toLowerCase() !== "z-index") return;
      found.push({
        value: decl.value.trim(),
        file: rel,
        line: (decl.source?.start?.line ?? 0) + offsetLine,
        selector: decl.parent?.selector ?? "",
      });
    });
  }
}

// ---- 入口健全性：扫 0 个文件时「通过」没有意义 ----
if (parsedFiles.length < 20) {
  console.error(
    `\n✗ 只解析到 ${parsedFiles.length} 个样式块，低于下限 20。\n` +
      `  扫描根: ${ROOT}\n  说明扫描范围不对 —— 这种状态下"通过"毫无意义。`,
  );
  process.exit(1);
}
if (found.length < 15) {
  console.error(
    `\n✗ 只找到 ${found.length} 条 z-index 声明，低于下限 15。\n` +
      "  真实仓库里有二十多处。找不到说明解析规则写错了。",
  );
  process.exit(1);
}

const errors = [];
const OK_KEYWORDS = new Set(["auto", "inherit", "unset", "initial", "revert"]);

for (const item of found) {
  const v = item.value;
  if (OK_KEYWORDS.has(v)) continue;
  if (v.includes("var(--z-")) continue;

  const numeric = /^-?\d+$/.test(v) ? Number(v) : null;
  if (numeric === null) {
    errors.push(`${item.file}:${item.line}  z-index: ${v}  —— 不是变量、不是整数`);
    continue;
  }
  if (numeric < 0) continue; // 负值放在父元素背后，合法
  if (numeric <= INLINE_MAX) continue; // 页内叠放

  errors.push(
    `${item.file}:${item.line}  z-index: ${v}（${item.selector}）` +
      `  —— 超过 ${INLINE_MAX} 的浮层必须用 var(--z-*)`,
  );
}

if (LIST) {
  console.log("\n逐条明细：");
  for (const f of [...found].sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line)) {
    console.log(`  ${f.file}:${f.line}  ${f.value}`);
  }
}

if (errors.length) {
  console.error(`\n✗ 层级口径校验失败（${errors.length} 项）：`);
  for (const e of errors) console.error(`  - ${e}`);
  console.error(
    "\n可用变量（styles/v2/tokens.css §九·五）：" +
      "\n  --z-base / --z-raised / --z-sticky          页内叠放" +
      "\n  --z-widget / --z-widget-hint                页内挂件" +
      "\n  --z-popover / --z-popover-mask              跟随锚点的浮层" +
      "\n  --z-command                                 命令面板" +
      "\n  --z-menu                                    右键菜单（最高）",
  );
  process.exit(1);
}

const used = new Set(found.filter((f) => f.value.includes("var(--z-")).map((f) => f.value));
console.log(
  `\n✓ 层级口径通过：${found.length} 条声明，${used.size} 种变量写法，` +
    `页内档（≤${INLINE_MAX}）与变量之外无硬编码`,
);
