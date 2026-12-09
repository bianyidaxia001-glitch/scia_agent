#!/usr/bin/env node
/**
 * 枚举一致性校验：后端 `EntityType` ↔ 前端 `DomainEntityType`。
 *
 * ## 为什么需要它（2026-12-09 真实事故）
 *
 * B9 给通用本体加了 5 个实体类型（`research_object` / `data` / `finding` /
 * `metric` / `factor`）。后端建图写库用的是 `String(24)` 列，**写什么都能进**；
 * 而读接口 `GraphEntityPublic.entity_type` 是 `EntityType` 枚举校验。
 *
 * 前端 `DomainEntityType` 没同步 → 一篇医学文献入库后：
 *
 *     建图成功、库里有 209 个实体
 *     GET /graph/entities → 500
 *     pydantic ValidationError: entity_type
 *     Input should be 'material', ... [input_value='finding']
 *
 * **症状是「建图成功、图谱页白屏」，日志里只有一行 enum 校验错误。**
 * 单测全过，因为它们用的是材料/金融数据。
 *
 * 后端枚举与前端联合类型是**两份手抄**，没有编译期约束 —— 只能机械比对。
 *
 * ## 判据
 *
 * 双向比对，**任一方向缺失都算失败**：
 * - 后端有、前端没有 → 前端类型收窄，`row.entity_type` 在 TS 里报错或运行时白屏
 * - 前端有、后端没有 → 前端能发出去的非法值，后端 422/500
 *
 * ## 同时检查「类型标签映射」
 *
 * `DomainGraphTab.vue` 的 `ENTITY_TYPE_LABELS` 漏一个不会报错，
 * 只是界面显示英文 id（如 `research_object`）—— 看起来像"没翻译"，
 * 实际是漏配。所以也一并比对（缺标签只告警，不算失败）。
 *
 * ## 用法
 *
 * ```bash
 * npm run verify:enums
 * npm run verify:enums -- --list   # 列出两端全部类型
 * ```
 */

import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..", "..");

const BACKEND_FILE = join(ROOT, "backend", "app", "models", "domain.py");
const FRONTEND_FILE = join(ROOT, "frontend", "src", "types", "api.ts");
const LABELS_FILE = join(ROOT, "frontend", "src", "components", "domain", "DomainGraphTab.vue");

const LIST = process.argv.includes("--list");

/**
 * 从 Python `class EntityType(str, Enum)` 里抽成员值。
 *
 * ## 为什么不用正则逐行扫
 *
 * 成员行有行尾注释（`research_object = "research_object"  # 研究对象…`），
 * 第一版用精确字符串匹配替换时被这个坑过 —— **一处都没替换上，
 * 而负向验证显示"测试全绿"，差点判定成"测试没用"**。
 *
 * 所以这里用「先切出类体，再逐行按 `^名称 = "值"` 匹配」的方式，
 * 行尾注释天然不影响（正则只取引号内）。
 */
function parseBackendEnum(source) {
  const classMatch = source.match(
    /class\s+EntityType\s*\(\s*str\s*,\s*Enum\s*\)\s*:([\s\S]*?)(?=\nclass\s|\n@|\n###|$)/,
  );
  if (!classMatch) {
    throw new Error(
      `在 ${BACKEND_FILE} 里找不到 class EntityType(str, Enum) —— ` +
        `如果枚举改名了，这个脚本要跟着改`,
    );
  }
  const body = classMatch[1];
  const values = [];
  for (const line of body.split("\n")) {
    // 跳过空行、纯注释行、docstring 残留
    const m = line.match(/^\s{4}([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"([^"]*)"/);
    if (m) values.push(m[2]);
  }
  if (values.length === 0) {
    throw new Error("EntityType 类体解析出 0 个成员 —— 解析逻辑失效，不是枚举为空");
  }
  return values;
}

/** 从 TS `export type DomainEntityType = "a" | "b" | ...;` 抽字符串字面量。 */
function parseFrontendUnion(source) {
  const m = source.match(
    /export\s+type\s+DomainEntityType\s*=([\s\S]*?);\s*(?:export|$)/,
  );
  if (!m) {
    throw new Error(
      `在 ${FRONTEND_FILE} 里找不到 export type DomainEntityType —— ` +
        `如果类型改名了，这个脚本要跟着改`,
    );
  }
  const values = [];
  // 只认双引号/单引号字面量，注释里的词不会被当成成员
  for (const lit of m[1].matchAll(/"([^"]+)"|'([^']+)'/g)) {
    values.push(lit[1] ?? lit[2]);
  }
  if (values.length === 0) {
    throw new Error("DomainEntityType 解析出 0 个字面量 —— 解析逻辑失效");
  }
  return values;
}

/** 从 `ENTITY_TYPE_LABELS` 里抽已知的 key（用于"漏标签"告警）。 */
function parseLabels(source) {
  const m = source.match(/const\s+ENTITY_TYPE_LABELS[^=]*=\s*\{([\s\S]*?)\n\};/);
  if (!m) return null;
  const keys = [];
  for (const line of m[1].split("\n")) {
    const km = line.match(/^\s{2}([A-Za-z_][A-Za-z0-9_]*)\s*:\s*"/);
    if (km) keys.push(km[1]);
  }
  return keys;
}

function diff(a, b) {
  const setB = new Set(b);
  return a.filter((x) => !setB.has(x));
}

function main() {
  let backend, frontend, labels;
  try {
    backend = parseBackendEnum(readFileSync(BACKEND_FILE, "utf8"));
    frontend = parseFrontendUnion(readFileSync(FRONTEND_FILE, "utf8"));
    labels = parseLabels(readFileSync(LABELS_FILE, "utf8"));
  } catch (error) {
    console.log(`✗ ${error.message}`);
    process.exit(2);
  }

  // 重复值检查：同一端点里出现两次通常是复制粘贴残留
  const dupIn = (arr) => arr.filter((x, i) => arr.indexOf(x) !== i);
  const backendDup = [...new Set(dupIn(backend))];
  const frontendDup = [...new Set(dupIn(frontend))];

  if (LIST) {
    console.log(`后端 EntityType（${backend.length} 个）：`);
    console.log(`  ${backend.join(" ")}\n`);
    console.log(`前端 DomainEntityType（${frontend.length} 个）：`);
    console.log(`  ${frontend.join(" ")}\n`);
    if (labels) {
      console.log(`ENTITY_TYPE_LABELS（${labels.length} 个）：`);
      console.log(`  ${labels.join(" ")}\n`);
    }
  }

  const missingInFrontend = diff(backend, frontend);
  const missingInBackend = diff(frontend, backend);

  let failed = false;

  if (backendDup.length > 0) {
    console.log(`✗ 后端 EntityType 有重复成员值：${backendDup.join(", ")}`);
    failed = true;
  }
  if (frontendDup.length > 0) {
    console.log(`✗ 前端 DomainEntityType 有重复字面量：${frontendDup.join(", ")}`);
    failed = true;
  }

  if (missingInFrontend.length > 0) {
    console.log(`✗ 后端有、前端缺 ${missingInFrontend.length} 个：`);
    for (const v of missingInFrontend) console.log(`    ${v}`);
    console.log(
      `\n  后果：后端返回该类型时，前端 GraphEntity 类型收窄，` +
        `运行时会渲染成英文 id 或直接崩。\n` +
        `  加进 ${FRONTEND_FILE} 的 DomainEntityType。`,
    );
    failed = true;
  }

  if (missingInBackend.length > 0) {
    console.log(`✗ 前端有、后端缺 ${missingInBackend.length} 个：`);
    for (const v of missingInBackend) console.log(`    ${v}`);
    console.log(
      `\n  后果：前端能发出去的非法值，后端 422 或 500。\n` +
        `  从 ${FRONTEND_FILE} 删掉，或补进后端 EntityType。`,
    );
    failed = true;
  }

  // 标签缺失只告警：不影响功能，只影响可读性
  if (labels) {
    const noLabel = backend.filter((v) => !labels.includes(v));
    if (noLabel.length > 0) {
      console.log(
        `⚠ ${noLabel.length} 个类型没有中文标签（界面会显示英文 id）：` +
          `${noLabel.join(", ")}`,
      );
      console.log(`  补进 ${LABELS_FILE} 的 ENTITY_TYPE_LABELS。\n`);
    }
  }

  if (failed) process.exit(1);

  console.log(
    `✓ 枚举一致：后端 ${backend.length} 个 = 前端 ${frontend.length} 个` +
      (labels ? `，标签 ${labels.length} 个无缺失` : ""),
  );
}

main();
