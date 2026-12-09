#!/usr/bin/env node
/**
 * 文案校验（A6）：**「帮你写论文」这类话不许再出现，且每个生成页必须说清自己读了什么。**
 *
 * ## 为什么这条要有脚本
 *
 * 问卷（n=12）里最尖锐的一处矛盾：
 *
 * | 选项 | 占比 | 17 项排名 |
 * |---|---:|---|
 * | 帮你找可做的研究方向 | 58.3% | 第 2 |
 * | 帮你写论文初稿 | 25.0% | 倒数第三 |
 *
 * 同时「写正文卡住」66.7%。**他们想要的是被帮"想清楚"，不是被"代写"。**
 *
 * 这件事的特点：**写错不会有任何报错**。测试全绿、页面正常渲染、
 * 只是卖点说反了 —— 和这个项目里「做了但接不上」是同一类缺陷：
 * 代码成立，用户读到的意思不成立。
 *
 * 所以用两条机械判据守着：
 *
 * 1. **禁词**：承诺"产出成品"的表述一律失败（口径见 `BANNED_COPY` 注释）。
 *    注意区分：「生成这一章」是诚实的一段动作；「一键生成论文」是承诺一件成品。
 * 2. **依据**：凡用了 `<MaterialBasis>` 的页，`kind` 必须在表里；
 *    表里的 key 必须有页面在用（否则是僵尸文案，改了半天没人看）；
 *    以及 `EXPECTED` 里的每个生成页都必须真的挂上了这句话。
 *
 * ## 用法
 *
 * ```bash
 * npm run verify:copy
 * npm run verify:copy -- --list   # 列出禁词与当前挂载情况
 * ```
 *
 * 退出码：0 通过 / 1 有违规 / 2 脚本自身失效（模板被改了，解析不出来）
 */

import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const FRONTEND = join(HERE, "..");
const SRC = join(FRONTEND, "src");
const ROOT = join(FRONTEND, "..");

const BASIS_FILE = join(SRC, "constants", "materialBasis.ts");
const COMPONENT_FILE = join(SRC, "components", "MaterialBasis.vue");

const LIST = process.argv.includes("--list");

/**
 * 必须挂「内容取自…」的生成页。
 *
 * 这张表**是判据，不是文档**：页面改名/合并时这里会红，逼着人来改一行。
 * 不这么做的话，半年后没人记得「新加一个生成功能要同时说明依据」。
 */
const EXPECTED = [
  { file: "views/ReviewView.vue", kind: "review", what: "综述生成" },
  { file: "views/PaperView.vue", kind: "paper", what: "论文章节生成" },
  { file: "views/IdeaView.vue", kind: "idea", what: "研究方案生成" },
  { file: "views/AchievementView.vue", kind: "script", what: "组会讲解稿生成" },
  { file: "views/BriefView.vue", kind: "brief", what: "文献简报生成" },
];

/**
 * `/topics` 为什么不在表里
 *
 * 它已经有一条**常驻、不可关闭**的 `el-alert`（`DEFAULT_DISCLAIMER`），
 * 说的是同一件事。同一页并排两条免责，净效果是两条都不被读。
 */

// ---------------------------------------------------------------- 源码读取

/** 递归收集 `.vue` / `.ts`（跳过 `.d.ts` 与测试夹具目录）。 */
function collectFiles(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      collectFiles(full, out);
    } else if (/\.(vue|ts)$/.test(name) && !name.endsWith(".d.ts")) {
      out.push(full);
    }
  }
  return out;
}

/**
 * 去掉注释，**保留字符串内容**。
 *
 * ## 为什么不能简单地按行删 `//`
 *
 * 这个项目里大量字符串带 URL（`"https://api.crossref.org/…"`）。
 * 按行切 `//` 会把 URL 之后的内容一起吃掉 —— 如果禁词恰好跟在同一行，
 * 就会**静默漏掉**，而这个脚本存在的意义就是"不漏"。
 *
 * 所以按字符走一遍，进到引号里就复制到配对引号为止（处理 `\"` 转义）。
 * 模板字符串的 `${}` 里如果嵌了带 `//` 的字符串会误判，
 * 但代价只是多扫一段注释 —— 偏向"多报"而不是"漏报"。
 */
function stripComments(source) {
  let out = "";
  let i = 0;
  const n = source.length;
  while (i < n) {
    const c = source[i];
    const d = source[i + 1];
    if (c === '"' || c === "'" || c === "`") {
      const quote = c;
      out += c;
      i += 1;
      while (i < n) {
        out += source[i];
        if (source[i] === "\\") {
          out += source[i + 1] ?? "";
          i += 2;
          continue;
        }
        if (source[i] === quote) {
          i += 1;
          break;
        }
        i += 1;
      }
      continue;
    }
    if (c === "/" && d === "/") {
      while (i < n && source[i] !== "\n") i += 1;
      continue;
    }
    if (c === "/" && d === "*") {
      // 块注释里的换行要**留下来**：不然下面报的行号会往上漂，
      // 实测插 3 行注释后报 56 而实际在 62 —— 行号错位比不报更难用。
      i += 2;
      let newlines = 0;
      while (i < n && !(source[i] === "*" && source[i + 1] === "/")) {
        if (source[i] === "\n") newlines += 1;
        i += 1;
      }
      i += 2;
      out += "\n".repeat(newlines);
      continue;
    }
    out += c;
    i += 1;
  }
  return out;
}

/** `.vue` 里先去掉 HTML 注释，再按 JS 规则去注释。HTML 注释同样保留换行（行号要对得上）。 */
function cleanSource(source) {
  const noHtml = source.replace(/<!--[\s\S]*?-->/g, (m) => m.replace(/[^\n]/g, " "));
  return stripComments(noHtml);
}

// ---------------------------------------------------------------- 解析判据

function parseBanned(source) {
  const m = source.match(/export const BANNED_COPY\s*=\s*\[([\s\S]*?)\]\s*as const/);
  if (!m) {
    throw new Error(
      `在 ${BASIS_FILE} 里找不到 export const BANNED_COPY = [...] as const —— ` +
        `如果改名了，这个脚本要跟着改`,
    );
  }
  const words = [...m[1].matchAll(/"([^"]+)"/g)].map((x) => x[1]);
  if (words.length === 0) {
    throw new Error("BANNED_COPY 解析出 0 条 —— 解析逻辑失效，不是禁词表为空");
  }
  return words;
}

function parseBasisKeys(source) {
  const m = source.match(
    /export const MATERIAL_BASIS\s*:\s*Record<MaterialBasisKey,\s*MaterialBasisDef>\s*=\s*\{([\s\S]*?)\n\};/,
  );
  if (!m) {
    throw new Error(`在 ${BASIS_FILE} 里找不到 MATERIAL_BASIS 表 —— 模板变了，改脚本`);
  }
  const keys = [...m[1].matchAll(/^ {2}([a-z_]+)\s*:\s*\{/gm)].map((x) => x[1]);
  if (keys.length === 0) {
    throw new Error("MATERIAL_BASIS 解析出 0 个 key —— 解析逻辑失效");
  }
  return keys;
}

function parseBasisUnion(source) {
  const m = source.match(/export type MaterialBasisKey\s*=([\s\S]*?);/);
  if (!m) {
    throw new Error(`在 ${BASIS_FILE} 里找不到 MaterialBasisKey 联合类型`);
  }
  return [...m[1].matchAll(/"([^"]+)"/g)].map((x) => x[1]);
}

// ---------------------------------------------------------------- 主流程

function main() {
  let banned;
  let tableKeys;
  let unionKeys;
  try {
    const basisSource = readFileSync(BASIS_FILE, "utf8");
    banned = parseBanned(basisSource);
    tableKeys = parseBasisKeys(basisSource);
    unionKeys = parseBasisUnion(basisSource);
    readFileSync(COMPONENT_FILE, "utf8");
  } catch (error) {
    console.log(`✗ ${error.message}`);
    process.exit(2);
  }

  const files = collectFiles(SRC).map((path) => ({
    path,
    rel: relative(ROOT, path).replace(/\\/g, "/"),
    clean: cleanSource(readFileSync(path, "utf8")),
  }));

  let failed = false;

  // ---- ① 禁词扫描。禁词表自身所在的文件不算（它必须逐字列出这些词）
  const hits = [];
  for (const f of files) {
    if (f.path === BASIS_FILE) continue;
    for (const word of banned) {
      let from = 0;
      while (true) {
        const at = f.clean.indexOf(word, from);
        if (at < 0) break;
        const line = f.clean.slice(0, at).split("\n").length;
        hits.push({ file: f.rel, line, word });
        from = at + word.length;
      }
    }
  }

  if (hits.length > 0) {
    console.log(`✗ 出现 ${hits.length} 处「承诺替用户产出成品」的表述：`);
    for (const h of hits) console.log(`    ${h.file}:${h.line}  「${h.word}」`);
    console.log(
      "\n  为什么不允许：问卷里「帮你写论文初稿」25.0%（17 项倒数第三），\n" +
        "  「帮你找可做的研究方向」58.3%（第 2）。写错不会报错，只会让卖点说反。\n" +
        "  改法：说清它做的是**一段动作**（「生成这一章」「按引用池起稿」），\n" +
        "  而不是**一件成品**（「一键生成论文」）。\n",
    );
    failed = true;
  }

  // ---- ② 联合类型 = 表里的 key（两份手抄，必须比对）
  const missingInTable = unionKeys.filter((k) => !tableKeys.includes(k));
  const missingInUnion = tableKeys.filter((k) => !unionKeys.includes(k));
  if (missingInTable.length > 0 || missingInUnion.length > 0) {
    console.log("✗ MaterialBasisKey 与 MATERIAL_BASIS 表不一致：");
    for (const k of missingInTable) console.log(`    类型里有、表里没有：${k}`);
    for (const k of missingInUnion) console.log(`    表里有、类型里没有：${k}`);
    failed = true;
  }

  // ---- ③ 实际挂载情况
  const usage = new Map();
  for (const f of files) {
    for (const m of f.clean.matchAll(/<MaterialBasis[^>]*\bkind="([a-z_]+)"/g)) {
      const key = m[1];
      if (!usage.has(key)) usage.set(key, []);
      usage.get(key).push(f.rel);
    }
  }

  for (const [key, where] of usage) {
    if (!tableKeys.includes(key)) {
      console.log(`✗ <MaterialBasis kind="${key}"> 在 ${BASIS_FILE} 里没有定义`);
      console.log(`    用到它的：${where.join(", ")}`);
      failed = true;
    }
  }

  const zombies = tableKeys.filter((k) => !usage.has(k));
  if (zombies.length > 0) {
    console.log(`✗ ${zombies.length} 个 key 没有任何页面在用（写了没人看的文案）：`);
    for (const k of zombies) console.log(`    ${k}`);
    console.log(`  改法：要么挂到对应页，要么从 ${BASIS_FILE} 删掉。\n`);
    failed = true;
  }

  // ---- ④ 该挂的页必须挂上
  for (const item of EXPECTED) {
    const used = usage.get(item.kind) ?? [];
    const target = `frontend/src/${item.file}`;
    if (!used.includes(target)) {
      console.log(
        `✗ ${item.file}（${item.what}）没有挂 <MaterialBasis kind="${item.kind}">`,
      );
      console.log(
        "    这一页会生成内容，但没说清内容取自哪里 —— 用户只能猜它是不是替你写的。\n",
      );
      failed = true;
    }
  }

  if (LIST) {
    console.log(`禁词（${banned.length} 条）：`);
    for (const w of banned) console.log(`  ${w}`);
    console.log(`\n依据表（${tableKeys.length} 个 key）：`);
    for (const k of tableKeys) {
      const where = usage.get(k) ?? [];
      console.log(`  ${k.padEnd(8)} → ${where.length > 0 ? where.join(", ") : "（未挂载）"}`);
    }
    console.log("");
  }

  if (failed) process.exit(1);

  const pages = [...usage.values()].reduce((n, arr) => n + arr.length, 0);
  console.log(
    `✓ 文案口径一致：禁词 0 处，依据说明挂在 ${pages} 处` +
      `（${tableKeys.length} 个 key 全部有页面在用）`,
  );
}

main();
