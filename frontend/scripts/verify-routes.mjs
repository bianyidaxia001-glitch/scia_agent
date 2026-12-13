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
  // ---- 机构生命周期三件（M3-3，2026-12-13）----
  //
  // 这三条**是真的没接前端**，不是"看不见"。写在这里是为了让检查恢复成
  // 能报警的状态：常红的检查等于没有检查（真出现下一个「做了但接不上」时，
  // 没法把它和这三条区分开）。
  //
  // ⚠️ **这不是「不需要做」** —— `docs/已知限制.md` §2.8 明确记着：
  // 「机构管理只有接口，没有前端页面；多机构真上线前要补」。
  // 触发条件：第二所学校真要接入时，补一个 `admin/organizations` 页，
  // 或按运维脚本走（`backend/scripts/` 里已能导出与删除）。
  [
    "/api/v1/admin/organizations",
    "超管机构列表。**已知未接**：没有前端页面（`已知限制.md` §2.8）。" +
      "多机构真上线前要补管理页，届时删掉本条。当前用 curl 或运维脚本调用。",
  ],
  [
    "/api/v1/admin/organizations/{org_id}/export",
    "机构数据导出（一所学校退出时拿走全部业务数据）。同上：已知未接，" +
      "接口可用、无前端入口。补页时删掉本条。",
  ],
  [
    "/api/v1/admin/organizations/{org_id}/purge",
    "机构删除（需逐字抄写机构名确认，先自动备份再删）。同上：已知未接。" +
      "**这个尤其不能误判成「做了」** —— 它是不可逆操作，真上线前必须有页面 + 二次确认 + 权限校验。",
  ],
]);

/**
 * 组件里**直接写绝对路径**的调用点：已人工确认接过，静态分析认不出来。
 *
 * ## 与 EXEMPT 的区别
 *
 * `EXEMPT` 是「故意不接」；这张表是「接了，但写法让脚本看不见」。
 * 混成一张表会让 EXEMPT 的语义变脏 —— 以后分不清「没做」和「做了看不见」。
 *
 * ## 为什么这些写法脚本认不出
 *
 * 三种：① 绝对路径字面量直接传给 `http.post`（不经 api 层）；
 * ② 端点放在常量表里、按 key 取（`http.post(ENDPOINTS[type])`）；
 * ③ 表格类组件里 `http.get("/xxx")` 内联。
 *
 * 这三类都**不是**「组件里出现过这个字符串」那么弱 —— 每一条都指到了
 * 具体的调用行，改代码时能核。新增条目必须带文件名与行号。
 */
const CONFIRMED_IN_COMPONENT = new Map([
  [
    "/api/v1/achievements/ppt/inspect",
    "views/AchievementView.vue:840 —— http.post(\"/achievements/ppt/inspect\")（PPT 结构检查）",
  ],
  [
    "/api/v1/achievements/ppt/revise",
    "views/AchievementView.vue:894 —— http.post(\"/achievements/ppt/revise\")（PPT 局部修改）",
  ],
  [
    "/api/v1/pdf_export/export-word",
    "components/DocProcessPanel.vue:293 —— http.post(\"/pdf_export/export-word\")（PDF 转 Word）",
  ],
  [
    "/api/v1/translate/text",
    "components/DocProcessPanel.vue:259 —— http.post(ENDPOINTS[type]) 的查表值",
  ],
  [
    "/api/v1/translate/summary",
    "components/DocProcessPanel.vue:259 —— 同上（summary 分支）",
  ],
  [
    "/api/v1/translate/keywords",
    "components/DocProcessPanel.vue:259 —— 同上（keywords 分支）",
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

    /*
     * 本文件里所有「值为绝对路径的常量」，按名字建表。
     *
     * ## 为什么不再只认 `BASE`
     *
     * 原来只抓 `const BASE = "..."`。但 api 层的路径前缀不止一个名字：
     * `library.ts` 有 `LIBRARY` / `PROJECTS` / `SAVED_BASE`，`notes.ts` 有
     * `DOCS` / `NOTES`，`qa.ts` 有 `STREAM_BASE`。
     *
     * 于是 `${LIBRARY}/export/dossier` 这种**已经接好**的路径，脚本展开不出来，
     * 被判成「可能未接」——每次 check-all 都要人工确认一遍同样的 7 条，
     * 确认多了就变成不看直接放过，脚本等于失效。
     *
     * 只收「值以 `/` 开头」的常量：`const TIMEOUT = 30000` 这类不会误入。
     * 每个文件独立建表，避免跨文件覆盖（多个文件都有 `BASE`，值不同）。
     */
    const consts = new Map();
    for (const cm of text.matchAll(
      /const\s+([A-Za-z_$][\w$]*)\s*=\s*["'`](\/[^"'`]*)["'`]/g,
    )) {
      consts.set(cm[1], normalizeClient(cm[2]));
    }
    const base = consts.get("BASE") ?? "";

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
    for (const hit of text.matchAll(/\$\{([A-Za-z_$][\w$]*)\}([^`"'?]*)/g)) {
      const prefix = consts.get(hit[1]);
      if (prefix === undefined) {
        continue;
      }
      const seg = normalizeClient(hit[2]);
      expanded.add(seg === "" ? prefix : normalizeClient(`${prefix}/${seg}`));
    }
    // 绝对路径字面量（不走常量的），同样允许中间带 ${}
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

/**
 * 判断一条后端路径是否被前端「接过」。
 *
 * ## 为什么必须限制段数差（2026-12-08 收紧）
 *
 * 原实现是无条件的三向前缀匹配：
 *
 * ```js
 * body === candidate || body.startsWith(candidate + "/") || candidate.startsWith(body + "/")
 * ```
 *
 * 只要前端出现过裸的 BASE 常量（`achievements`），该模块下**所有**路径都命中
 * `body.startsWith("achievements/")`，于是整块免检。
 * 实测就漏了 `/achievements/ppt/options`：后端从 12-08 起就有这个端点、
 * docstring 明写「给前端下拉用」，而前端从没有过调用方 —— 脚本报 0 未接。
 *
 * 收紧后：段数差 1 的前缀仍算「接过」（前端可能用变量拼了后半段，
 * 静态展开不出来），**段数差 ≥2 一律不算** —— 那不是接了口子，只是共享前缀。
 *
 * ## 为什么保留「段数差 1」
 *
 * 前端有 `${BASE}/${id}` 这种写法的展开可能失败（变量在别的表达式里），
 * 完全禁掉前缀会把真调用报成未接。差 1 是「少一段路径参数」的典型形态；
 * 差 2 以上属于不同资源，靠前缀相等放行是把盲区又开回来。
 */
function matches(candidate, body) {
  if (body === candidate) {
    return true;
  }
  const candSegs = candidate.split("/").filter(Boolean);
  const bodySegs = body.split("/").filter(Boolean);
  const diff = bodySegs.length - candSegs.length;
  if (Math.abs(diff) !== 1) {
    return false;
  }
  return diff > 0 ? body.startsWith(`${candidate}/`) : candidate.startsWith(`${body}/`);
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
  const confirmed = [];

  for (const path of paths) {
    if (EXEMPT.has(path)) {
      exempted.push(path);
      continue;
    }
    if (CONFIRMED_IN_COMPONENT.has(path)) {
      confirmed.push(path);
      continue;
    }
    const body = staticSegments(path);
    if (body === "") {
      continue;
    }

    const matchedInApi = [...apiPaths].some((candidate) => matches(candidate, body));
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
  console.log(`已知例外 ${exempted.length} 个（故意不接，白名单里写了理由）`);
  console.log(`组件内直调 ${confirmed.length} 个（已人工确认，见 CONFIRMED_IN_COMPONENT）`);
  console.log("");

  if (LIST) {
    console.log("— 确定未接 —");
    for (const p of definitely) console.log(`  ${p}`);
    console.log("\n— 可能未接（组件里出现过，需人工确认）—");
    for (const p of maybe) console.log(`  ${p}`);
    console.log("\n— 组件内直调（已确认）—");
    for (const p of confirmed) console.log(`  ${p}\n      ${CONFIRMED_IN_COMPONENT.get(p)}`);
    console.log("\n— 已知例外（故意不接）—");
    for (const p of exempted) console.log(`  ${p}`);
    console.log("");
  }

  if (definitely.length === 0 && maybe.length === 0) {
    console.log(`✓ 所有后端路由都有前端调用方（另 ${confirmed.length} 个组件内直调、${exempted.length} 个故意不接）`);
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
