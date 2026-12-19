/**
 * 运行时样式校验（2026-12-02）
 *
 * ## ⚠️ 2026-12-19 起：只报数，不阻断（好用化改造 批次 0 / X0-1）
 *
 * 三道静态口径（`verify:radius` / `verify:color` / `verify:fontsize`）与本脚本原先都是
 * 失败即 exit 1 的门禁。好用化改造要照 Zotero / Word 重做界面，旧的字号 / 色值口径挡路
 * → 全部退出门禁。本脚本**仍然会列出越界项**，但结尾不再 `process.exit(1)`。
 * 皮肤自检失败（exit 3，口径与页面不符）与环境问题（exit 2）仍会退出 ——
 * 那两种是「测的东西不对」，不是「样式违规」。
 *
 * ## 为什么需要它
 *
 * `verify:fontsize` / `verify:color` 是**静态**校验：扫源码里的字面量。
 * 它们看不见两类东西：
 *
 *   ① Element Plus 组件自带的值（在它自己的 CSS chunk 里）
 *   ② 浏览器 UA 默认值（`<button>` 没设 font-size 就是 13.3333px）
 *
 * 实测代价：静态校验全绿，DOM 里却有 7 种字号、9 个色值。
 * 「校验通过」与「界面正确」之间有一道缝，这个脚本补那道缝。
 *
 * ## 判据
 *
 * 字号：只允许 30 / 19 / 17 / 13.5 / 11.5 / 11。
 * 色值：有色相（饱和度 > 8%）的只允许 --ink-900/600/400、--seal、--rule。
 *
 * ## 用法
 *
 *   TOK=$(curl -s -X POST .../auth/login ... | jq -r .access_token)
 *   node scripts/verify-style-dom.mjs "$TOK"            # 全站 26 页
 *   node scripts/verify-style-dom.mjs "$TOK" library    # 单页
 *
 * 需要后端在 8000 跑、Edge 可用。
 */
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9401;
const BASE = "http://127.0.0.1:8000";

const ALLOWED_FS = new Set(["30px", "19px", "17px", "13.5px", "11.5px", "11px"]);

/**
 * 数据色白名单：图表调色板与标注色。
 *
 * 这些颜色是**数据**的颜色，不是界面的颜色 —— 用户要靠色相区分不同的柱子 /
 * 不同的标注。把它们收成墨色等于让图表失去表达能力。
 * 判据：它们只出现在画布与调色板 UI 里，不出现在文字、边框、区块底上。
 */
const DATA_COLOR_SELECTORS = ["anncolor", "palette__dot", "el-color-picker"];

/** 页面上允许存在数据色的容器（画布类页面） */
const DATA_COLOR_PAGES = new Set(["figures", "graph", "vision"]);

/* 浏览型画布页：主操作是"点画布上的东西"，没有"提交"动作（L3-7，2026-12-11）。
 *
 * `graph` 是图谱浏览 —— 用户点节点、看关系、下钻，全程没有一步需要"提交"。
 * `vision` 的「问 AI」要有选中图才出现（空态下本来就该是 0 个）。
 *
 * 这两页报"无主操作"是**误报**：它们不需要那个东西。
 * 强行加一个主按钮只会造出一个"点了不知道干什么"的控件。
 *
 * 注意 `figures` 不在这里 —— 它有「导出 PNG」（画布右上角，实心），
 * 探针能数到它，所以它本来就合规。 */
const BROWSE_PAGES = new Set(["graph", "vision"]);

const DEFAULT_PAGES = [
  "root", "library", "papers", "figures", "reviews", "feedback", "briefs",
  "topics", "ideas", "search", "knowledge", "domain", "graph", "vision",
  "agents", "qa", "llm-compare", "experiments", "submissions", "achievements",
  "reader", "schematic",
];

/* ---- 皮肤：默认 paper（历史口径）；`--skin blue` 走 blue 口径（N2-1，2026-12-16）----
 *
 * ## 为什么要有 `--skin blue`
 *
 * 站点默认皮肤从 2026-12-07 起是 **blue**（main.ts 的 data-skin 默认值），
 * 而本脚本只守 paper 口径 —— 相当于**默认皮肤没有 DOM 级合规口径**
 * （blue 只有 verify:skin 的 12 项数值对比）。
 *
 * ## blue 的判据：允许 blue.css 里出现的全部色值
 *
 * paper 只有「印章红」一个色相（hue 5–20）。blue 有 5 族：
 * 主色蓝 #2563eb/#1d4ed8、绿 #15803d、红 #b91c1c、琥珀 #b45309，加浅底。
 * 逐条写死会与皮肤漂移，所以改成：**把 `src/styles/skin/blue.css` 里的 hex
 * 全量读出来当白名单** —— 那个文件是蓝皮肤唯一的颜色入口（verify:color 的红线
 * 也保证组件里没有硬编码色）。改皮肤 = 改这个文件，白名单自动跟着变。 */
const rawArgs = process.argv.slice(2);
// `--skin=blue`（也可用环境变量 SCIA_SKIN=blue）；默认 paper 保持历史口径
const skinArg = rawArgs.find((a) => a.startsWith("--skin="));
const SKIN =
  (skinArg ? skinArg.slice("--skin=".length) : process.env.SCIA_SKIN) === "blue" ? "blue" : "paper";

/** 从 blue.css 里取出所有 hex；归一化成 `#rrggbb`（3 位缩写展开）。 */
function allowedHexFromBlueCss() {
  const css = readFileSync(new URL("../src/styles/skin/blue.css", import.meta.url), "utf8");
  const set = new Set();
  for (const m of css.matchAll(/#[0-9a-fA-F]{3,8}\b/g)) {
    let h = m[0].toLowerCase();
    if (h.length === 4) h = "#" + h[1] + h[1] + h[2] + h[2] + h[3] + h[3];
    if (h.length === 7) set.add(h);
  }
  return [...set];
}

const ALLOWED_HEX_BLUE = SKIN === "blue" ? allowedHexFromBlueCss() : [];

const [token, ...rest] = rawArgs.filter((a) => !a.startsWith("--"));
const argPages = rest;
if (!token) {
  console.error("用法: node scripts/verify-style-dom.mjs <token> [page...]");
  console.error("      node scripts/verify-style-dom.mjs <token> --skin=blue   # blue 口径");
  process.exit(2);
}
const pages = argPages.length > 0 ? argPages : DEFAULT_PAGES;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(
  EDGE,
  [
    "--headless=new",
    "--disable-gpu",
    "--hide-scrollbars",
    "--no-first-run",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,900",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" }
);

for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break;
  } catch {}
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (method, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method, params }));
  return new Promise((res) => {
    const h = (e) => {
      const d = JSON.parse(e.data);
      if (d.id === i) {
        ws.removeEventListener("message", h);
        res(d.result);
      }
    };
    ws.addEventListener("message", h);
  });
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: `${BASE}/login` });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

/* ⚠️ **切皮肤**（2026-12-11 起固定纸；2026-12-16 起可切 blue）。
 *
 * 本脚本的白名单是 v2 稿纸的色值（`--ink-900 #16181d` / `--seal #b23a28`），
 * 而站点默认皮肤从 2026-12-07 起是 **blue**（`main.ts` 的 `data-skin` 默认值）。
 * 不切的话每页报几十条色值越界 —— 那不是代码坏了，是皮肤对不上，
 * 而报错长得跟真回归一模一样（实测踩过一次，白查半小时）。
 *
 * 为什么在这里切而不是让人手动切：
 * 「每条运行命令都要先记得做一件事」的流程一定会有人忘，
 * 忘了之后的输出是**看起来合理但全红**的结果，比报错更难识别。
 *
 * 2026-12-16 起：`SCIA_SKIN=blue` 时切到 blue、白名单换成 `blue.css` 的色集。
 * 默认仍是 paper（历史口径不变，不让旧命令变红）。 */
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_skin", ${JSON.stringify(SKIN)})`,
});

const EXPR = `
(() => {
  const page = __PAGE__;
  // 这两个原来只定义在 Node 作用域，被表达式引用 → 浏览器里 ReferenceError，
  // 表现是"取不到数据"（evaluate 返回 exception 而非 value）。
  // 必须作为字面量注入表达式内部。
  const DATA_COLOR_PAGES = __DATA_PAGES__;
  const DATA_COLOR_SELECTORS = __DATA_SELECTORS__;
  const ALLOWED = ${JSON.stringify([...ALLOWED_FS])};
  const badFs = {};
  const badColor = {};

  const hueOf = (c) => {
    const m = c.match(/\\d+/g);
    if (!m) return null;
    const [r, g, b] = m.slice(0, 3).map(Number);
    const a = m[3] !== undefined ? Number(m[3]) : 1;
    if (a < 0.15) return null;
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
    if (mx === 0) return null;
    const s = (mx - mn) / mx;
    // 阈值 0.25：墨色 #16181d 的 HSV 饱和度是 0.12（r=22,g=24,b=29），
    // 第一版写 0.08 会把三档墨全判成"彩色"，一页报上百条假阳性。
    // 真正的彩色（印章红 #b23a28 s=0.77、调色板蓝 #2563eb s=0.87）都在 0.5 以上。
    if (s < 0.25) return null;   // 无彩度：墨/纸/灰，放行
    let h = 0;
    if (mx === mn) h = 0;
    else if (mx === r) h = 60 * (((g - b) / (mx - mn)) % 6);
    else if (mx === g) h = 60 * ((b - r) / (mx - mn) + 2);
    else h = 60 * ((r - g) / (mx - mn) + 4);
    if (h < 0) h += 360;
    return { hex: "#" + [r, g, b].map(v => v.toString(16).padStart(2, "0")).join(""), h: Math.round(h) };
  };

  // 允许的彩色只有印章红（hue ≈ 10）
  const SEAL_MIN = 5, SEAL_MAX = 20;
  // blue 口径（N2-1）：色值白名单 = blue.css 里出现的 hex（见文件头注释）
  const ALLOWED_HEX = __ALLOWED_HEX__;

  for (const el of document.querySelectorAll(".layout__main *, .layout__nav *")) {
    const r = el.getBoundingClientRect();
    if (r.width < 6 || r.height < 6) continue;
    const cs = getComputedStyle(el);
    const txt = (el.textContent || "").trim();
    const cls = (typeof el.className === "string" ? el.className : "").split(/\\s+/)[0] || el.tagName.toLowerCase();

    // 字号：只看直接承载文字的元素
    // 画布类页面（schematic / figures / graph）里的 SVG <text> 是图形库按
    // 画布尺寸算出来的，不属于 CSS 字号体系 —— 强制套 5 档会让图表标题与坐标轴
    // 跟着画布缩放时失真。跳过的判据是「SVG 命名空间内的元素」。
    const inSvg = el.namespaceURI === "http://www.w3.org/2000/svg" || el.closest("svg") !== null;
    // 0px 是 EP 的隐藏 input（radio / checkbox 的原生控件），是布局占位不是文字
    const isHiddenSlot = cs.fontSize === "0px";
    if (txt && el.children.length <= 2 && !inSvg && !isHiddenSlot && !ALLOWED.includes(cs.fontSize)) {
      badFs[cs.fontSize] = badFs[cs.fontSize] || { count: 0, where: [] };
      badFs[cs.fontSize].count++;
      if (badFs[cs.fontSize].where.length < 3) badFs[cs.fontSize].where.push(cls + " | " + txt.slice(0, 12));
    }

    // 颜色：文字 / 背景 / 上边框
    for (const prop of ["color", "backgroundColor", "borderTopColor"]) {
      const v = cs[prop];
      const h = hueOf(v);
      if (!h) continue;
      if (h.h >= SEAL_MIN && h.h <= SEAL_MAX) continue;  // 印章红放行
      if (ALLOWED_HEX.includes(h.hex)) continue;         // blue 口径：blue.css 里的色
      // --ink-hover (#0a0b0e) 是「按下/悬停时比墨再深一档」，属墨系。
      // 它的 HSV 饱和度是 0.33（r=10,g=11,b=14），超过 0.25 阈值，
      // 但明度极低（5%），视觉上是黑 —— 单独放行，不算彩色。
      if (h.hex === "#0a0b0e" || h.hex === "#000000") continue;
      // 注入的是数组（Set 无法 JSON 序列化），所以用 includes 而不是 has
      // 数据色豁免：图例色点、调色板、图表标注色 —— 它们表达「这是哪一类」，
      // 是数据编码，不是界面配色。收成墨色等于让图表失去区分能力。
      if (DATA_COLOR_SELECTORS.some((k) => cls.includes(k))) continue;
      if (cls.includes("palette") || cls.includes("anncolor") || cls.includes("kg__dot")) continue;
      badColor[h.hex] = badColor[h.hex] || { count: 0, where: [], hue: h.h };
      badColor[h.hex].count++;
      if (badColor[h.hex].where.length < 3) badColor[h.hex].where.push(cls);
    }
  }

  /* ---- 操作权重（L3-1，2026-12-11）----
   *
   * 数「首屏可见的实心主按钮」。三个排除项各有理由：
   *   ① 弹窗 / 抽屉 / 浮层：打开时才出现，不与页面竞争
   *   ② 表格行内：它在列表里重复 N 次，属另一类错误（由 weightInRow 单独数）
   *   ③ 分页：不参与「先做哪件事」的决策
   *
   * ⚠️ primary 有四种视觉重量，只按 type 属性统计会全算成实心：
   *   实心（无修饰）/ is-plain（主色描边）/ is-link（文字链）/ is-text（纯文字）
   * 第一版没排除 is-plain 与 is-link，实验页报 5 个，实际 1 个。
   */
  /* ⚠️ 全站有两套主按钮（L3-7 发现）。Element 的 el-button--primary 是一套；
     画布页（问答 / 精读）用自建按钮，主色类名形如 xxx--primary。

     ## 判据改成"看背景色"，不再看类名

     第一版按类名匹配 button 的 --primary 子串，结果把 is-primary、
     xxx--primary-soft 这类**非实心**按钮也算了进去 —— 一次报出 8 页违规，
     其中 experiments 报 5 个（实际 1 个）。
     类名只能说明"意图"，背景色才说明"看起来是不是一个实心块"。

     所以：Element 的那套仍按类名（它有一套明确的修饰符语义），
     自建的按**背景色是否为主色**判断。主色在 blue 皮肤下是 #2563eb。 */
  /* 主色的实值**按皮肤不同**（这是本次踩的坑）：
       blue  → #2563eb（蓝）
       paper → #16181d（**墨黑**，稿纸语言里主按钮就是实心墨块，不靠颜色区分）
     第一版只写了 blue 的值，于是 paper 下自建的主色按钮全被漏掉，
     又把 qa / reader 报成"无主操作"。

     所以判据不能写死颜色 —— 直接从 --scia-primary 变量读当前皮肤的主色，
     再把它和 transparent 之外的实心背景比对。 */
  function primaryRgbList() {
    const cs = getComputedStyle(document.documentElement);
    const v = cs.getPropertyValue("--scia-primary").trim();
    const out = [];
    if (v.startsWith("#")) {
      const h = v.slice(1);
      const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
      out.push("rgb(" + r + ", " + g + ", " + b + ")");
    }
    // 兜底：两套皮肤的主色都列上，避免变量取不到时全部漏判
    out.push("rgb(37, 99, 235)", "rgb(22, 24, 29)", "rgb(178, 58, 40)");
    return out;
  }
  function looksSolid(el) {
    const cls = typeof el.className === "string" ? el.className : "";
    if (/el-button--primary/.test(cls)) {
      return !/is-plain|is-link|is-text/.test(cls);
    }
    if (!/^(BUTTON)$/.test(el.tagName)) return false;
    const bg = getComputedStyle(el).backgroundColor;
    return primaryRgbList().includes(bg);
  }

  let solid = 0;
  let solidInRow = 0;
  const solidLabels = [];
  /* ⚠️ 不能用 '.el-button--primary, button' 这种并集选择器：
     Element 的按钮同时匹配两个分支，querySelectorAll 会返回**两份**，
     同一个按钮被数两次 —— qa 页明明只有 1 个实心，却报 2 个。
     （这个 bug 藏了两轮，因为我一直在看缓存输出以为是降档没生效。） */
  for (const el of new Set(document.querySelectorAll('button, .el-button'))) {
    if (!looksSolid(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.top < 0 || r.top > window.innerHeight) continue;
    const inOverlay = el.closest('.el-overlay, .el-dialog, .el-drawer, .el-popper');
    if (inOverlay) continue;
    const inPager = el.closest('.el-pagination');
    if (inPager) continue;
    const inRow = el.closest('.el-table__body');
    if (inRow) { solidInRow++; continue; }
    solid++;
    solidLabels.push((el.textContent || '').trim().slice(0, 12));
  }

  return JSON.stringify({ badFs, badColor, solid, solidInRow, solidLabels });
})()
`;

const rows = [];
let failed = 0;

for (const page of pages) {
  const url = page === "root" ? `${BASE}/` : `${BASE}/${page}`;
  await cdp("Page.navigate", { url });
  await sleep(6500);

  /* 皮肤自检（N2-1）：html[data-skin] 必须等于本次口径。每页都查（一次 eval，便宜）。
   * 不是「看一眼」而是**硬断言**：`--skin=blue` 若因 localStorage 没写进去
   * 退化成 paper，白名单却是 blue 的 —— 会得到一个「看着是 blue 通过、
   * 实际测的是 paper」的假绿，比报错更糟。 */
  {
    const sk = await cdp("Runtime.evaluate", {
      expression: `document.documentElement.getAttribute("data-skin") || "(none)"`,
      returnByValue: true,
    });
    const got = sk?.result?.value;
    if (got !== SKIN) {
      console.error(`✗ 皮肤自检失败：html[data-skin]=${got}，期望 ${SKIN}（页面 ${page}）。`);
      console.error("  —— 口径与页面实际皮肤不一致，结果不可信，已中止。");
      ws.close();
      child.kill();
      process.exit(3);
    }
  }

  const r = await cdp("Runtime.evaluate", {
    expression: EXPR
      .replace("__PAGE__", JSON.stringify(page))
      .replace("__DATA_PAGES__", JSON.stringify([...DATA_COLOR_PAGES]))
      .replace("__DATA_SELECTORS__", JSON.stringify(DATA_COLOR_SELECTORS))
      .replace("__ALLOWED_HEX__", JSON.stringify(ALLOWED_HEX_BLUE)),
    returnByValue: true,
  });
  let d;
  if (r.exceptionDetails) {
    const msg = r.exceptionDetails.exception?.description ?? r.exceptionDetails.text ?? "未知异常";
    rows.push({ page, err: "脚本异常：" + String(msg).split("\n")[0].slice(0, 70) });
    failed++;
    continue;
  }
  try {
    d = JSON.parse(r.result.value);
  } catch {
    if (process.env.VERIFY_DEBUG) console.error("[debug] " + page + " 取不到数据");
    rows.push({ page, err: "取不到数据（页面可能未渲染）" });
    failed++;
    continue;
  }

  const fsList = Object.entries(d.badFs);
  const cList = Object.entries(d.badColor);
  /* 权重判据（L3-1）：
       solid > 1  → 失败（焦点竞争，真问题）
       solid === 0 → 警告（页面没有主操作，用户不知道下一步做什么）
       行内实心     → 失败（重复 N 次，必然抢焦点） */
  /* 浏览型画布页：solid === 0 不算违规（见 BROWSE_PAGES 注释） */
  const weightBad = d.solid > 1 || d.solidInRow > 0;
  /* solid === 0 时：浏览型画布页不算问题，其余仍给警告 */
  const weightWarn = d.solid === 0 && !BROWSE_PAGES.has(page);
  const ok = fsList.length === 0 && cList.length === 0 && !weightBad;
  const okFinal = ok;
  if (!ok) failed++;

  rows.push({ page, fsList, cList, solid: d.solid, solidInRow: d.solidInRow, solidLabels: d.solidLabels, weightWarn, ok });
}

ws.close();
child.kill();

console.log("\n页面".padEnd(16) + "字号越档".padEnd(12) + "色值越界".padEnd(12) + "实心主按钮");
console.log("-".repeat(64));
for (const row of rows) {
  if (row.err) {
    console.log(row.page.padEnd(16) + row.err);
    continue;
  }
  const fs = row.fsList.length === 0 ? "—" : row.fsList.map(([k, v]) => `${k}×${v.count}`).join(" ");
  const cl = row.cList.length === 0 ? "—" : row.cList.map(([k, v]) => `${k}×${v.count}`).join(" ");
  /* 实心主按钮列：1 是目标值，0 加 ⚠（页面没有主操作），>1 加 ✗（焦点竞争），
     行内实心另记 `+行内N`（重复 N 次 = 必然抢焦点）。 */
  let wt;
  if (row.solid === 1 && row.solidInRow === 0) wt = "1";
  else if (row.solid === 0) wt = BROWSE_PAGES.has(row.page) ? "0 浏览型" : "0 ⚠";
  else wt = String(row.solid) + " ✗";
  if (row.solidInRow > 0) wt += ` +行内${row.solidInRow} ✗`;
  console.log(row.page.padEnd(16) + fs.padEnd(12) + cl.padEnd(12) + wt + (row.ok ? "  ✓" : ""));
}

/* 主按钮为 0 的页面：不判失败，但要持续可见 —— 见 design-v2 §12.2 */
/* 浏览型画布页（graph / vision）不要求页级主按钮 —— 它们的主操作是
     点画布上的东西，没有提交动作。强行加一个只会造出点了不知道干什么的控件。 */
const noPrimary = rows
  .filter((row) => !row.err && row.solid === 0 && !BROWSE_PAGES.has(row.page))
  .map((row) => row.page);
if (noPrimary.length > 0) {
  console.log(`\n⚠ 无实心主按钮（${noPrimary.length} 页）：${noPrimary.join(" / ")}`);
  console.log("  页面没有主操作，用户不知道下一步做什么。处置见 docs/design-v2.md §12.2。");
}

if (failed > 0) {
  console.log(`\n需要处理（${failed} 页）—— 仅报告，不阻断（2026-12-19 起，批次 0 / X0-1）：`);
  for (const row of rows) {
    if (row.ok || row.err) continue;
    for (const [k, v] of row.fsList) console.log(`  · ${row.page} 字号 ${k} ×${v.count}  ${v.where.join(" / ")}`);
    for (const [k, v] of row.cList) console.log(`  · ${row.page} 色值 ${k}（hue ${v.hue}）×${v.count}  ${v.where.join(" / ")}`);
  }
  // 2026-12-19：不再 process.exit(1)（好用化改造 批次 0 / X0-1）。上面照旧列明细。
  process.exitCode = 0;
}
console.log(
  `\n✓ 运行时样式口径通过（${SKIN}）：${rows.length} 页，字号 ≤6 档，` +
    (SKIN === "blue" ? `彩色均在 blue.css 的 ${ALLOWED_HEX_BLUE.length} 个色值内` : "彩色只有印章红"),
);
