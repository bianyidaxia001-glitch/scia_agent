#!/usr/bin/env node
/**
 * 文档路径校验（2026-12-13）：文档里写的脚本 / 文件路径必须真实存在。
 *
 * ## 为什么需要它
 *
 * 这个项目反复出现同一类缺陷：**清理会留尾巴**。
 * 2026-12-12 大清理（删 `_probe/` `_shots/` 与各轮目录）之后，
 * 四类引用没跟上：校验脚本仍要求目录存在（`check-all` 一直红）、
 * 验收表指向已删脚本、README 写「四个分区」、`.env.example` 缺示例。
 *
 * 2026-12-13 又抓到三处：`_probe-reviews-overflow.mjs`（已删，验收表还让人跑它）、
 * `docs/写入了但读不出来_检查清单.md` 两条 smoke 命令少了 `_tool/` 段
 * （照着敲必然 `No such file`，而那两条正是「写入侧无阻碍、读取侧悄悄不认」
 * 这类问题的唯一检查手段）、`_打包交付.py` 少了 `_tool/`。
 *
 * 手工 grep 能抓到当次，抓不到下一次。所以做成机械判据。
 *
 * ## 判据
 *
 * 扫 `AGENTS.md` + `docs/**\/*.md`，抽出形如
 * `docs/x.md` / `frontend/scripts/x.mjs` / `backend/scripts/x.py` / `_工作区/.../x.*`
 * 的引用，逐个判 `existsSync`。
 *
 * ## 范围：只查「带目录前缀」的路径，**不查裸文件名**
 *
 * 这是个刻意的取舍，别「顺手扩一下」：
 *
 * 实测把裸 `X.md` 也纳入（78 处），报出 13 处缺失，而其中 11 处是
 * **历史叙述**（「2026-12-12 清理删掉了 `验收_20261210.md`」这类）。
 * 历史叙述本来就该提已删文件 —— 把它判红等于要求删掉历史。
 * 只剩 2 处是真问题，而 13 处的噪音足够让下一个人把整条规则关掉。
 *
 * 两类引用的代价完全不同：
 * - 带前缀的路径 = **能照着敲的命令**。写错就是 `No such file`，白查十分钟
 * - 裸文件名 = 供阅读的提及。找不到就在脑子里换个词，代价接近 0
 *
 * 所以只守前者。真要看裸文件名，用这条人工扫（不进门禁）：
 *   grep -rhoP '(?<![\w/.])[\w\u4e00-\u9fff-]+\.md' AGENTS.md docs/*.md | sort -u
 *
 * ## 三类**故意**不存在的引用（必须放过，否则规则会被绕过）
 *
 * 1. `~~` 删除线包着的 —— 这是「已删，但留档说明为什么删、用 `git show` 怎么取回」，
 *    是本项目记录历史的标准写法。把它判红等于要求删掉历史说明。
 * 2. 同一行出现 `git log` / `git show` / `git diff` 的 —— 引用是 git 参数，
 *    指向历史里的文件，本来就不该在磁盘上。
 * 3. 含 `*` / `<` / `…` / `xxx` 的 —— 通配与占位符，不是具体路径。
 *
 * 这三条都要有，少一条就会出现「这条规则太吵，关掉吧」，而关掉之后
 * 真尾巴也没人管了 —— 那是这个脚本最怕的结局。
 *
 * ## 用法
 *
 *   npm run verify:docpaths
 *
 * 失败时打印「文件 → 失效路径」，退出码 1。
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(fileURLToPath(new URL(".", import.meta.url)), "..", "..");

/**
 * ## 范围：「照着做」的文档，不是所有文档
 *
 * 实测全扫 `docs/` 有 **192 处引用 / 31 处缺失**，而其中 23 处是**历史叙述**
 * （「2026-12-12 清理删掉了 `验收_20261210.md`」「原 `产品诊断与重做方案.md`
 * 已并进本文」）。这些提已删文件是**对的** —— 判红等于要求删掉历史。
 *
 * 噪音的代价是具体的：31 条里 23 条假阳性，下一个人第一反应是把整条规则关掉，
 * 而关掉之后真问题也没人管了。所以按「这份文档会不会被人照着执行」来划线：
 *
 * - **进范围**：上手 / 验收 / 排查 / 演示 / 交付 —— 里面每条命令都会被敲
 * - **不进范围**：`design-v2.md`、`B9_*.md`、各轮改造计划 —— 读的是结论，
 *   里面提到 `_工作区/_b9_verify_generic.py` 是「当时这么验的」，脚本没了不影响今天动手
 *
 * 划线以后：**172 处引用 / 缺失 8 处，8 处全是真问题**（少了 `_tool/` 段、
 * 指向已删报告、README 说「进度以某个已删文件为准」）。
 *
 * 另有一条：**变更记录表里的行整行跳过**（`| 2026-12-13 | ...`）。
 * 那张表是「那天发生了什么」，引用当时的报告是准确的，报告后来被清掉不是它的错。
 */
const GATE_DOCS = [
  // 根目录：接手的人最先看这几份
  "AGENTS.md",
  "README.md",
  "先看我.txt",
  "体验指南.md",
  "交付说明.md",
  // docs 下：会被照着执行的
  "docs/坑清单.md",
  "docs/演示脚本.md",
  "docs/验收标准.md",
  "docs/已知限制.md",
  "docs/eval.md",
  "docs/启动与运维手册.md",
];

/** 变更记录表的行：`| 2026-12-13 | ...`。整行跳过（见上面的说明）。 */
const CHANGELOG_ROW = /^\|\s*20\d\d-\d\d-\d\d\s*\|/;

/**
 * 「这一行在讲某个文件已经不在了」——整行跳过。
 *
 * ## 为什么允许这种模糊规则
 *
 * 剩下的假阳性全都在 AGENTS.md 的**「原文档 / 行数 / 现在在哪」表**里：
 *
 *   | `docs/界面可用性诊断.md` | 468 | 同上（已删） |
 *   | `docs/产品诊断与重做方案.md` | 1538 | **2026-12-08 已删**，用 `git show` 取回 |
 *
 * 这些行**必须**写出文件名，否则「哪份文档去哪了」根本没法交代。
 * 判红等于逼人删掉这份去向表 —— 那比漏查更糟。
 *
 * 精确识别（“它是不是在某张叫『现在在哪』的表里”）要解析 markdown 表格结构，
 * 脆且难维护。判词便宜、够准：一行里出现「已删 / 删除 / 清理 / 移出 / 已随 / 删档」
 * 就认为它在讲删除，跳过。
 *
 * **代价说清**：如果有人写「不要删除 `docs/foo.md`」，这行会被跳过 ——
 * 那种句子出现频率接近 0，而它误命中的后果是**漏查一处**，不是报错。
 * 反过来（不加这条）的后果是 23 条假阳性，规则会被关掉，后果是**全都不查**。
 * 两害相权，选前者。
 */
const ABOUT_DELETION = /已删|删除|清理|移出|已随|删档/;

/** 引用形如 `docs/xx.md`、`frontend/scripts/x.mjs`、`_工作区/.../x.py`。
 *
 * 前面不能紧跟字母 / 斜杠 / 点 / 连字符 —— 否则 `a/docs/x.md` 会被截成 `docs/x.md`，
 * 那一段真实存在就会**误判为通过**（比报错更糟）。
 *
 * ⚠️ **不要把反引号放进排除类。** 第一版放了，结果文档里 90% 的引用
 * 都写成 `` `docs/x.md` ``（正常格式），全被排除掉 ——
 * 1800 行文档只查出 18 处引用，而注入一个坏路径照样报 ✓（实测）。
 * 「排除字符类写宽了」不会报错，只会安静地少查，而且少查的正是最常见的那种写法。 */
const REF = /(?<![\w/.\-])((?:docs|frontend\/scripts|backend\/scripts|_工作区)\/[\w\-./\u4e00-\u9fff]+\.(?:md|py|mjs|json|jsonl))/g;

/** 这段 inline code 里是 git 参数 → 里面的引用指向历史文件。
 *
 * **必须按「段」判，不能按「行」判。** 第一版是整行含 `git show` 就跳过，
 * 于是 `... 跑 \`_工作区/_tool/_smoke_all_get.py\` ... 用 \`git show <commit>:...\``
 * 这种一行里既有真命令又有 git 取回提示的，**真命令被一起放过了** ——
 * 注入一个坏路径进去，脚本照样报 ✓（实测）。
 * 「跳过范围大于必要范围」是这类校验最常见的失效方式：
 * 它不会报错，只会安静地少查几处，而少查的那几处正是混合行。 */
const GIT_IN_SPAN = /\bgit\s+(log|show|diff|cat-file)\b/;

/** 一行里所有反引号包住的片段：[start, end)。用来判「这个引用属于哪一段」。 */
function codeSpans(line) {
  const spans = [];
  let open = -1;
  for (let i = 0; i < line.length; i++) {
    if (line[i] !== "`") continue;
    if (open < 0) open = i;
    else {
      spans.push([open, i + 1]);
      open = -1;
    }
  }
  return spans;
}

function walk(dir, out) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      // compliance 子目录是合同模板，里面的路径是对方法律条款，不是本仓文件
      if (name === "compliance" || name === "node_modules") continue;
      walk(p, out);
    } else if (name.endsWith(".md")) {
      out.push(p);
    }
  }
  return out;
}

const files = [];
const absent = [];
for (const rel of GATE_DOCS) {
  const abs = join(ROOT, rel);
  if (existsSync(abs)) files.push(abs);
  else absent.push(rel);
}
// 名单里的文档不存在 = 改名了而名单没跟着改 —— 那会让覆盖悄悄变少，
// 必须报出来（这类「规则自己失效」比漏掉一个路径严重）
if (absent.length) {
  console.log(`✗ 名单里的文档不存在：${absent.join(", ")}`);
  console.log("  改名了就改本脚本的 GATE_DOCS，否则这几份等于没查");
  process.exit(2);
}

let checked = 0;
const skipped = { wildcard: 0, strike: 0, gitSpan: 0, deletion: 0 };
const missing = [];
/** 跳过原因分开数：**「跳过 156 处」和「跳过 0 处」看起来一样安全**，
 *  但前者可能是规则把真引用也吞了。分类打印才能判断这条校验还在不在干活。 */

for (const file of files) {
  const rel = relative(ROOT, file).replace(/\\/g, "/");
  const lines = readFileSync(file, "utf8").split(/\r?\n/);
  lines.forEach((line, idx) => {
    for (const m of line.matchAll(REF)) {
      const ref = m[1];
      if (/[*<…]|xxx/.test(ref)) {
        skipped.wildcard++;
        continue;
      }
      // 删除线：取引用前后各 2 个字符，任一侧是 `~~` 就算刻意留档
      const before = line.slice(Math.max(0, m.index - 2), m.index);
      const after = line.slice(m.index + ref.length, m.index + ref.length + 2);
      if (before === "~~" || after === "~~") {
        skipped.strike++;
        continue;
      }
      // 引用所在的那个 inline code 段本身就是 git 命令 → 它指向历史文件
      const span = codeSpans(line).find(([a, b]) => m.index >= a && m.index < b);
      const spanText = span ? line.slice(span[0], span[1]) : "";
      if (GIT_IN_SPAN.test(spanText)) {
        skipped.gitSpan++;
        continue;
      }

      checked++;

      // ⚠️ 顺序很重要：**先判存在，再谈豁免**。
      // 第一版是「整行含『删除』就跳过」，于是
      // `| 动过布局 | 额外跑 \`_w/_tool/_ui_health.mjs\` …（原 _probe/ 已删除）|`
      // 这种一行里既有活命令又有删除说明的，**活命令被一起放过了**（实测 9 行）。
      // 改成：只对**不存在**的引用使用豁免 —— 存在的不需要豁免，
      // 于是覆盖面一点没少，而豁免只作用在它该作用的地方。
      if (existsSync(join(ROOT, ref))) continue;

      // 豁免范围：只看**引用附近**（前 20 / 后 50 字符），不是整行。
      // 整行豁免会漏掉「一行里既有活命令又有删除说明」的情况 ——
      // 实测 AGENTS.md 的验收表里就有这种行（「…跑 `_ui_health.mjs`…（原 `_probe/` 已删除）」），
      // 注入一个错误路径进去，整行豁免版照样报 ✓。
      // 而「去向表」那类行，`已删` 就紧跟在引用后面十几字，所以窗口够用。
      const win = line.slice(Math.max(0, m.index - 20), m.index + ref.length + 50);
      if (CHANGELOG_ROW.test(line) || ABOUT_DELETION.test(win)) {
        skipped.deletion++;
        continue;
      }
      missing.push({ file: rel, line: idx + 1, ref });
    }
  });
}

const skipTotal = Object.values(skipped).reduce((a, b) => a + b, 0);
console.log(
  `扫描 ${files.length} 份文档，检查 ${checked} 处路径引用 —— 存在 ${checked - skipTotal - missing.length}、` +
    `豁免的已删引用 ${skipped.deletion}、通配 ${skipped.wildcard}/删除线 ${skipped.strike}/git 参数 ${skipped.gitSpan}`,
);

if (missing.length === 0) {
  console.log("✓ 文档里引用的脚本与文件都存在");
  process.exit(0);
}

console.log(`\n✗ ${missing.length} 处引用指向不存在的文件：`);
for (const m of missing) {
  console.log(`    ${m.file}:${m.line}  →  ${m.ref}`);
}
console.log(`
  三种改法，按情况选：
    1. 路径漏了层级（如少了 \`_tool/\`）→ 补全，这是最常见的
    2. 文件已被取代 → 改成现在该跑的那条，并在原处写一句「原 XXX 已删」
    3. 确实已删且只需要留档 → 用 ~~删除线~~ 包住（规则会放过它）
  不要为了让这条绿而删掉历史说明 —— 那条说明是给下一个人看的。`);
process.exit(1);
