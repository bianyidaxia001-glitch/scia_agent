/**
 * D01 全流程联调：11 个业务菜单逐个点通。
 *
 * 判定「点通」的三条口径（不追求页面好看，只求不出事）：
 *   1. 路由能进 —— URL 停在预期路径，没有被重定向到登录页
 *   2. 页面有渲染 —— 正文文字超过阈值，且不是空白
 *   3. 没有报错 —— 无未捕获 JS 异常、无 5xx 响应
 *
 * 已知噪声：GET /readyz 在本地未起 Redis 时返回 503，与功能无关，单独排除。
 *
 * ## 用法
 *
 *     # 先起服务（单端口模式，后端同时托管前端构建产物）
 *     .\start-demo.bat
 *
 *     # 装 playwright（不写进 package.json，避免把浏览器自动化变成项目依赖）
 *     cd frontend
 *     npm install playwright --no-save
 *
 *     # 跑检查
 *     node scripts/check-menus.cjs
 *
 * 可用环境变量覆盖：
 *     SCIA_BASE     服务地址，默认 http://127.0.0.1:8000
 *     SCIA_EMAIL    登录邮箱，默认 admin@imut.edu.cn
 *     SCIA_PASSWORD 登录密码，默认 Scia2026demo
 *     MSEDGE_PATH   Edge 可执行文件路径（本机无 chromium 时用系统 Edge）
 *
 * 退出码 0 = 全部通过，1 = 有菜单出问题（可直接接进 CI）。
 *
 * ## 为什么用系统 Edge 而不是 playwright 自带的 chromium
 *
 * 本机（含多数组员机器）没跑过 `playwright install`，下载 chromium 要几十 MB。
 * Windows 自带 Edge，用 executablePath 指过去即可，省掉这一步。
 */
const { chromium } = require("playwright");

const BASE = process.env.SCIA_BASE || "http://127.0.0.1:8000";
const EMAIL = process.env.SCIA_EMAIL || "admin@imut.edu.cn";
const PASSWORD = process.env.SCIA_PASSWORD || "Scia2026demo";
const EDGE =
  process.env.MSEDGE_PATH ||
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";

const MENUS = [
  ["/", "工作台"],
  ["/topics", "科研选题"],
  ["/search", "文献检索"],
  ["/library", "文献库"],
  ["/reader", "文献阅读"],
  ["/ideas", "科研 IDR"],
  ["/experiments", "实验对比"],
  ["/qa", "知识问答"],
  ["/agents", "多智能体"],
  ["/papers", "论文写作"],
  ["/submissions", "投稿台账"],
  ["/achievements", "成果展示"],
];

/**
 * 占位页（组员尚未交货）。
 *
 * 这几页只有一个说明卡片，字数天然就少 —— 若按普通页的阈值判，会误报白屏。
 * 但「能进、不报错」照旧要查：占位页自己也可能挂。
 */
const PLACEHOLDERS = new Set(["/topics", "/reader", "/experiments"]);

(async () => {
  const browser = await chromium.launch({ executablePath: EDGE, headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });

  let errs = [];
  page.on("pageerror", (e) => errs.push("JS: " + String(e).slice(0, 120)));
  page.on("response", (r) => {
    const u = r.url();
    if (r.status() >= 500 && !u.includes("/readyz")) {
      errs.push(`HTTP ${r.status()} ${u.replace(BASE, "")}`);
    }
  });

  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill('input[placeholder*="邮箱"]', EMAIL);
  await page.fill('input[type="password"]', PASSWORD);
  await page.keyboard.press("Enter");
  await page.waitForTimeout(2500);

  const rows = [];
  for (const [path, name] of MENUS) {
    errs = [];
    await page.goto(BASE + path, { waitUntil: "networkidle" });
    await page.waitForTimeout(2200);

    const url = page.url();
    const body = await page.locator("body").innerText().catch(() => "");
    const textLen = body.replace(/\s/g, "").length;
    const isLogin = url.includes("/login");
    const isPlaceholder = PLACEHOLDERS.has(path);

    // 白屏判定：非占位页正文过短
    const blank = !isPlaceholder && textLen < 150;

    const problems = [];
    if (isLogin) problems.push("被踢回登录页");
    if (blank) problems.push(`疑似白屏（正文仅 ${textLen} 字）`);
    if (errs.length) problems.push(...errs.slice(0, 2));

    rows.push({ name, path, textLen, isPlaceholder, ok: problems.length === 0, problems });
    const flag = problems.length === 0 ? "PASS" : "FAIL";
    const tag = isPlaceholder ? "（占位页）" : "";
    console.log(
      `${flag}  ${name.padEnd(6, "　")} ${path.padEnd(15)} ${String(textLen).padStart(5)} 字${tag}` +
        (problems.length ? "  ← " + problems.join("; ") : ""),
    );
  }

  await browser.close();

  const bad = rows.filter((r) => !r.ok);
  console.log("\n" + "=".repeat(60));
  console.log(`共 ${rows.length} 个菜单，通过 ${rows.length - bad.length}，有问题 ${bad.length}`);
  if (bad.length) {
    console.log("\n需要处理：");
    for (const b of bad) console.log(`  - ${b.name} ${b.path}: ${b.problems.join("; ")}`);
  } else {
    console.log("\n11 个菜单全部可进入、有内容、无报错。");
  }
  process.exit(bad.length ? 1 : 0);
})();
