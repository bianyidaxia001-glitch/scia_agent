#!/usr/bin/env node
/**
 * 字号口径校验（P2-⑬ 2026-11-25 立）
 *
 * ## 为什么需要它
 *
 * P2-⑬ 前全站有 **30 个不同 font-size 值**、661 处声明，其中 4 个是半像素
 * （10.5 / 11.5 / 12.5 / 13.5），还有一个 13px 夹在 12 和 14 之间 ——
 * 1px 差在 12px 基线上视觉不可辨，层级实际靠颜色撑。
 *
 * 收敛后只允许 6 档：11 / 12 / 14 / 16 / 20 / 24。
 *
 * ## 校验什么、不校验什么
 *
 * **校验**：每个 `font-size` 的**解析值**落在允许集内。
 *   写成 `var(--scia-fs-xs)` 或 `12px` 都行 —— 这里跟着 var 定义解析，
 *   所以只要有新值通过变量渗进来也能抓到。
 *
 * **不校验**：用哪个档（13.5 还是 17 该给正文）。那需要看 DOM 场景，
 *   静态分析判不了 —— 这一层靠 `docs/design-v2.md` §三 的判据 + 人工 review。
 *
 * ## 两类豁免
 *
 * 1. `clamp(...)` / `calc(...)` —— 响应式派生值，不是固定档
 * 2. `inherit` / `1em` 等相对值 —— 继承父级，不算新档
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, extname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(fileURLToPath(new URL(".", import.meta.url)), "..", "src");
const LIST = process.argv.includes("--list");

/** 旧口径的 6 档（px）。
 *
 * **已于 2026-12-02 全量迁移完毕，此处清空** —— 迁移完成后它不该再有任何成员，
 * 否则旧档会一直「合法」，纪律就失效了。
 *
 * 保留这个常量（空集合）而不是删掉它：脚本里的双轨判定逻辑还在用，
 * 将来若要做第二代字号调整，把旧档填进来就能重新获得「进度表」能力。
 */
const LEGACY = new Set([]);

/** v2 口径的 5 档（px）：见 docs/design-v2.md「字号阶梯」 */
const V2 = new Set([11, 11.5, 13.5, 17, 30]);

/** 允许集 = 双轨并集。全部页面迁完后，把 LEGACY 清空即变成严格 5 档。 */
const ALLOWED = new Set([...LEGACY, ...V2]);

/** 判定某字号属于哪一轨 */
function track(px) {
  if (V2.has(px) && LEGACY.has(px)) return "both";   // 11 两套都有
  if (V2.has(px)) return "v2";
  if (LEGACY.has(px)) return "legacy";
  return "bad";
}

const FS = /(?:^|[;{])\s*font-size\s*:\s*([^;{}]+)/gm;
const VAR_DEF = /(--scia-fs-[a-z0-9-]+)\s*:\s*([^;{}]+)/g;

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === "dist") continue;
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, out);
    else if ([".vue", ".css"].includes(extname(name))) out.push(full);
  }
  return out;
}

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

const files = walk(ROOT);
const vardefs = new Map();   // --scia-fs-* -> 值
const uses = [];             // { raw, file, line }
const variablesSeen = [];

for (const file of files) {
  const rel = relative(ROOT, file).replace(/\\/g, "/");
  for (const { code, offsetLine } of extractStyles(file)) {
    // 先收集变量定义（可能和用法在同一文件）
    VAR_DEF.lastIndex = 0;
    let vm;
    while ((vm = VAR_DEF.exec(code))) vardefs.set(vm[1], vm[2].trim());

    FS.lastIndex = 0;
    let m;
    while ((m = FS.exec(code))) {
      const raw = m[1].trim();
      const line = (code.slice(0, m.index).match(/\n/g) ?? []).length + 1 + offsetLine;
      // var(--x, 12px) 的 fallback 也是"一个会被实际用到的字号" —— 必须校验。
      // 只跳过纯 var(--x)（值完全由变量决定，已在变量定义处查过）。
      const fb = raw.match(/^var\(\s*--[a-z0-9-]+\s*,\s*([^)]+)\)$/);
      if (fb) {
        uses.push({ raw: fb[1].trim(), file: rel, line, viaFallback: true });
        continue;
      }
      if (raw.startsWith("var(")) {
        variablesSeen.push({ raw, file: rel, line });
        continue;
      }
      uses.push({ raw, file: rel, line });
    }
  }
}

/** 把值解析成 px 数字；解析不了返回 null */
function toPx(raw) {
  const v = raw.trim().replace(/\s*!important$/, "");
  if (/^(inherit|unset|initial|revert)$/i.test(v)) return "skip";
  if (/^\d+(\.\d+)?em$/.test(v)) return "skip";          // 相对字号
  if (/%$/.test(v)) return "skip";
  const m = v.match(/^(\d+(?:\.\d+)?)px$/);
  if (m) return parseFloat(m[1]);
  if (/^(\d+(?:\.\d+)?)pt$/i.test(v)) {
    const pt = parseFloat(v);
    return pt * 96 / 72;                                  // 12pt = 16px
  }
  if (/(clamp|calc|min|max)\(/.test(v)) return "skip";    // 派生值
  return null;                                            // 不认识 → 算异常
}

// ---- 入口健全性 ----
if (files.length < 20) {
  console.error(`✗ 只扫描到 ${files.length} 个文件，低于下限 20 —— 扫描根不对`);
  process.exit(2);
}
if (uses.length + variablesSeen.length < 100) {
  console.error(`✗ 只找到 ${uses.length + variablesSeen.length} 条 font-size，低于下限 100 —— 正则可能失效`);
  process.exit(2);
}

// ---- 检查变量定义本身 ----
const badVars = [];
for (const [name, val] of vardefs) {
  const px = toPx(val);
  if (px === "skip" || px === null) {
    badVars.push({ name, val, why: "无法解析为固定 px" });
  } else if (!ALLOWED.has(px)) {
    badVars.push({ name, val, why: `${px} 不在允许集` });
  }
}

// ---- 检查直接写死的值 ----
const bad = [];
const dist = new Map();
for (const u of uses) {
  const px = toPx(u.raw);
  if (px === "skip") continue;
  if (px === null) {
    bad.push({ ...u, why: "无法解析" });
    continue;
  }
  dist.set(px, (dist.get(px) ?? 0) + 1);
  if (!ALLOWED.has(px)) bad.push({ ...u, px, why: `${px}px 不在允许集` });
}

console.log(`扫描 ${files.length} 个文件`);
console.log(`  font-size 声明           ${uses.length + variablesSeen.length} 处` +
            `（其中走变量 ${variablesSeen.length} 处）`);
console.log(`  --scia-fs-* 变量定义     ${vardefs.size} 个`);
console.log(`  旧口径（待迁移）          ${[...LEGACY].sort((a, b) => a - b).join(" / ")}`);
console.log(`  v2 口径（已迁移）         ${[...V2].sort((a, b) => a - b).join(" / ")}`);
console.log("\n直接写死的字号分布：");
let v2Count = 0;
let legacyCount = 0;
let allCount = 0; // 所有能判定的声明总数（分母的真实口径）
for (const [px, n] of [...dist].sort((a, b) => b[1] - a[1])) {
  const t = track(px);
  const label = t === "v2" ? "← v2" : t === "legacy" ? "  (旧)" : t === "both" ? "  (共用)" : "  ✗";
  if (t === "v2" || t === "both") v2Count += n;
  if (t === "legacy" || t === "both") legacyCount += n;
  allCount += n;
  console.log(`  ${String(px).padStart(5)}px  ${String(n).padStart(4)} 处${label}`);
}

/* 分母用 allCount（每处声明只算一次），不能用 v2Count + legacyCount ——
 * 11px 同时属于两套体系（both），那样算会被计两遍，进度永远到不了 100%。
 * 这是第一版的口径 bug：报 77.2% 时实际已迁移 100%，只是分母虚高。 */
const total = allCount;
if (total > 0) {
  const pct = ((v2Count / total) * 100).toFixed(1);
  console.log(`\n  v2 档位占比  ${v2Count} / ${total} = ${pct}%  ${pct === "100.0" ? "（已全量迁移，可清空 LEGACY）" : "（S3 进行中）"}`);
}

if (badVars.length) {
  console.error(`\n✗ 变量定义有问题（${badVars.length} 个）：`);
  for (const b of badVars) console.error(`  ${b.name}: ${b.val}  —— ${b.why}`);
}

if (bad.length) {
  console.error(`\n✗ 规格外字号（${bad.length} 处）：`);
  for (const b of bad.slice(0, 25)) {
    console.error(`  ${b.file}:${b.line}  font-size: ${b.raw}  → ${b.why}`);
  }
  if (bad.length > 25) console.error(`  ... 另 ${bad.length - 25} 处（--list 看全部）`);
  if (LIST) for (const b of bad) console.log(`  ${b.file}:${b.line}  ${b.raw}`);
  process.exit(1);
}

const kinds = new Set([...dist.keys()]);
if (badVars.length === 0) {
  console.log(`\n✓ 字号口径通过：直接写死的值只有 ${[...kinds].sort((a, b) => a - b).join(" / ")}px 共 ${kinds.size} 档`);
}
