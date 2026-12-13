#!/usr/bin/env node
/**
 * 规模数字校验（D1）：AGENTS.md 里那些「手抄的数字」与实际比对。
 *
 * ## 为什么需要它（2026-12-09 实测数据）
 *
 * 写这个脚本之前先手工核了一遍规模表 **9 个数，3 个已经过期**：
 *
 * | 项 | 文档写的 | 实际 |
 * |---|---:|---:|
 * | 后端 API 路径 / 操作 | 246 / 303 | **248 / 305** |
 * | 前端 `src/` 文件 | 240 | **241** |
 * | `docs/` 份数 | 29 | **31** |
 *
 * 前两个是 A2 加接口时漏改的（`GET /reviews/extraction/targets` +
 * `POST /extraction/append`），第三个是当天新增两份文档没回头改。
 * **没有一个是"写错"，全是"改完忘了同步"** —— 这正是脚本该管的事。
 *
 * 文档里那句「这套数字每次新增页面 / 接口 / 迁移都要改」已经存在很久了，
 * 它靠的是人记得。这个项目对"靠人记得"的结论是：
 * **不在默认路径的检查等于没有检查**（见 check-all.bat 开头）。
 *
 * ## 与 `verify:baseline` 的分工
 *
 * - `verify:baseline`：测试**用例数**（要跑 pytest/vitest 才拿得到）
 * - `verify:numbers`（本脚本）：**规模与存量**（数文件、读 openapi、查库）
 *
 * 两者都写 AGENTS.md，但管的是不同段落，不会互相覆盖。
 *
 * ## 取数口径（写死在这里，改口径要同时改这份注释）
 *
 * | 项 | 口径 | 实现 |
 * |---|---|---|
 * | 后端 API | `app.openapi()['paths']` 的路径数 / 操作数 | python 导入 app 打印 JSON |
 * | `src/` 文件 | `*.ts` / `*.vue` / `*.css`，**不含 `.d.ts`** | 文件系统 |
 * | 页面 | `views/*.vue` 与 `views/admin/*.vue` 分开数 | 文件系统 |
 * | 路由 | `router/index.ts` 里 `^\s+path: "` 的行数 | 正则 |
 * | `api/v1` 模块 | `app/api/v1/*.py`（**含** `__init__.py`） | 文件系统 |
 * | 迁移 | `alembic/versions/*.py` + `alembic_version` 表里的 head | 文件系统 + 库 |
 * | 演示库 | 9 张表的行数（口径见 `DEMO_TABLES`） | sqlite 只读 |
 * | `docs/` | `docs/*.md`（**不含子目录**） | 文件系统 |
 *
 * ## 用法
 *
 * ```bash
 * npm run verify:numbers
 * npm run verify:numbers -- --update   # 把实测值写回 AGENTS.md
 * ```
 *
 * 退出码：0 一致 / 1 有漂移 / 2 脚本自身失效（模板匹配不到、python 取数失败）
 */

import { spawnSync } from "node:child_process";
import { readFileSync, writeFileSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..", "..");
const AGENTS = join(ROOT, "AGENTS.md");
const API_DOC = join(ROOT, "docs", "api.md");
const PITS = join(ROOT, "docs", "坑清单.md");
const BACKEND = join(ROOT, "backend");
const FRONTEND_SRC = join(ROOT, "frontend", "src");

const UPDATE = process.argv.includes("--update");

const PY =
  process.env.SCIA_PYTHON || "D:/WEIA/venvs/scia-backend/Scripts/python.exe";

/**
 * 演示库口径。「2 实验方案 / 51 选题方案 / 2 方向 / 5 实验」四个词在
 * 文档里用的是中文简称，对应表名不直观，写死在这里免得下次猜：
 * 「方向」= `research_projects`（课题），「实验」= `experiment_records`。
 */
const DEMO_TABLES = [
  ["documents", "文献"],
  ["document_chunks", "分块"],
  ["graph_entities", "实体"],
  ["graph_relations", "关系"],
  ["experiment_plans", "实验方案"],
  ["topic_plans", "选题方案"],
  ["research_projects", "方向"],
  ["experiment_records", "实验"],
  ["users", "用户"],
];

/**
 * 递归数文件（`src/` 是三层目录，第一版只数了顶层，报出「2 个文件」——
 * 而那两个是 `App.vue` 和 `main.ts`，差点把 240 改成 2 写进文档）。
 *
 * `views/` 与 `views/admin/` 用的是**不递归**版本：页数是按目录口径定的，
 * 递归会把 `views/admin/` 的 3 个页重复算进 `views`。
 */
function countFiles(dir, exts, { exclude = null, recursive = false } = {}) {
  let n = 0;
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) {
      if (recursive) n += countFiles(join(dir, entry.name), exts, { exclude, recursive });
      continue;
    }
    const name = entry.name;
    if (!exts.some((e) => name.endsWith(e))) continue;
    if (exclude && name.endsWith(exclude)) continue;
    n += 1;
  }
  return n;
}

/**
 * 一次 python 调用取全部「后端侧」数字。
 *
 * 为什么不直接打 8000 端口的 openapi.json：那样**要求后端在跑**，
 * 而这条检查应该能在 CI / 提交前跑。导入 `app.main` 拿同一份 spec，
 * 代价是 3–6 秒，比"只有起了服务才能查"划算。
 */
function probeBackend() {
  const script = `
import json, sqlite3, sys
from app.main import app

spec = app.openapi()
paths = spec.get("paths", {})
METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
ops = sum(1 for v in paths.values() for m in v if m in METHODS)

con = sqlite3.connect("file:../data/scia_demo.sqlite3?mode=ro", uri=True)
cur = con.cursor()
counts = {}
for name in ${JSON.stringify(DEMO_TABLES.map((x) => x[0]))}:
    try:
        counts[name] = cur.execute("select count(*) from " + name).fetchone()[0]
    except Exception as exc:
        counts[name] = None
head = None
try:
    head = cur.execute("select version_num from alembic_version").fetchone()[0]
except Exception:
    pass

print(json.dumps({"paths": len(paths), "ops": ops, "counts": counts, "head": head}))
`;
  const r = spawnSync(PY, ["-c", script], {
    cwd: BACKEND,
    encoding: "utf8",
    env: { ...process.env, CODEBUDDY_SAFE_DELETE_ENABLED: "0" },
    maxBuffer: 32 * 1024 * 1024,
    timeout: 180 * 1000,
  });
  const out = `${r.stdout || ""}`;
  const line = out.trim().split("\n").filter((x) => x.startsWith("{")).pop();
  if (!line) {
    throw new Error(
      `python 取数失败（退出码 ${r.status}）。stderr 末尾：\n` +
        String(r.stderr || "").slice(-500),
    );
  }
  return JSON.parse(line);
}

/** 迁移 head 的完整名（`0046_graph_build_sources`），用于核对文档里那一串。 */
function headSlug(head) {
  const files = readdirSync(join(BACKEND, "alembic", "versions"));
  const hit = files.find((n) => n.includes(`_${head}_`));
  if (!hit) return null;
  const m = hit.match(new RegExp(`_(${head}_[a-z0-9_]+)\\.py$`));
  return m ? m[1] : null;
}

/** 所有要核对的「位置 + 正确内容」。每一项都是某个文档里的一整段串。 */
function patternsOf(a) {
  return [
    {
      name: "规模表·后端 API",
      file: AGENTS,
      re: /\| 后端 API \| \*\*\d+ 条路径 \/ \d+ 个操作\*\*（`app\.openapi\(\)\['paths'\]` 实测） \|/g,
      to: `| 后端 API | **${a.paths} 条路径 / ${a.ops} 个操作**（\`app.openapi()['paths']\` 实测） |`,
    },
    {
      name: "规模表·前端 src 文件",
      file: AGENTS,
      re: /\| 前端 `src\/` 文件（ts\/vue\/css） \| \*\*\d+\*\* \|/g,
      to: `| 前端 \`src/\` 文件（ts/vue/css） | **${a.srcFiles}** |`,
    },
    {
      name: "规模表·页面数",
      file: AGENTS,
      re: /\| 页面 `views\/\*\.vue` \| \*\*\d+\*\* \+ `views\/admin\/` \d+ = \*\*\d+\*\* \|/g,
      to: `| 页面 \`views/*.vue\` | **${a.views}** + \`views/admin/\` ${a.adminViews} = **${a.views + a.adminViews}** |`,
    },
    {
      name: "规模表·前端路由",
      file: AGENTS,
      re: /\| 前端路由 \| \*\*\d+\*\* 条 \|/g,
      to: `| 前端路由 | **${a.routes}** 条 |`,
    },
    {
      name: "规模表·api/v1 模块",
      file: AGENTS,
      re: /\| 后端 `app\/api\/v1\/` 路由模块 \| \*\*\d+\*\* \|/g,
      to: `| 后端 \`app/api/v1/\` 路由模块 | **${a.apiModules}** |`,
    },
    {
      name: "规模表·迁移数 + head 名",
      file: AGENTS,
      re: /\| Alembic 迁移 \| \*\*\d+\*\*（head `[0-9a-z_]+`） \|/g,
      to: `| Alembic 迁移 | **${a.migrations}**（head \`${a.headSlug}\`） |`,
    },
    // 目录树那一行也写着迁移数与 head（`**47 个迁移（head `0047_script_sources`）**`）。
    // 2026-12-10 复验发现：这一行**从 46 一直落后到 47 没人改**，因为上面那条正则
    // 只匹配「表格行」（有开头的 `|`），树形图行（以 `│` 开头）漏检 ——
    // 脚本还自报「全 13 处一致」，实际是 14 处、漏了这处。
    // 教训同 `docs/坑清单.md` §5.19：扫描脚本必须断言「真扫到了东西」，且每处格式都要有自己的正则。
    {
      name: "目录树·迁移数 + head 名",
      file: AGENTS,
      re: /├── alembic\/versions\/ {2}\*\*\d+ 个迁移（head `[0-9a-z_]+`）\*\*/g,
      to: `├── alembic/versions/  **${a.migrations} 个迁移（head \`${a.headSlug}\`）**`,
    },
    {
      name: "目录树·演示库存量",
      file: AGENTS,
      re: /演示库（\*\*\d+ 篇文献 \/ \d+ 分块 \/ \d+ 实体 \/ \d+ 关系 \/ \d+ 实验方案 \/ \d+ 选题方案 \/ \d+ 方向 \/ \d+ 实验 \/ \d+ 用户 \/ 迁移 \d+\*\*）/g,
      to:
        `演示库（**${a.counts.documents} 篇文献 / ${a.counts.document_chunks} 分块 / ` +
        `${a.counts.graph_entities} 实体 / ${a.counts.graph_relations} 关系 / ` +
        `${a.counts.experiment_plans} 实验方案 / ${a.counts.topic_plans} 选题方案 / ` +
        `${a.counts.research_projects} 方向 / ${a.counts.experiment_records} 实验 / ` +
        `${a.counts.users} 用户 / 迁移 ${a.head}**）`,
    },
    {
      name: "目录树·docs 份数",
      file: AGENTS,
      re: /├── docs\/ {18}\*\*\d+ 份 md\*\*/g,
      to: `├── docs/                  **${a.docsMd} 份 md**`,
    },
    // `docs/api.md` 也写了同一组数字。**不加这一条，它就是下一个"只有它会过期"的地方** ——
    // 2026-12-09 实测：AGENTS 已改成 248/305，api.md 还写着 246/303（2026-12-08 的旧快照）。
    {
      name: "api.md·全量清单总量",
      file: API_DOC,
      re: /`app\.openapi\(\)\['paths'\]` 共 \*\*\d+ 条路径 \/ \d+ 个操作\*\*/g,
      to: `\`app.openapi()['paths']\` 共 **${a.paths} 条路径 / ${a.ops} 个操作**`,
    },
    // 关于 `verify-routes.mjs` 的路径数：原本是**两条**正则（一处写「后端 258 路径 / 318 操作」，
    // 一处写「后端 258 路径」）。2026-12-12 收尾时发现文档里只剩**一处**提及
    // （`frontend/scripts/verify-routes.mjs`（后端 258 路径 vs 前端调用…），
    // 另一处早已在某次改写中变成同样句式 —— 于是那条正则在文档里**永远匹配不上**，
    // 每次跑都报「模板失效」。
    //
    // 留着它比删掉更危险：一个永远红的检查会让人习惯性忽略这个脚本的所有报警。
    // 所以合并成一条，覆盖现存写法。**若将来文档里再出现第二种写法，脚本会因这一条
    // 匹配到 0 处而报「模板失效」** —— 那正是它该报的时候。
    {
      name: "verify-routes 的路径数",
      file: AGENTS,
      re: /`frontend\/scripts\/verify-routes\.mjs`（后端 \d+ 路径 vs 前端调用的机械比对/g,
      to: `\`frontend/scripts/verify-routes.mjs\`（后端 ${a.paths} 路径 vs 前端调用的机械比对`,
    },
    // 第 5、6 处：环境排查表与文档索引里各有一处。
    // 这两处是加完前四条之后**全仓 grep "246"** 才捞出来的 ——
    // 说明「有几个地方写了这个数」本身没人知道，只能靠扫。
    // 判据：活文档必须改；`docs/B8后审计_*.md` 这类"历史快照"保留当时值（那里写了日期）。
    {
      name: "环境排查表·openapi 的路径数",
      // 这一行在坑清单 §5.25 的表里（§5 搬家时跟着走了，见文件头的 PITS 说明）
      file: PITS,
      re: /`curl \/api\/v1\/openapi\.json`（\d+ 条路径 \/ \d+ 操作）/g,
      to: `\`curl /api/v1/openapi.json\`（${a.paths} 条路径 / ${a.ops} 操作）`,
    },
    {
      name: "文档索引·api.md 的数字",
      file: AGENTS,
      re: /查接口路径与参数（\*\*\d+ 路径 \/ \d+ 操作\*\*，以文末全量清单为准）/g,
      to: `查接口路径与参数（**${a.paths} 路径 / ${a.ops} 操作**，以文末全量清单为准）`,
    },
  ];
}

/** 文档里实际写了什么（用于「现在 / 应为」对照表）。 */
function readRecorded(source) {
  const num = (re) => {
    const m = source.match(re);
    return m ? Number(m[1]) : null;
  };
  return {
    paths: num(/后端 API \| \*\*(\d+) 条路径/),
    ops: num(/后端 API \| \*\*\d+ 条路径 \/ (\d+) 个操作/),
    srcFiles: num(/前端 `src\/` 文件（ts\/vue\/css） \| \*\*(\d+)\*\*/),
    views: num(/页面 `views\/\*\.vue` \| \*\*(\d+)\*\*/),
    adminViews: num(/`views\/admin\/` (\d+) =/),
    routes: num(/前端路由 \| \*\*(\d+)\*\* 条/),
    apiModules: num(/路由模块 \| \*\*(\d+)\*\*/),
    migrations: num(/Alembic 迁移 \| \*\*(\d+)\*\*/),
    docsMd: num(/docs\/ {18}\*\*(\d+) 份 md\*\*/),
  };
}

function main() {
  const source = readFileSync(AGENTS, "utf8");

  let backend;
  try {
    backend = probeBackend();
  } catch (e) {
    console.log(`✗ ${e.message}`);
    process.exit(2);
  }

  const slug = headSlug(backend.head);
  if (!slug) {
    console.log(
      `✗ 库里 head 是 ${backend.head}，但 alembic/versions 里找不到对应文件 —— ` +
        `迁移命名规则变了？`,
    );
    process.exit(2);
  }

  const actual = {
    ...backend,
    headSlug: slug,
    srcFiles: countFiles(FRONTEND_SRC, [".ts", ".vue", ".css"], {
      exclude: ".d.ts",
      recursive: true,
    }),
    views: countFiles(join(FRONTEND_SRC, "views"), [".vue"]),
    adminViews: countFiles(join(FRONTEND_SRC, "views", "admin"), [".vue"]),
    routes: (readFileSync(join(FRONTEND_SRC, "router", "index.ts"), "utf8").match(
      /^\s+path: "/gm,
    ) || []).length,
    apiModules: readdirSync(join(BACKEND, "app", "api", "v1")).filter((n) =>
      n.endsWith(".py"),
    ).length,
    docsMd: readdirSync(join(ROOT, "docs")).filter((n) => n.endsWith(".md")).length,
    migrations: readdirSync(join(BACKEND, "alembic", "versions")).filter((n) =>
      n.endsWith(".py"),
    ).length,
  };

  // 演示库某张表读不到 → 是 schema 变了，不是数字问题
  const badTable = DEMO_TABLES.map(([t]) => t).filter(
    (t) => actual.counts[t] === null || actual.counts[t] === undefined,
  );
  if (badTable.length > 0) {
    console.log(`✗ 演示库里读不到这些表：${badTable.join(", ")} —— 表改名了？脚本口径要跟着改`);
    process.exit(2);
  }

  const recorded = readRecorded(source);
  const patterns = patternsOf(actual);

  // ---- 对照表：按「文档值 vs 实际值」逐项列，跟 verify-baseline 一个样子
  const rows = [
    ["API 路径", recorded.paths, actual.paths],
    ["API 操作", recorded.ops, actual.ops],
    ["src 文件", recorded.srcFiles, actual.srcFiles],
    ["页面 views", recorded.views, actual.views],
    ["页面 admin", recorded.adminViews, actual.adminViews],
    ["路由", recorded.routes, actual.routes],
    ["api/v1 模块", recorded.apiModules, actual.apiModules],
    ["迁移", recorded.migrations, actual.migrations],
    ["docs md", recorded.docsMd, actual.docsMd],
  ];
  console.log("项              文档记录    实际    判定");
  console.log("-".repeat(48));
  for (const [name, rec, act] of rows) {
    const judge = rec === act ? "✓" : rec === null ? "?" : "✗";
    console.log(
      `${name.padEnd(14)}${String(rec ?? "—").padStart(8)}${String(act).padStart(8)}    ${judge}`,
    );
  }
  console.log("");

  // ---- 逐处比对整段串（能覆盖演示库那 9 个数与格式，比逐数比对更严）
  // 每个 pattern 自带 `file`：AGENTS.md 与 docs/api.md 各查各的，
  // 写回时也按文件分组 —— 否则就会出现"改了 AGENTS、漏了 api.md"的那种过期。
  const docText = new Map();
  const missing = [];
  const drifts = [];
  for (const p of patterns) {
    if (!docText.has(p.file)) docText.set(p.file, readFileSync(p.file, "utf8"));
    const text = docText.get(p.file);
    const found = text.match(p.re) || [];
    if (found.length === 0) {
      missing.push(`${p.name}（${p.file.split(/[\\/]/).pop()}）`);
      continue;
    }
    const wrong = found.filter((x) => x !== p.to);
    if (wrong.length > 0) {
      drifts.push({ name: p.name, found: wrong, want: p.to, file: p.file });
    }
  }

  if (missing.length > 0) {
    console.log(`✗ ${missing.length} 处模板失效（文档结构变了，不是数字问题）：`);
    for (const m of missing) console.log(`    ${m}`);
    console.log("\n先修模板，再谈数字。本次未改动任何内容。");
    process.exit(2);
  }

  if (drifts.length === 0) {
    const byDoc = new Map();
    for (const p of patterns) {
      const k = p.file.split(/[\\/]/).pop();
      byDoc.set(k, (byDoc.get(k) ?? 0) + 1);
    }
    const spread = [...byDoc].map(([k, n]) => `${k} ${n} 处`).join(" + ");
    console.log(
      `✓ 全 ${patterns.length} 处规模数字一致（${spread}，含演示库 9 项与迁移 head 名）`,
    );
    return;
  }

  console.log(`✗ ${drifts.length} 处数字过时：`);
  for (const d of drifts) {
    console.log(`    ${d.name}`);
    console.log(`      现在: ${String(d.found[0]).slice(0, 110)}`);
    console.log(`      应为: ${String(d.want).slice(0, 110)}`);
  }
  console.log("");

  if (!UPDATE) {
    console.log("  这些都是「改完忘了同步」，不是写错。跑 `--update` 写回，");
    console.log("  然后 git diff 确认只动了数字。");
    process.exit(1);
  }

  // 按文件分组写回：同一份文档里多条 pattern 依次替换
  const byFile = new Map();
  for (const p of patterns) {
    if (!byFile.has(p.file)) byFile.set(p.file, []);
    byFile.get(p.file).push(p);
  }
  for (const [file, list] of byFile) {
    let next = docText.get(file);
    for (const p of list) next = next.replace(p.re, p.to);
    writeFileSync(file, next, "utf8");
  }
  console.log(`✓ 已把 ${patterns.length} 处写回 ${byFile.size} 份文档`);
  console.log("  建议 git diff 确认只动了数字。");
}

main();
