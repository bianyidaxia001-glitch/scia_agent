#!/usr/bin/env node
/**
 * 路由覆盖校验：后端有、前端没接的接口。
 *
 * ## 为什么需要它
 *
 * 这个项目的典型缺陷是「做了但接不上」：后端能力真实、测试齐全，
 * 前端没入口，编译和单测全过 —— 只有真点才会发现。
 *
 * 2026-12-02 实测：`document_notes` 表与完整 CRUD 存在了半个月，
 * 前端零调用，而阅读摘录一直存在浏览器 localStorage 里（换浏览器就丢）。
 * 同类问题还有：PDF 转 Word、图表提取、论文整篇预览，都是后来补的入口。
 *
 * 这类缺陷靠 review 抓不住（后端看起来完全正常），只能靠机械比对。
 *
 * ## 判据（三档，只有第一档算「确定未接」）
 *
 * 1. **确定未接**：后端有该路径，前端 `src/api/` 与 `src/components/` 里
 *    既没有常量拼接的痕迹，也没有完整字面量
 * 2. **可能未接**：只在前端 api 层找不到，但 components 里有（可能是直接调 http）
 * 3. **已知例外**：脚本内的白名单（运维端点、已废弃端点等）
 *
 * ## 为什么解析 BASE 常量是必须的
 *
 * 前端大量写成 `${BASE}/stats`，BASE 在文件顶部定义（`/library/documents`）。
 * 直接搜 `library/documents/stats` 会全部漏判 —— 第一版脚本就是这样，
 * 报了 81 个假阳性，而真实未接只有 4 个。
 *
 * ## 用法
 *
 * ```bash
 * # 需要后端在跑：脚本会拉 openapi.json
 * node frontend/scripts/verify-routes.mjs
 * node frontend/scripts/verify-routes.mjs --list     # 列出全部判定
 * node frontend/scripts/verify-routes.mjs --strict    # 把「可能未接」也当失败
 * ```
 */

import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const SRC = join(fileURLToPath(new URL(".", import.meta.url)), "..", "src");
const API_BASE = "http://127.0.0.1:8000/api/v1";

const LIST = process.argv.includes("--list");
const STRICT = process.argv.includes("--strict");

/**
 * 已知例外：后端有、前端**故意**不接。
 *
 * 每条都要写清理由 —— 否则这个白名单会变成「懒得修」的垃圾桶。
 */
const EXEMPT = new Map([
  ["/api/v1/ping", "健康探针，前端走 /health 而非 /api/v1/ping"],
  ["/api/v1/demo-samples", "演示样例端点，前端已无调用方（router 注释里记了原因）"],
  ["/api/v1/demo-samples/{sample_id}", "同上"],
  ["/api/v1/library/notes/from-message", "问答沉淀笔记，前端在问答页组件内拼接调用"],
  ["/api/v1/admin/mentor/students/{student_id}", "导师看学生详情：前端只用列表接口，详情未做页面"],
  [
    "/api/v1/domain/expand",
    "检索扩词的 HTTP 出口。真正的消费方是 services/query_expansion.py 里的**内部直调**" +
      "（kg_expand.expand_terms），同进程内不必绕 HTTP；这个端点是给外部/调试用的。",
  ],
]);

/** 递归收集某个目录下所有 .ts / .vue，拼成一个大字符串用于字面量匹配。 */
function collect(dir, exts = [".ts", ".vue"]) {
  const out = [];
  const walk = (current) => {
    for (const name of readdirSync(current)) {
      const full = join(current, name);
      if (statSync(full).isDirectory()) {
        walk(full);
      } else if (exts.some((ext) => name.endsWith(ext))) {
        out.push(full);
      }
    }
  };
  walk(dir);
  return out;
}

/** 从 api 层抽出 `${BASE}/xxx` 展开后的完整路径片段。 */
function expandApiPaths(files) {
  const expanded = new Set();
  for (const file of files) {
    const text = readFileSync(file, "utf-8");
    // 只在本文件内找 BASE，避免跨文件覆盖（多个文件都定义 BASE，值不同）
    const m = text.match(/const\s+BASE\s*=\s*["'`]([^"'`]+)["'`]/);
    const base = m ? normalizeClient(m[1]) : "";

    /*
     * 展开 `${BASE}/documents/${documentId}/chunks` 这类写法。
     *
     * ## 正则为什么要放宽到「任意非引号字符」
     *
     * 第一版写 `[^`"'?\s]*`，想把查询串与空白排除掉。但它同时排掉了 `$` 以外的
     * 一些组合，遇到 `${BASE}/x/${id}/y` 会在中间断掉，只展开出 `/x/`，
     * 于是 `/mentor/attachments/${attachmentId}`、`/qa/citations/${chunkId}/context`
     * 这类**已经接好的**接口被报成未接（一次 6 个假阳性）。
     *
     * 现在只排除引号与 `?`（查询串起点），空白不算终点 ——
     * 模板字符串里本来就不会有裸空白。
     */
    for (const hit of text.matchAll(/\$\{BASE\}([^`"'?]*)/g)) {
      const seg = normalizeClient(hit[1]);
      expanded.add(seg === "" ? normalizeClient(base) : normalizeClient(`${base}/${seg}`));
    }
    // 绝对路径字面量（不走 BASE 的），同样允许中间带 ${}
    for (const hit of text.matchAll(/["'`](\/[a-z][^`"'?\s]{2,})["'`]/g)) {
      expanded.add(normalizeClient(hit[1]));
    }
  }
  return expanded;
}

/**
 * 把 openapi 路径转成可匹配的形态。
 *
 * ## 为什么参数段要留占位符，不能直接删掉
 *
 * 第一版把 `{document_id}` 整段过滤掉，于是
 *   `/rag/documents/{document_id}/chunks`  →  `rag/documents/chunks`
 * 而前端写的是 `${BASE}/documents/${documentId}/chunks`（路径参数**在中间**）。
 * 两者完全对不上，脚本于是把已经接好的接口报成「未接」——
 * 一次报了 7 个假阳性，其中 6 个是真实调用的。
 *
 * 现在参数段替换成 `:p`，前端那侧的 `${...}` 也归一成 `:p` 再比，
 * 位置信息就保住了。
 */
function staticSegments(path) {
  return path
    .split("/")
    .filter((s) => s !== "")
    .slice(2) // 去掉 api / v1
    .map((s) => (s.startsWith("{") ? ":p" : s))
    .join("/");
}

/** 把前端模板字符串里的 `${...}` 归一成 `:p`，与 staticSegments 同一口径。 */
function normalizeClient(candidate) {
  return candidate
    .replace(/\$\{[^}]*\}/g, ":p")
    .replace(/^\/|\/$/g, "");
}

async function main() {
  // 1) 拉 openapi
  let spec;
  try {
    const res = await fetch(`${API_BASE}/openapi.json`, {
      signal: AbortSignal.timeout(8000),
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    spec = await res.json();
  } catch (err) {
    console.error(`拉不到 ${API_BASE}/openapi.json —— 后端没在跑？`);
    console.error(`  ${err.message}`);
    console.error("\n先启动后端（双击 start-demo.bat），再跑这个脚本。");
    process.exit(2);
  }

  const paths = Object.keys(spec.paths ?? {}).sort();
  if (paths.length === 0) {
    console.error("openapi 里没有任何路径，检查后端是否正常");
    process.exit(2);
  }

  // 2) 收集前端痕迹
  const apiFiles = collect(join(SRC, "api"));
  const allFiles = collect(SRC);
  const apiPaths = expandApiPaths(apiFiles);
  // 全量文本：用于判断「组件里有没有直接写字面量」
  const allText = allFiles.map((f) => readFileSync(f, "utf-8")).join("\n");

  // 3) 判定
  const definitely = [];
  const maybe = [];
  const exempted = [];

  for (const path of paths) {
    if (EXEMPT.has(path)) {
      exempted.push(path);
      continue;
    }
    const body = staticSegments(path);
    if (body === "") {
      continue;
    }

    const matchedInApi = [...apiPaths].some((candidate) => {
      // 三向匹配：完全相等 / 前缀（路径参数后还有子路径）/ 被包含
      return (
        body === candidate ||
        body.startsWith(`${candidate}/`) ||
        candidate.startsWith(`${body}/`)
      );
    });
    if (matchedInApi) {
      continue;
    }

    // api 层没有，看组件里有没有直接出现静态片段
    if (allText.includes(body)) {
      maybe.push(path);
      continue;
    }
    definitely.push(path);
  }

  // 4) 输出
  console.log(`后端路由 ${paths.length} 个`);
  console.log(`前端 api 层识别出 ${apiPaths.size} 个路径片段`);
  console.log(`已知例外 ${exempted.length} 个（白名单里写了理由）`);
  console.log("");

  if (LIST) {
    console.log("— 确定未接 —");
    for (const p of definitely) console.log(`  ${p}`);
    console.log("\n— 可能未接（组件里出现过，需人工确认）—");
    for (const p of maybe) console.log(`  ${p}`);
    console.log("\n— 已知例外 —");
    for (const p of exempted) console.log(`  ${p}`);
    console.log("");
  }

  if (definitely.length === 0 && maybe.length === 0) {
    console.log("✓ 所有后端路由都有前端调用方");
    return;
  }
  if (definitely.length === 0) {
    console.log(`✓ 无确定未接；${maybe.length} 个需人工确认（加 --list 查看）`);
    if (STRICT && maybe.length > 0) {
      process.exit(1);
    }
    return;
  }

  console.log(`✗ 确定未接 ${definitely.length} 个：`);
  for (const p of definitely) console.log(`  · ${p}`);
  console.log(
    "\n如果是故意不接，在脚本的 EXEMPT 里加一行并写清理由；" +
      "如果是漏了入口，就是「做了但接不上」，补入口。",
  );
  process.exit(1);
}

void main();
