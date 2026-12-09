#!/usr/bin/env node
/**
 * 骨架屏预算台账（C2）：**每一个「无分页参数的全库级 GET」都必须被分类过。**
 *
 * ## 它要防的是什么
 *
 * `docs/骨架屏收益实测.md` §八 把指标定成「数据量敏感页 100%」，
 * 判据是「199 篇 vs 20000 篇」的响应耗时倍数 ≥10。
 * 但那一节写完就**只有文档，没有任何脚本**。后果很具体：
 *
 * > 有人新增一个 `/library/documents/by-year`（全库聚合、不带 limit），
 * > 上线后用户数据一多就慢，**没有人会想起"它该被试一下"** ——
 * > 因为它不在任何清单里。
 *
 * 这个项目对这类事的结论写在 `check-all.bat` 开头：
 * **不在默认路径的检查等于没有检查。**
 *
 * ## 为什么判据是「无分页参数的 GET」而不是「响应 schema 是数组」
 *
 * 试过按 `response_model` 判，**不可靠**：本项目的列表接口有一半返回
 * 具名的响应包（`ExperimentListResponse` / `GlobalSearchResponse` / `TopicPlanHistory`），
 * 名字里没有 `Page`/`List`，脚本认不出来 —— 实测按 schema 判得到 0 条。
 *
 * 而「有没有 `limit`/`offset`」是**可判定的行为差异**：
 * 有分页 → 返回行数有上限，耗时基本与总量无关；
 * 无分页 → 可能一次拉全库，这类才需要问「会不会随数据量变慢」。
 *
 * 只看**全库级**（路径里没有 `{param}`）：带路径参数的接口天然被单个父对象限住，
 * `GET /papers/{id}/sections` 再多论文也只返回这一篇的章节。48 → 35 条，
 * 台账才是人写得完的规模。
 *
 * ## 四种分类（每一条都必须写 `reason`）
 *
 * | 类别 | 含义 | 额外必填 |
 * |---|---|---|
 * | `bounded` | 返回行数有硬上限或与数据量无关（配置、常量、单父级） | `reason` |
 * | `scoped` | 按登录用户 / 单课题返回，量级与总库无关（写清"谁的"） | `reason` |
 * | `sensitive` | **已实测**随数据量增长（倍数 ≥10），**且需要骨架** | `ratio` + `page` + `marker` |
 * | `exempt` | 已实测敏感，**但判定不需要骨架** | `ratio` + `reason`（说明为什么不需要） |
 *
 * `sensitive` 的 `marker` 是页面文件里必须出现的**骨架标记**
 * （`TableSkeleton` / `PageShell` 的 `loading`）。脚本会真去页面里找 ——
 * 这就是「② 对没有骨架的列表页给出告警」的可执行版本：
 * 不是对所有页面喊一遍，而是**只对已判定敏感的页面**要求骨架存在。
 *
 * `exempt` 为什么必须带 `ratio`：文档 §8.3 判定「全局搜索不需要骨架」
 * 的依据是**它 20000 篇时只有 108ms 且是弹层**，不是「看着不需要」。
 * 把倍数写进台账，下一个人才知道这个豁免是量过的。
 *
 * ## 用法
 *
 * ```bash
 * npm run verify:skeleton            # 校验；未分类/僵尸/缺骨架都失败
 * npm run verify:skeleton -- --init  # 把当前未分类的接口补进台账（reason 留空，仍需人填）
 * npm run verify:skeleton -- --report # 打印台账全貌
 * ```
 *
 * 退出码：0 通过 / 1 有违规 / 2 脚本自身失效
 */

import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const FRONTEND = join(HERE, "..");
const ROOT = join(FRONTEND, "..");
const SRC = join(FRONTEND, "src");
const LEDGER = join(HERE, "skeleton-budget.json");

const INIT = process.argv.includes("--init");
const REPORT = process.argv.includes("--report");

const PY =
  process.env.SCIA_PYTHON || "D:/WEIA/venvs/scia-backend/Scripts/python.exe";

/** 只要这些参数里有一个，就认为「返回行数有上限」。 */
const PAGING_PARAMS = ["limit", "offset", "page", "page_size", "skip", "take", "cursor"];

const VALID_KINDS = ["bounded", "scoped", "sensitive", "exempt"];

/** 从后端取「无分页参数的全库级 GET」清单。 */
function collectEndpoints() {
  const script = `
import json
from app.main import app

PAGING = set(${JSON.stringify(PAGING_PARAMS)})
out = []
for path, ops in app.openapi()["paths"].items():
    for method, op in ops.items():
        if method != "get":
            continue
        q = {p["name"] for p in op.get("parameters", []) if p.get("in") == "query"}
        if q & PAGING:
            continue
        rel = path[len("/api/v1"):] if path.startswith("/api/v1") else path
        if "{" in rel:
            continue
        out.append({"path": rel})
print(json.dumps(sorted(x["path"] for x in out)))
`;
  const r = spawnSync(PY, ["-c", script], {
    cwd: join(ROOT, "backend"),
    encoding: "utf8",
    env: { ...process.env, CODEBUDDY_SAFE_DELETE_ENABLED: "0" },
    maxBuffer: 32 * 1024 * 1024,
    timeout: 180 * 1000,
  });
  const line = `${r.stdout || ""}`.trim().split("\n").filter((x) => x.startsWith("[")).pop();
  if (!line) {
    throw new Error(
      `取端点清单失败（退出码 ${r.status}）。stderr 末尾：\n` +
        String(r.stderr || "").slice(-600),
    );
  }
  return JSON.parse(line);
}

function readLedger() {
  if (!existsSync(LEDGER)) return { endpoints: {} };
  const raw = JSON.parse(readFileSync(LEDGER, "utf8"));
  if (!raw || typeof raw !== "object" || typeof raw.endpoints !== "object") {
    throw new Error(`${LEDGER} 结构不对：需要 { "endpoints": { "<path>": {...} } }`);
  }
  return raw;
}

function main() {
  let actual;
  try {
    actual = collectEndpoints();
  } catch (e) {
    console.log(`✗ ${e.message}`);
    process.exit(2);
  }

  let ledger;
  try {
    ledger = readLedger();
  } catch (e) {
    console.log(`✗ ${e.message}`);
    process.exit(2);
  }

  const known = ledger.endpoints;

  // ---- --init：把当前未分类的补进去（只有 path + 空 reason，分类仍要人填）
  if (INIT) {
    let added = 0;
    for (const path of actual) {
      if (!known[path]) {
        known[path] = { kind: "", reason: "" };
        added += 1;
      }
    }
    writeFileSync(LEDGER, `${JSON.stringify(ledger, null, 2)}\n`, "utf8");
    console.log(`✓ 已把 ${added} 条新接口补进台账（kind / reason 仍为空，需要人填）`);
    console.log("  填法见本脚本头部注释：bounded / scoped / sensitive");
    return;
  }

  if (REPORT) {
    const rows = actual.map((p) => [p, known[p]?.kind ?? "（缺失）", known[p]?.reason ?? ""]);
    console.log("接口".padEnd(42) + "分类".padStart(11) + "  理由");
    console.log("-".repeat(100));
    for (const [p, k, why] of rows) console.log(p.padEnd(42) + k.padStart(11) + `  ${why}`);
    console.log("");
  }

  const fails = [];
  const warns = [];

  // ---- ① 每个现存接口都要在台账里且分类合法
  for (const path of actual) {
    const entry = known[path];
    if (!entry) {
      fails.push(`未分类：GET ${path} —— 新接口没进台账`);
      continue;
    }
    if (!VALID_KINDS.includes(entry.kind)) {
      fails.push(`分类非法：GET ${path} 的 kind=${JSON.stringify(entry.kind)}`);
      continue;
    }
    if (!entry.reason || entry.reason.trim().length < 4) {
      fails.push(`缺理由：GET ${path}（${entry.kind}）没有写 reason`);
    }
    if (entry.kind === "sensitive") {
      if (!entry.ratio) fails.push(`sensitive 缺实测倍数：GET ${path}`);
      if (!entry.page) fails.push(`sensitive 缺页面：GET ${path}`);
      if (!entry.marker) fails.push(`sensitive 缺骨架标记：GET ${path}`);
    }
    if (entry.kind === "exempt" && !entry.ratio) {
      // 豁免必须有实测依据：文档 §8.3 判「全局搜索不需要骨架」用的是「108ms + 弹层无位移」，
      // 不是"看起来不用"。没有倍数的豁免就是拍脑袋。
      fails.push(`exempt 缺实测倍数：GET ${path} —— 豁免也要有量过的依据`);
    }
  }

  // ---- ② 僵尸条目：台账里有、后端已没有
  for (const path of Object.keys(known)) {
    if (!actual.includes(path)) {
      fails.push(`僵尸条目：台账里的 GET ${path} 在后端已不存在`);
    }
  }

  // ---- ③ sensitive 的页面必须真的能找到骨架标记
  for (const [path, entry] of Object.entries(known)) {
    if (entry.kind !== "sensitive" || !entry.page || !entry.marker) continue;
    const file = join(SRC, entry.page);
    if (!existsSync(file)) {
      fails.push(`sensitive 的页面文件不存在：${entry.page}（来自 GET ${path}）`);
      continue;
    }
    const source = readFileSync(file, "utf8");
    if (!source.includes(entry.marker)) {
      fails.push(
        `sensitive 页面里找不到骨架标记「${entry.marker}」：${entry.page}（GET ${path}）`,
      );
    }
  }

  // ---- ④ 只告警：sensitive 集合与文档里那节是否对得上（文档写 2 项）
  const hot = Object.values(known).filter(
    (e) => e.kind === "sensitive" || e.kind === "exempt",
  ).length;
  if (hot === 0) {
    warns.push(
      "台账里 0 条 sensitive/exempt —— 文档 §八 已实测出 2 项（文献库 / 全局搜索），不该是 0",
    );
  }

  if (fails.length > 0) {
    console.log(`✗ ${fails.length} 项不通过：`);
    for (const f of fails) console.log(`    ${f}`);
    console.log(
      "\n  新接口怎么判：\n" +
        "    ① 会不会随用户数据变多而变慢？\n" +
        "       会 → 做一次 199 / 20000 两档实测，倍数 ≥10 记 sensitive（填 ratio/page/marker）\n" +
        "       不会 → 记 bounded（有硬上限）或 scoped（按用户/单课题）\n" +
        "    ② 判据是**倍数**，不是「看起来会不会慢」（文档 §8.2 的边界说明）\n",
    );
    process.exit(1);
  }

  for (const w of warns) console.log(`⚠ ${w}`);

  const byKind = {};
  for (const e of Object.values(known)) byKind[e.kind] = (byKind[e.kind] ?? 0) + 1;
  const spread = Object.entries(byKind)
    .map(([k, n]) => `${k} ${n}`)
    .join(" / ");
  console.log(
    `✓ 骨架预算台账一致：${actual.length} 个全库级 GET 全部已分类（${spread}），` +
      `sensitive 页面的骨架标记都在`,
  );
}

main();
