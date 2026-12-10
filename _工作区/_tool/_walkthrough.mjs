/**
 * 全站走查（S5）—— 一次跑完所有页面，出结构化报告 + 截图。
 *
 * ## 为什么不是"逐页看截图"
 *
 * 26 页 × 2 档 = 52 张图。人眼在缩略图上分不出 4px 与 6px 圆角，
 * 但 `getComputedStyle` 与 `getBoundingClientRect` 是确定的。
 * 所以先让脚本把「能量化的问题」全找出来，人只看它标出来的地方。
 *
 * ## 探什么（都来自本次改造实际踩过的坑）
 *
 *   ① **整页溢出** —— 末元素 bottom 超出 main 的 clientHeight
 *   ② **卡片内部被裁** —— 卡片内 scrollHeight > clientHeight 且 overflow 非 auto
 *      （S3 踩过：workspace 卡片裁掉 11px，而 _layout-check 查不到卡片内部）
 *   ③ **墨黑残留** —— 还有 rgb(16,24,40) 当边框/底色的元素（应为 #c2ccd8 / #dde3ea）
 *   ④ **编号残留** —— 01/02/03 的 ::before content
 *   ⑤ **字体错配** —— 界面标题用了 Serif，或稿件正文用了 Sans
 *   ⑥ **颜色越界** —— 出现 v2 的暖色（#f7f7f4 / #fffefb / #e2e2dc / #b23a28）
 *   ⑦ **横向溢出** —— scrollWidth > clientWidth
 *
 * ## 用法
 *
 * ```bash
 * TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
 *   -H "Content-Type: application/json" \
 *   -d '{"email":"member-a@imut.edu.cn","password":"Scia-A-2026"}' \
 *   | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
 *
 * node _工作区/_walkthrough.mjs "$TOKEN"              # 报告
 * node _工作区/_walkthrough.mjs "$TOKEN" --shot       # 报告 + 截图
 * node _工作区/_walkthrough.mjs "$TOKEN" --shot --w 1280 --h 800
 * ```
 */
import { launch } from "./_browser.mjs";
import { roleFor, tokenFor } from "./_accounts.mjs";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const args = process.argv.slice(2);
const token = args[0];
const SHOT = args.includes("--shot");
const wi = args.indexOf("--w");
const hi = args.indexOf("--h");
const oi = args.indexOf("--out");
const WIDTH = wi > -1 ? Number(args[wi + 1]) : 1440;
const HEIGHT = hi > -1 ? Number(args[hi + 1]) : 900;
const OUT = oi > -1 ? args[oi + 1] : "_工作区/UI皮肤探索/_走查";

/** 29 条路由。login / register / forbidden 单独看（它们不套 layout）。 */
const PAGES = [
  ["工作台", "/"],
  /* 2026-12-07 S5 补漏：`/topics`（科研选题）是侧栏「构思」组的真实页面，
   * 上一版清单从"11 项业务菜单"里抄，漏了它 —— 于是 24 页被当成全站。
   * 实际 layout 内是 25 页。 */
  ["科研选题", "/topics"],
  ["文献检索", "/search"],
  ["文献库", "/library"],
  ["知识库", "/knowledge"],
  ["阅读器", "/reader"],
  ["研究构思", "/ideas"],
  ["领域图谱", "/graph"],
  ["实验对比", "/experiments"],
  ["科研绘图", "/figures"],
  ["问答", "/qa"],
  ["示意图", "/schematic"],
  ["视觉识别", "/vision"],
  ["模型对比", "/llm-compare"],
  ["智能体", "/agents"],
  ["论文撰写", "/papers"],
  ["投稿管理", "/submissions"],
  ["成果展示", "/achievements"],
  ["简报中心", "/briefs"],
  ["综述审阅", "/reviews"],
  ["反馈建议", "/feedback"],
  ["领域知识", "/domain"],
  ["用户管理", "/admin/users"],
  ["导师管理", "/admin/mentor"],
  ["审计日志", "/admin/audit-logs"],
];

/* 页面内探针从独立文件读 —— 不要内联在模板字符串里。
 * 原因见 _probe-body.js 头部：内部注释的反引号会把模板字符串提前闭合。 */
import { createRequire } from "node:module";
const require_ = createRequire(import.meta.url);
const probeBody = require_("./_probe-body.js");
const PROBE = (pageName) => probeBody(pageName);

mkdirSync(OUT, { recursive: true });

const b = await launch({ width: WIDTH, height: HEIGHT });
const results = [];
/** 当前登录的角色，用于「角色变了才重登」。 */
let currentRole = "member";
try {
  /* 登录态走 `_browser.login()`，不要自己 goto(login)+setItem。
   * 那样写在「当前这一页」上，导航一换就可能落空，且**时好时坏** ——
   * 2026-12-07 因此把 /topics 误报成「页面溢 36px」。见 _browser.mjs 里 login 的注释。 */
  await b.login(token);

  for (const [name, path] of PAGES) {
    /* 断言落在期望路径上：导航可能被路由守卫重定向、也可能慢于等待时间。
     * 不验身份就取数 = 可能在量上一页（2026-12-07 实际踩过，见 _browser.goto 注释）。 */
    /* 角色变了就重登（含 admin → member），见 _layout-check 同段注释 */
    const role = roleFor(path);
    if (role !== currentRole) {
      await b.login(role === "member" ? token : await tokenFor(role));
      currentRole = role;
    }
    /* `/schematic` 是**预期重定向**到 `/figures?tab=schematic`（router 里写死）。
     * 断言要用最终落点，不是请求路径 —— 否则每跑必挂，然后有人会把断言删掉。 */
    const EXPECT = { "/schematic": "/figures" }[path] ?? path;
    await b.goto(`http://127.0.0.1:8000${path}`, 5000, { expect: EXPECT });
    // 关掉可能挡住内容的引导条（只在首页出现，但保险起见每页点一次）
    await b.evaluate(`(() => {
      const btn = document.querySelector(".onboard__close");
      if (btn) btn.click();
      return 1;
    })()`);
    await new Promise((r) => setTimeout(r, 400));

    let raw = null;
    try {
      raw = await b.evaluate(PROBE(name));
    } catch (e) {
      results.push({ page: name, path, error: String(e).slice(0, 60), issues: [] });
      continue;
    }
    let data = { page: name, issues: [] };
    try {
      data = JSON.parse(raw);
    } catch {
      data.issues = [{ kind: "probe-fail", detail: String(raw).slice(0, 60) }];
    }
    data.path = path;
    results.push(data);

    if (SHOT) {
      /* 序号用循环下标 —— 原来写 PAGES.indexOf([name, path])，
       * 那每次都新建一个数组，永远返回 -1，于是 24 张图全叫 00-xxx。 */
      const file = join(OUT, `${String(PAGES.findIndex((q) => q[0] === name) + 1).padStart(2, "0")}-${name}.png`);
      await b.screenshot(file);
    }
    const flag = data.issues.length ? "✗" : "✓";
    console.log(`${flag} ${name.padEnd(10)} ${String(data.issues.length).padStart(2)} 问题` +
      (data.issues.length ? "  " + data.issues.map((i) => i.kind).join(",") : ""));
  }
} finally {
  await b.close();
}

// ---- 汇总 ----
const bad = results.filter((r) => r.issues.length || r.error);
console.log(`\n${"=".repeat(72)}`);
console.log(`走查完成：${results.length} 页，${bad.length} 页有问题（${WIDTH}×${HEIGHT}）`);
if (bad.length) {
  console.log("");
  for (const r of bad) {
    console.log(`── ${r.page}  ${r.path}`);
    if (r.error) console.log(`     error: ${r.error}`);
    for (const i of r.issues) console.log(`     ${i.kind.padEnd(14)} ${i.detail}`);
  }
}

const totals = {};
for (const r of results) for (const i of r.issues) totals[i.kind] = (totals[i.kind] ?? 0) + 1;
if (Object.keys(totals).length) {
  console.log("\n问题类型分布：");
  for (const [k, v] of Object.entries(totals).sort((a, z) => z[1] - a[1])) {
    console.log(`  ${String(v).padStart(3)}  ${k}`);
  }
}
if (SHOT) console.log(`\n截图：${OUT}/`);
