#!/usr/bin/env node
/**
 * 硬编码色值审计（P2-⑫ 2026-11-25 立）
 *
 * ## 为什么要有它
 *
 * `docs/` 里写着「颜色一律走 token」，但没人能靠肉眼守住这条 ——
 * 2026-11-25 实测：视图里散着 283 处硬编码 hex、106 个不同色值，
 * 其中「比白稍暗一点」的浅底就用了 9 个近似值（fafbfc / fbfcfd / f7f9fc …），
 * 全站看着不统一，但每一处单看都"说得过去"。
 *
 * ## 三类不算违规（否则永远报一堆假警）
 *
 * 1. **`var()` 的 fallback** —— `var(--scia-surface, #ffffff)` 里的白是"token 缺失时兜底"，
 *    本身不是硬编码。全站 63 处，占"颜色属性里 hex 总数"的七成。
 * 2. **`#fff` / `#ffffff` 作文字色** —— 彩底上的白墨（主按钮、深色标签），
 *    语义上不是 surface。计划表明确列为可保留。
 * 3. **`:root` 里的 `--token: #hex`** —— 那是 token 定义本身。
 *
 * ## 用法
 *
 * ```bash
 * cd frontend && npm run verify:color          # 只报数，超过阈值才失败
 * cd frontend && node scripts/verify-color.mjs --list   # 逐条列出
 * ```
 *
 * ## 阈值怎么定的
 *
 * **0 处**。P2-⑫ 收敛完成后，真正"直接在颜色属性里写 hex"的地方已经清零
 * （剩下的 25 处 `#fff` 是彩底白墨，已豁免）。既然现在能做到 0，就按 0 守 —— 
 * 设个 40 的宽松阈值等于默许再写 40 个新色值进来。
 *
 * 将来真需要新颜色：在 `main.css` 的 `:root` 加一个 `--scia-*` token，
 * 然后用 `var()`。这一步成本极低，而"随手写个 hex"正是 ⑫ 花了半天收拾的东西。
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, extname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(fileURLToPath(new URL(".", import.meta.url)), "..", "src");
const LIST = process.argv.includes("--list");
const LIMIT = 0;

/** 允许的"白色"——彩底上的白墨，不是 surface */
const WHITE = new Set(["#fff", "#ffffff"]);

const HEX = /#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b/g;
/* 属性组必须包含 `--xxx`：`--scia-tone-red-bg: #fef2f2` 是 token 定义，
   统计时要单独归一类（不算硬编码），否则会把它误报成违规色值。

   前缀必须是 `^` / `;` / `{` 三者之一。**`{`` 不能漏**：
   `.zz { color: #f00; background: #00f }` 这种单行规则里，第一条声明前面是 `{`，
   只写 `(?:^|;)` 会把 `color` 整条跳过 —— 2026-11-25 变异测试实测漏报，
   注入两个色值只抓到第二个。压缩后的产物 CSS 全是单行规则，这个洞很致命。

   **`border` 的方向简写也要算**：`border-top: 1px solid #f0f1f3` 里的颜色
   既不是 `border:` 也不是 `border-top-color:`。第一版正则只写了
   `border` 和 `border(?:-[a-z]+)?-color`，**把 `border-top` / `border-left`
   这类简写整个漏掉** —— 于是漏报了 DomainExtractionTab 里一处真实硬编码，
   而脚本还报"0 处"。所以方向组必须是 `(?:-(top|right|bottom|left))?`。 */
const COLOR_PROP =
  /(?:^|[;{])\s*(color|background(?:-color)?|border(?:-(?:top|right|bottom|left))?(?:-color)?|outline(?:-color)?|box-shadow|fill|stroke|--[a-z0-9-]+)\s*:\s*([^;{}]+)/gm;

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === "dist") continue;
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, out);
    else if ([".vue", ".css"].includes(extname(name))) out.push(full);
  }
  return out;
}

/** 剥掉 var(...) 整段 —— 里面是 fallback，不算硬编码 */
function dropVar(value) {
  let out = value;
  let prev = null;
  while (prev !== out) {
    prev = out;
    out = out.replace(/var\(\s*--[a-z0-9-]+\s*,[^()]*(?:\([^()]*\))?[^()]*\)/gi, "VAR");
  }
  return out;
}

function extractStyles(file) {
  const src = readFileSync(file, "utf8");
  if (extname(file) === ".css") return [{ code: src, offsetLine: 0 }];
  const blocks = [];
  // 锚行首：LibraryView.vue:434 的 JSDoc 里有 `export:<style>` 字面量（AGENTS 5.19 同类坑）
  const re = /^[ \t]*<style[^>]*>([\s\S]*?)^[ \t]*<\/style>/gm;
  let m;
  while ((m = re.exec(src))) {
    blocks.push({ code: m[1], offsetLine: src.slice(0, m.index).split("\n").length });
  }
  return blocks;
}

const found = []; // { hex, file, line, prop }
/**
 * `rgb()/rgba()` 字面量（通道写数字/百分比），**只报告不阻断**。
 *
 * 为什么单独统计：本脚本的 HEX 正则只认 `#rrggbb`，而全站有大量半透明色
 * 写成 `rgba(37, 99, 235, 0.06)` —— 它们同样是硬编码，却一直不计入
 * "硬编码 N 处"。于是出现"审计 0 处 = 没有违规"的假绿。
 *
 * 为什么不直接算违规：现有 71 处（排除纯黑白阴影后约 41 处），
 * 一次性改红只会逼人加白名单，那又变回假绿。所以先让债务可见。
 */
const RGB = /rgba?\(\s*[\d.]+%?\s*[,\s]\s*[\d.]+%?\s*[,\s]\s*[\d.]+%?[^)]*\)/gi;
const rgbFound = []; // { value, file, line, prop, neutral }
let fallbackCount = 0;
let tokenDefs = 0;
let rgbTokenDefs = 0;
const files = new Set();

for (const file of walk(ROOT)) {
  const rel = relative(ROOT, file).replace(/\\/g, "/");
  for (const { code, offsetLine } of extractStyles(file)) {
    files.add(rel);
    let m;
    COLOR_PROP.lastIndex = 0;
    while ((m = COLOR_PROP.exec(code))) {
      const prop = m[1];
      const raw = m[2];
      const line = (code.slice(0, m.index).match(/\n/g) ?? []).length + 1 + offsetLine;

      const stripped = dropVar(raw);
      fallbackCount += (raw.match(HEX) ?? []).length - (stripped.match(HEX) ?? []).length;

      HEX.lastIndex = 0;
      let h;
      while ((h = HEX.exec(stripped))) {
        const hex = "#" + h[1].toLowerCase();
        // :root / [data-*] 里的 `--xxx: #hex` 是 token 定义
        if (prop.startsWith("--")) {
          tokenDefs++;
          continue;
        }
        if (WHITE.has(hex)) continue; // 白墨，合法
        found.push({ hex, file: rel, line, prop });
      }

      // rgb/rgba 字面量：单独记账，不进 found（不阻断）
      RGB.lastIndex = 0;
      let r;
      while ((r = RGB.exec(stripped))) {
        // `--xxx: rgba(...)` 是 token 定义，和 HEX 分支同样豁免。
        // 第一版漏了这个判断，把 9 处 token 定义算成了债务（实测 40 → 修正后 31）。
        if (prop.startsWith("--")) {
          rgbTokenDefs++;
          continue;
        }
        const value = r[0].replace(/\s+/g, " ").trim();
        // 纯黑/纯白的半透明通常是有意的阴影或遮罩（0,0,0,.08 / 255,255,255,.85），
        // 归为 neutral，不计入"彩色硬编码"债务
        const neutral = /^(?:rgba?\(\s*(?:0|255)\s*,\s*(?:0|255)\s*,\s*(?:0|255)\b)/i.test(value);
        rgbFound.push({ value, file: rel, line, prop, neutral });
      }
    }
  }
}

// ---------------- 入口健全性 ----------------
// 扫 0 个文件时"通过"毫无意义（AGENTS 5.19）
if (files.size < 20) {
  console.error(`✗ 只扫描到 ${files.size} 个文件，低于下限 20 —— 扫描根不对，结论不可信`);
  process.exit(2);
}

// ---------------- 汇总 ----------------
const byHex = new Map();
for (const f of found) byHex.set(f.hex, (byHex.get(f.hex) ?? 0) + 1);

console.log(`扫描 ${files.size} 个文件`);
console.log(`  已是 token 定义（:root 里）           ${tokenDefs} 处  ← 不算违规`);
console.log(`  var() 里的 fallback                  ${fallbackCount} 处  ← 不算违规`);
console.log(`  #fff / #ffffff 作颜色                （已豁免）    ← 彩底白墨`);
console.log(`  真正的硬编码色值（#hex）             ${found.length} 处 / ${byHex.size} 个值`);
const coloredRgb = rgbFound.filter((x) => !x.neutral);
console.log(`  rgb()/rgba() 字面量                  ${rgbFound.length} 处`
  + `（彩色 ${coloredRgb.length} / 黑白遮罩 ${rgbFound.length - coloredRgb.length}）  ← 不阻断`);
if (rgbTokenDefs) {
  console.log(`  其中已是 token 定义（:root 里 rgb）    ${rgbTokenDefs} 处  ← 不算违规`);
}

if (byHex.size) {
  console.log("\n出现在颜色属性里的色值：");
  for (const [hex, n] of [...byHex].sort((a, b) => b[1] - a[1])) {
    console.log(`  ${hex.padEnd(9)} ${String(n).padStart(3)} 处`);
  }
}

if (LIST && found.length) {
  console.log("\n逐条明细：");
  for (const f of found) console.log(`  ${f.file}:${f.line}  ${f.prop}: ${f.hex}`);
}

/* rgb 债务明细：只在 --list 时打印，平时只给总数。
   默认不打印 71 行，否则没人会读"硬编码 0 处"这个结论。 */
if (LIST && coloredRgb.length) {
  console.log("\nrgb()/rgba() 彩色字面量明细（债务，非阻断）：");
  for (const x of coloredRgb) console.log(`  ${x.file}:${x.line}  ${x.prop}: ${x.value}`);
}

console.log("");
if (found.length > LIMIT) {
  console.error(`✗ 硬编码 ${found.length} 处 > 阈值 ${LIMIT} —— 有人写了新的色值，请改用 --scia-* token`);
  console.error(`  查 token 清单：frontend/src/styles/main.css 的 :root`);
  process.exit(1);
}
console.log(`✓ 硬编码 ${found.length} 处 ≤ ${LIMIT}，无新增色值`);
