#!/usr/bin/env node
/**
 * 圆角口径校验（2026-11-25 立，P2-⑭ 收尾）
 *
 * ## 为什么必须用 postcss 而不是 grep / 正则
 *
 * 本仓库在圆角上栽过三次，全是同一类错误：**源码看着对、口径算错**。
 *   1. 2026-11-23 基线统计漏了 `layouts/` 与 `styles/` 两个目录，改了约 2 倍的工作量
 *   2. 2026-11-25 P2-⑭ 收尾用 `grep -o 'border-radius: *([^;]+);'` 复算，`[^;]` 跨行
 *      吃进注释里的说明文字（`--el-card-border-radius:4px`、`border-radius:0}`），
 *      凭空跑出 `1px / 2px / 24px` 和 3 个假的 `4px` —— 差点被当成"没收敛干净"
 *   3. 同一天 EP 覆盖修复里，注释里多一个注释结束符（星号加斜杠）导致整条规则被
 *      CSS 解析器吞掉，grep 能在产物里搜到字符串，但浏览器 `cssRules` 里根本没有这条规则
 *      —— 写这个脚本时我又犯了一次同样的错，注释里直接写了那个符号，脚本自己语法报错。
 *
 * 结论：**只要涉及"数 CSS 里写了什么"，就必须走解析器**。正则只能用于"找一个具体字符串在哪一行"。
 *
 * ## 用法
 *
 * ```bash
 * cd frontend && npm run verify:radius           # 校验，失败退出码 1
 * cd frontend && node scripts/verify-radius.mjs --list # 附逐条明细
 * ```
 *
 * ## 量什么、不量什么（2026-11-25 与两位成员对齐后定稿）
 *
 * **量**：声明里出现的**字面像素值**，逐个 token 抽。所以 `border-radius: 0 6px 6px 0`
 * 会产出 `0, 6px, 6px, 0` 四个 token —— 裸 `0` 必须能被看见。
 * （早期版本用 `/px|%/` 匹配，裸 `0` 隐形，报告"全站 0 处直角"是假的。）
 *
 * **不量**：绝对计数。只有 `4px` 因为带语义（两处明文例外）才断言精确数量；
 * `6/8/12/999/50%/0` 一律只断言"属于允许集"，不断言出现多少次 ——
 * 一个值出现 120 次还是 121 次，取决于怎么数多值简写，是**没有共识且不承载语义**的数字。
 * 拿它当验收线只会制造假报警。
 *
 * **另量**：`!important` 圆角必须为 0（这个仓库不允许用 !important 兜圆角）。
 *
 * ## 口径（2026-11-25 定稿）
 *
 * - **档位**：`{6, 8, 12, 999}` + `50%`（圆形）+ `0`（直角，不计档）
 * - **明文例外**：`4px` 恰好 2 处
 *   - `styles/main.css` 的 `::-webkit-scrollbar-thumb`（8px 宽下 4 与 999 视觉等价）
 *   - `styles/main.css` 的 `.el-checkbox--small .el-checkbox__inner`（12×12 复选框，6px 会成正圆）
 * - **禁止出现**：`1 / 2 / 3 / 5 / 7 / 9 / 10 / 13 / 14 / 16 / 20 / 24px` 等规范外值
 * - `calc(...)` 是可派生格式（源码不含具体像素值），按"逻辑档位"归并，不参与字面值断言
 * - **`!important` 圆角只允许 1 处**：`components/PaperPreview.vue` 的全屏预览弹层。
 *   它把 el-dialog 拆成"一页纸"，必须压掉 EP 的一切视觉包装（宽/边距/阴影/圆角全归零）。
 *   这是**推翻组件外观**，不是"补一个 EP 没给的圆角"——后者才是本文件要防的滥用。
 */

import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, extname } from "node:path";
import { fileURLToPath } from "node:url";

/* ---- 皮肤口径（2026-12-07 S0）----
 *
 * 允许集不再写死在本文件里，改从 `scripts/skin-rules.json` 读。
 * 原因：D 方向要把圆角从「0 / 3px」改成「6px 卡片 + 6px 容器 + 4px 标签」，
 * 而直接放宽这里的 ALLOWED 等于放弃质量基线（以后任何圆角都能进）。
 *
 * 现在的口径是「按皮肤切换」，两套都必须跑绿：
 *   SKIN=paper npm run verify:radius   ← v2 稿纸（3px 刀口）
 *   SKIN=blue  npm run verify:radius   ← D 描边细线（6/4px）
 *
 * 默认 blue —— 当前在做的方向。想验旧口径就显式传 paper。
 * 为什么默认不是 paper：CI 与日常都该盯「正在做的那个」，否则改完 D 再跑校验，
 * 跑的是旧口径，等于没验。 */
const SKIN = process.env.SKIN || "blue";
const RULES_PATH = join(fileURLToPath(new URL(".", import.meta.url)), "skin-rules.json");
let RULES;
try {
  RULES = JSON.parse(readFileSync(RULES_PATH, "utf8"))[SKIN];
} catch (e) {
  console.error(`✗ 读不到皮肤口径 ${SKIN}：${RULES_PATH}\n  ${e.message}`);
  process.exit(2);
}
if (!RULES) {
  console.error(`✗ skin-rules.json 里没有 "${SKIN}" 这一档（可选：paper / blue）`);
  process.exit(2);
}

/** 允许 !important 的文件（推翻组件外观的特例，不是补圆角的捷径）。
 *  blue 口径多放行 `styles/skin/blue.css` —— 皮肤层要压 v2 的 `!important`
 *  （例如 `home-view.css` 里那条 scoped `background: transparent !important`），
 *  这是「换皮肤」本身的必要动作，不是随手补圆角。 */
const IMPORTANT_ALLOWED_FILES = RULES.radiusImportantAllowedFiles;

/**
 * postcss **不是本项目的直接依赖**，故意不加进 package.json（项目纪律：不加依赖）。
 *
 * 它来自 `vue → @vue/compiler-sfc → postcss`，是 **vue 的生产依赖链**
 * （lock 里 `dev: undefined`，`npm ci --production` 也会装），
 * 不是 vite 的 dev 依赖 —— 所以「vite 升级改传递树会失效」这个风险对它不成立。
 *
 * 即便如此，仍然做显式兜底：缺失时**明确报错并给出装法**，绝不静默降级成正则。
 * 理由见文件头第 3 条 —— 这个仓库在"数 CSS"上栽的三次，全都是"静默给出了看似合理的错数"。
 */
let postcss;
try {
  postcss = (await import("postcss")).default;
} catch {
  console.error(
    "✗ 找不到 postcss 解析器。\n" +
      "  它本应随 vue 一起装上（vue → @vue/compiler-sfc → postcss）。\n" +
      "  若确实缺失，在 frontend/ 下执行：npm install --no-save postcss\n" +
      "  （用 --no-save：这是验收工具的需要，不该写进 package.json 的依赖清单）",
  );
  process.exit(2);
}

const ROOT = join(fileURLToPath(new URL(".", import.meta.url)), "..", "src");
const LIST = process.argv.includes("--list");

/* ---- 扫描范围 ---- 
 *
 * 必须与**生效范围**一致。paper 口径下 `styles/skin/` 整个目录不生效
 * （摘皮肤 = 删 main.ts 一行 import，那个文件不会被打包），
 * 扫它只会报「6px 未知档位」这种假失败 —— 而假失败会让人开始怀疑真规则。
 *
 * 排除项写在 skin-rules.json 的 `excludePaths`，不在这里硬编码。 */
const EXCLUDE = RULES.excludePaths ?? [];
const excluded = (rel) => EXCLUDE.some((p) => rel === p || rel.startsWith(p));

/** 允许的字面值 → 期望出现次数（null = 不限）
 *
 * **2026-12-02 收紧**：v2 定的是「圆角一律 0」，所以 6px / 8px / 12px 三档已从
 * 白名单移除 —— 留着它们等于给旧档留后门，谁都能再写一个 8px 而不被发现。
 *
 * 只保留三类真正需要的：
 *   · 0      —— 直角，v2 的唯一正解
 *   · 50%    —— 真圆（状态点、头像位）
 *   · 999px  —— 真胶囊（进度条、dot）
 *   · 4px×0  —— **2026-12-06 起清零**（见下）
 *
 * 现在它们都必须是 null（不限量）还是 0 处？—— 都是 null，
 * 因为 0 已经统一，不需要按次数卡；999/50% 用在真圆元素上，数量随页面增长。
 */
/** 允许的字面值 → 期望出现次数（null = 不限）。来源见 skin-rules.json。
 *
 * paper: 0 / 3px / 50% / 999px（4px 必须为 0，要用就写 token）
 * blue : 上面四个 + 6px（卡片与容器）+ 4px（标签） */
const ALLOWED = RULES.allowedRadius;

/** 出现即失败（规范外档位）。blue 额外禁 8px / 12px ——
 * 那两个是旧版（4815b39）的圆角，D 不用；留着会让「照着旧版抄」蒙混过关。 */
const FORBIDDEN = RULES.forbiddenRadius;

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === "dist") continue;
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, out);
    else if ([".vue", ".css"].includes(extname(name))) out.push(full);
  }
  return out;
}
/** 从 .vue 里抠出所有 <style> 块内容；.css 直接返回全文。
 *
 * ⚠ 必须锚定行首。`views/LibraryView.vue:434` 的 JS 注释里有 `export:<style>` 这种
 * 字面量，宽松的 `<style[^>]*>` 会把它当成样式块开头，一路吃到真正的 `</style>`，
 * 结果把整段 script 当 CSS 解析、直接报 `Unknown word void`。
 * SFC 的 style 标签一定在行首（允许缩进），锚 `^` 就够。 */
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

const found = []; // { value, file, line, prop, selector }
const calcs = [];
const important = []; // 圆角上用 !important 的一律记下来（这个仓库不允许）

// ---- 入口健全性检查（2026-11-25 补，防"扫 0 个文件也算通过"）----
// 验收脚本最危险的失败模式不是报错，是**什么都没扫到然后通过**。
// 2026-11-25 实测：早期版本在空的 src/ 下会输出一份和真实仓库极像的分布并判通过，
// 因为空集合里没有任何违规值 —— 这是逻辑上必然的假绿。
// 所以先确认真扫到了东西，再谈口径。
const parsedFiles = [];
const parsedDirs = new Set();

for (const file of walk(ROOT)) {
  const rel = relative(ROOT, file).replace(/\\/g, "/");
  if (excluded(rel)) continue;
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
    parsedDirs.add(rel.split("/")[0]);
    root.walkDecls((decl) => {
      if (!/^border(-(top|right|bottom|left))?(-(left|right))?-radius$/i.test(decl.prop)) return;
      const line = (decl.source?.start?.line ?? 0) + offsetLine;
      const selector = decl.parent?.selector ?? "";
      const raw = decl.value.trim();
      if (decl.important) important.push({ file: rel, line, prop: decl.prop, value: raw });
      if (raw.includes("calc(")) {
        calcs.push({ file: rel, line, prop: decl.prop, value: raw });
        return;
      }
      // 一条声明可能带 4 个值（`0 6px 6px 0`），逐个抽
      const tokens = raw.match(/(\d+(?:\.\d+)?(?:px|%|rem|em))|(?<![\w.])0(?![\w.%])/g) ?? [];
      for (const t of tokens) found.push({ value: t, file: rel, line, prop: decl.prop, selector });
    });
  }
}

// ---------------- 入口健全性断言 ----------------
// 阈值刻意写宽松：只要求"明显扫到了一整个 src"，不要求精确文件数（文件会增删）。
// 真实仓库当前 ≈42 个文件含 border-radius 声明、分布在 views/layouts/styles/components 四层。
const MIN_FILES = 20;
const MIN_DECLS = 100;

if (parsedFiles.length < MIN_FILES) {
  console.error(
    `\n✗ 只解析到 ${parsedFiles.length} 个样式块，低于下限 ${MIN_FILES}。\n` +
      `  说明扫描根不对或文件没找到 —— 这种状态下"通过"毫无意义。\n` +
      `  扫描根: ${ROOT}\n` +
      `  解析到的文件: ${parsedFiles.length ? parsedFiles.join(", ") : "（无）"}`,
  );
  process.exit(2);
}
if (found.length < MIN_DECLS) {
  console.error(
    `\n✗ 只抽到 ${found.length} 个字面值 token，低于下限 ${MIN_DECLS}。\n` +
      `  可能全文都在 calc()/var() 里，也可能解析出问题了。`,
  );
  process.exit(2);
}

// ---------------- 汇总 ----------------
const counts = {};
for (const { value } of found) counts[value] = (counts[value] ?? 0) + 1;

console.log(`皮肤口径：${SKIN}`);
console.log(
  `扫描范围：${new Set(parsedFiles).size} 个文件（${parsedFiles.length} 个 <style> 块）/ ` +
    `${found.length} 个字面值 token / 目录 ${[...parsedDirs].sort().join(", ")}`,
);
console.log("\n圆角字面值分布：");
for (const [v, n] of Object.entries(counts).sort((a, b) => b[1] - a[1])) {
  const mark = FORBIDDEN.includes(v) ? "  ✗ 规范外" : ALLOWED[v] !== undefined ? "" : "  ✗ 未知档位";
  console.log(`  ${v.padStart(7)}  ${String(n).padStart(4)}${mark}`);
}
if (calcs.length) {
  console.log(`\ncalc() 派生格式 ${calcs.length} 处（按逻辑档位归并，不参与字面值断言）：`);
  for (const c of calcs) console.log(`  ${c.file}:${c.line}  ${c.prop}: ${c.value}`);
}

// ---------------- 断言 ----------------
const errors = [];

// !important：项目纪律不允许用它兜圆角（会让后续改动全部失效且难查）
// 唯一豁免是"推翻组件外观"的特例（全屏预览纸面），见文件头说明
const badImportant = important.filter((h) => !IMPORTANT_ALLOWED_FILES.includes(h.file));
if (badImportant.length) {
  errors.push(
    `圆角上出现 ${badImportant.length} 处不该有的 !important：` +
      badImportant.map((h) => `${h.file}:${h.line} ${h.selector || h.prop}`).join("、"),
  );
}

for (const [v, n] of Object.entries(counts)) {
  if (FORBIDDEN.includes(v)) {
    const where = found.filter((f) => f.value === v).slice(0, 3).map((f) => `${f.file}:${f.line}`);
    errors.push(`规范外圆角 ${v} × ${n}（${where.join("、")}${n > 3 ? " …" : ""}）`);
  } else if (ALLOWED[v] === undefined) {
    errors.push(`未知档位 ${v} × ${n}`);
  } else if (ALLOWED[v] !== null && n !== ALLOWED[v]) {
    errors.push(`${v} 期望 ${ALLOWED[v]} 处，实得 ${n} 处`);
  }
}

// 4px 归零之后不再判落点：只要出现就是违规，上面的计数校验已经报过了

if (LIST) {
  console.log("\n逐条明细：");
  for (const f of found.sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line)) {
    console.log(`  ${f.file}:${f.line}  ${f.prop}: ${f.value}`);
  }
}

if (errors.length) {
  console.error(`\n✗ 圆角口径校验失败（${errors.length} 项）：`);
  for (const e of errors) console.error(`  - ${e}`);
  process.exit(1);
}

console.log(`\n✓ 圆角口径通过（${SKIN}）：字面值只有 ` + Object.keys(ALLOWED).join(" / "));
