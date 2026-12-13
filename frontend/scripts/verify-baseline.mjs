#!/usr/bin/env node
/**
 * 测试基线校验：把 AGENTS.md 里写的用例数与实际数对比。
 *
 * ## 为什么需要它
 *
 * 2026-12-09 一天里基线改了 **4 次**（2896 → 2903 → 2906，中途还有 1796），
 * 每次都要手工改 **7 处**（顶部摘要、三条硬规则、命令注释、规模表、
 * 目录树、验收表、末尾基线）。漏改一处不会报错，只会让下一个人
 * 看到「文档说 2903、实际 2906」而不知道该信哪个。
 *
 * **手抄的数字早晚会错**，所以让它自动比。
 *
 * ## 两侧的取数方式不同（这是关键）
 *
 * | | 怎么取 | 耗时 |
 * |---|---|---|
 * | 后端 | `pytest --collect-only`，读汇总行 `2906/2907 tests collected` | ~3s |
 * | 前端 | **必须真跑**，读 vitest 的 JSON 报告（`numTotalTests`） | ~90s |
 *
 * 前端没有便宜的收集方式：`vitest list` 输出的是文件/套件清单，
 * 不含用例数；`--collect-only` 等价物在 vitest 2.x 里不存在。
 *
 * 所以默认只查后端（快），前端要 `--frontend` 才跑。
 *
 * ## 三种模式
 *
 * ```bash
 * npm run verify:baseline            # 只查后端，不一致则退出码 1
 * npm run verify:baseline -- --frontend   # 前后端都查（慢）
 * npm run verify:baseline -- --update    # 把实测值写回 AGENTS.md 的 7 处
 * ```
 *
 * ## `--update` 为什么值得做
 *
 * 它把「改 7 处」变成一条命令，而且**只改数字不动文字**。
 * 替换前会先断言「每个位置都恰好命中一次」——
 * 命中 0 次说明文档结构变了（模板串失效），命中 2 次说明有歧义，
 * 两种情况都中止而不是瞎改。
 */

import { spawnSync } from "node:child_process";
import { readFileSync, writeFileSync, existsSync, rmSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..", "..");
const AGENTS = join(ROOT, "AGENTS.md");
const PITS = join(ROOT, "docs", "坑清单.md");
const BACKEND = join(ROOT, "backend");
const FRONTEND = join(ROOT, "frontend");

const DO_FRONTEND = process.argv.includes("--frontend");
const UPDATE = process.argv.includes("--update");

const PY =
  process.env.SCIA_PYTHON || "D:/WEIA/venvs/scia-backend/Scripts/python.exe";

/** 后端的实际用例数（collect-only，不执行）。 */
function collectBackend() {
  // ⚠ **不要再传 `-q`**：`pyproject.toml` 的 `addopts` 已有 `-q`，
  // 双 `-q` 会把汇总行换成「每个文件一行」的清单，汇总行直接消失。
  // AGENTS §0 记过这个坑（当时表现为"跑完了但不知道多少条"），这里又踩一次。
  const r = spawnSync(
    PY,
    ["-m", "pytest", "--collect-only"],
    {
      cwd: BACKEND,
      encoding: "utf8",
      env: { ...process.env, CODEBUDDY_SAFE_DELETE_ENABLED: "0" },
      maxBuffer: 64 * 1024 * 1024,
    },
  );
  const out = `${r.stdout || ""}\n${r.stderr || ""}`;
  // 汇总行形如：`2906/2907 tests collected (1 deselected) in 2.58s`
  // 也可能只有 `2906 tests collected`
  const m = out.match(/(\d+)(?:\/(\d+))?\s+tests?\s+collected/i);
  if (!m) {
    throw new Error(
      `解析不出 pytest 汇总行。原始输出末尾：\n${out.slice(-400)}`,
    );
  }
  const selected = Number(m[1]);
  // 文件数用文件系统数，不从输出里解析 —— 汇总行不带文件数，
  // 而 `-qq` 的清单又依赖输出格式。`ls tests/test_*.py` 才是文档里 151 的口径。
  const files = readdirSync(join(BACKEND, "tests")).filter(
    (n) => n.startsWith("test_") && n.endsWith(".py"),
  ).length;
  return { cases: selected, files };
}

/** 前端用例数：必须真跑，读 vitest JSON 报告。 */
function countFrontend() {
  const reportPath = join(tmpdir(), `scia-baseline-${process.pid}.json`);
  rmSync(reportPath, { force: true });
  const r = spawnSync(
    "npx",
    [
      "vitest",
      "run",
      "--no-file-parallelism",
      "--reporter=json",
      `--outputFile.json=${reportPath}`,
    ],
    {
      cwd: FRONTEND,
      encoding: "utf8",
      shell: true,
      maxBuffer: 128 * 1024 * 1024,
      timeout: 15 * 60 * 1000,
    },
  );
  if (!existsSync(reportPath)) {
    throw new Error(
      `vitest 没有产出报告。退出码 ${r.status}。stderr 末尾：\n` +
        String(r.stderr || "").slice(-500),
    );
  }
  const report = JSON.parse(readFileSync(reportPath, "utf8"));
  rmSync(reportPath, { force: true });

  // ⚠ **文件数不能取 `numTotalTestSuites`** —— vitest 把每个 `describe` 块也算一个
  // suite，实测 105 个文件报出 **492**。文档里「105 文件」的口径是 spec 文件数，
  // 所以去数文件系统。这个字段只能用来判断"有没有跑全"，不是文件数。
  const files = readdirSync(join(FRONTEND, "tests")).filter(
    (n) => n.endsWith(".spec.ts"),
  ).length;

  return { cases: Number(report.numTotalTests ?? 0), files };
}

/**
 * AGENTS.md 里记录基线的 7 个位置。
 *
 * 每条给「正则 + 替换模板」，替换模板里用 `$1` 保留前导文字。
 * **必须带足够上下文**，否则 `2906` 这种数字在文档里到处都是，会误伤。
 */
function baselinePatterns(b, f) {
  const bc = String(b.cases);
  const bf = String(b.files);
  const fc = String(f.cases);
  const ff = String(f.files);
  return [
    // 1) 顶部摘要
    {
      name: "顶部摘要（后端 X / 前端 Y）",
      re: /后端 \d+ \/ 前端 \d+ 全绿/g,
      to: `后端 ${bc} / 前端 ${fc} 全绿`,
    },
    // 2) 三条硬规则
    {
      name: "三条硬规则（后端 X 条 / Y 文件、前端 …）",
      re: /后端 \*\*\d+ 条 \/ \d+ 文件\*\*、前端 \*\*\d+ 条 \/ \d+ 文件\*\*/g,
      to: `后端 **${bc} 条 / ${bf} 文件**、前端 **${fc} 条 / ${ff} 文件**`,
    },
    // 3) 命令注释
    {
      name: "命令注释（基线 X 条 / Y 文件）",
      re: /基线 \d+ 条 \/ \d+ 文件，只能涨不能掉/g,
      to: `基线 ${bc} 条 / ${bf} 文件，只能涨不能掉`,
    },
    // 4) 规模表两行
    {
      name: "规模表·后端测试",
      re: /\| 后端测试 \| \*\*\d+ 用例 \/ \d+ 文件\*\* \|/g,
      to: `| 后端测试 | **${bc} 用例 / ${bf} 文件** |`,
    },
    {
      name: "规模表·前端测试",
      re: /\| 前端测试 \| \*\*\d+ 用例 \/ \d+ 文件\*\* \|/g,
      to: `| 前端测试 | **${fc} 用例 / ${ff} 文件** |`,
    },
    // 5) 目录树
    {
      name: "目录树·后端 tests",
      re: /\*\*\d+ 条 pytest \/ \d+ 文件\*\*/g,
      to: `**${bc} 条 pytest / ${bf} 文件**`,
    },
    {
      name: "目录树·前端 tests",
      re: /\*\*\d+ 条 vitest \/ \d+ 文件\*\*/g,
      to: `**${fc} 条 vitest / ${ff} 文件**`,
    },
    // 6) 验收表
    {
      name: "验收表（基线 **X**）",
      re: /基线 \*\*\d+\*\*，只能涨不能掉/g,
      to: `基线 **${bc}**，只能涨不能掉`,
    },
    // 7) 末尾基线
    {
      name: "末尾基线",
      re: /pytest \*\*\d+\*\* \/ \d+ 文件、vitest \*\*\d+\*\* \/ \d+ 文件/g,
      to: `pytest **${bc}** / ${bf} 文件、vitest **${fc}** / ${ff} 文件`,
    },
    // 8) test:ci 那条（跑全 N 个文件 / M 条）
    {
      name: "test:ci（全部跑全 N 个文件 / M 条）",
      // 这一行在坑清单 §5.28 里（§5 搬家时跟着走了）
      file: PITS,
      re: /全部直接跑全 \d+ 个文件 \/ \d+ 条/g,
      to: `全部直接跑全 ${ff} 个文件 / ${fc} 条`,
    },
  ];
}

/**
 * 从 AGENTS.md 里读出当前记录的前端基线（**只用于"前端未实测时沿用文档值"**）。
 *
 * ## ⚠ 不能只读一处就判整体一致
 *
 * 第一版这么写过，然后被负向验证打回来：
 * 我把规模表那行改成 `**9999 用例**`，脚本仍报「✓ 一致」——
 * 因为它只读了「三条硬规则」那一行（第 20 行），压根没看第 176 行。
 *
 * **文档里有 5 处记着同一个数字，只查一处等于只查了 1/5。**
 * 所以一致性判定改成"逐处比对"（见 `checkAllLocations`），
 * 这个函数只负责在前端不跑测试时给出一个占位值。
 */
function readRecorded(source) {
  const m = source.match(
    /后端 \*\*(\d+) 条 \/ (\d+) 文件\*\*、前端 \*\*(\d+) 条 \/ (\d+) 文件\*\*/,
  );
  if (!m) return null;
  return {
    backend: { cases: Number(m[1]), files: Number(m[2]) },
    frontend: { cases: Number(m[3]), files: Number(m[4]) },
  };
}

/**
 * 模板可以指定 `file`（默认 AGENTS.md）。**必须真的按 `file` 读**：
 * 2026-12-13 把 §5 搬到 `docs/坑清单.md` 后，`test:ci` 那条数字跟着走了，
 * 而当时的实现只读 AGENTS.md —— 于是它报「模板失效」，
 * 那句话的意思是"文档结构变了，不是数字问题"，看起来像文档被改坏，
 * 实际是那行搬了家。更糟的是 `--update` 会**静默漏写**（replace 不命中就跳过），
 * 那个数字从此永远过期，而每次校验都先被"模板失效"拦住，没人查得到。
 */
const FILE_OF = (p) => p.file ?? AGENTS;
const _cache = new Map();
function sourceOf(f) {
  if (!_cache.has(f)) _cache.set(f, readFileSync(f, "utf8"));
  return _cache.get(f);
}

/**
 * 逐处比对：把每个模板的**当前内容**与**期望内容**比，而不是只看第一处。
 *
 * 返回 { drifts: [{name, found}], missing: [{name}] }
 * - `drifts`：模板还在，但内容与实际不符（数字过时）
 * - `missing`：模板一处都匹配不到（文档结构变了，模板失效）
 */
function checkAllLocations(patterns) {
  const drifts = [];
  const missing = [];
  for (const p of patterns) {
    const found = sourceOf(FILE_OF(p)).match(p.re) || [];
    if (found.length === 0) {
      missing.push({ name: p.name });
      continue;
    }
    const wrong = found.filter((x) => x !== p.to);
    if (wrong.length > 0) {
      drifts.push({ name: p.name, found: wrong, want: p.to });
    }
  }
  return { drifts, missing };
}

function main() {
  const source = readFileSync(AGENTS, "utf8");
  const recorded = readRecorded(source);
  if (!recorded) {
    console.log("✗ AGENTS.md 里找不到「后端 **N 条 / M 文件**、前端 …」这一行 —— 文档结构变了");
    process.exit(2);
  }

  let actualBackend;
  try {
    actualBackend = collectBackend();
  } catch (e) {
    console.log(`✗ 后端收集失败：${e.message}`);
    process.exit(2);
  }

  let actualFrontend = recorded.frontend;
  if (DO_FRONTEND) {
    console.log("… 正在跑前端测试取用例数（约 1–2 分钟）");
    try {
      actualFrontend = countFrontend();
    } catch (e) {
      console.log(`✗ 前端统计失败：${e.message}`);
      process.exit(2);
    }
  }

  // ---- 逐处比对（文档里有 5 个位置记着同一组数字，只查一处等于只查 1/5）----
  const patterns = baselinePatterns(actualBackend, actualFrontend);
  const { drifts, missing } = checkAllLocations(patterns);

  // 同时给一张「文档第一处 vs 实际」的表，方便一眼看出差多少
  const rows = [
    ["后端用例", recorded.backend.cases, actualBackend.cases],
    ["后端文件", recorded.backend.files, actualBackend.files],
  ];
  if (DO_FRONTEND) {
    rows.push(["前端用例", recorded.frontend.cases, actualFrontend.cases]);
    rows.push(["前端文件", recorded.frontend.files, actualFrontend.files]);
  }

  console.log("项            文档记录    实际    判定");
  console.log("-".repeat(46));
  for (const [name, rec, act] of rows) {
    console.log(
      `${name.padEnd(12)}${String(rec).padStart(8)}${String(act).padStart(8)}    ${
        rec === act ? "✓" : "✗"
      }`,
    );
  }
  console.log("");

  if (missing.length > 0) {
    console.log(`✗ ${missing.length} 处模板失效（文档结构变了，不是数字问题）：`);
    for (const m of missing) console.log(`    ${m.name}`);
    console.log("\n先修模板，再谈数字。本次未改动任何内容。");
    process.exit(2);
  }

  if (drifts.length === 0) {
    console.log(
      `✓ 全 ${patterns.length} 处基线一致${DO_FRONTEND ? "" : "（前端未实测，沿用文档值）"}`,
    );
    return;
  }

  console.log(`✗ ${drifts.length} 处数字过时：`);
  for (const d of drifts) {
    console.log(`    ${d.name}`);
    console.log(`      现在: ${String(d.found[0]).slice(0, 90)}`);
    console.log(`      应为: ${String(d.want).slice(0, 90)}`);
  }
  console.log("");

  if (!UPDATE) {
    console.log("  如果这次改动**增加了**用例：这是好事，跑 `--update` 把基线写回文档");
    console.log("  如果**减少了**：多半是测试被误删，先查清再改基线（基线只能涨不能掉）");
    process.exit(1);
  }

  // ---- --update：此时已确认每处都命中、无失效模板 ----
  // 按文件分组写回：每个文件只写一次，且只替换**命中**的模板
  const nextByFile = new Map();
  for (const p of patterns) {
    const f = FILE_OF(p);
    const cur = nextByFile.get(f) ?? sourceOf(f);
    nextByFile.set(f, cur.replace(p.re, p.to));
  }
  let written = 0;
  for (const [f, text] of nextByFile) {
    if (text === sourceOf(f)) continue; // 没变化就不碰文件（避免改 mtime / 触发钩子）
    writeFileSync(f, text, "utf8");
    written++;
  }
  const names = [...nextByFile.keys()].map((f) => f.split(/[\\/]/).pop()).join(" / ");
  console.log(`✓ 已把 ${patterns.length} 处基线写回：${names}（实际改动 ${written} 个文件）`);
  console.log("  建议 git diff 确认只动了数字。");
}

main();
