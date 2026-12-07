/**
 * v2 合规审计 —— 项目长期工具，不是一次性脚本。
 *
 * ## 用途
 *
 * 改完样式后**用计算样式**判断全站是否仍符合 v2，而不是靠看截图。
 * 26 页 × 2 档 = 52 张图；8px 与 0 在缩略图上几乎分不出，
 * 而 `getComputedStyle` 是确定的。
 *
 * ## 三条判定（v2 明文规定，见 docs/design-v2.md）
 *
 * 1. 圆角：必须 0。放行 50%（真圆）与 999px+（真胶囊）。
 * 2. 阴影：不允许「浮起型」外阴影。放行两类：
 *      · inset —— v2 用 inset 画竖线/下划线（侧栏红竖标、筛选条下划线）
 *      · ring `0 0 0 Npx` —— 用 1px 环代替边框，也是「画线」
 *    要拦的是有位移/模糊的 elevation（如 `0 6px 20px`）。
 * 3. 饱和底色：HSV 饱和度 > 0.12 且 max 通道 > 60（排除墨黑）且面积 > 200。
 *    放行印章红（唯一合法强调色）与图表/色板容器（它们本来就该有颜色）。
 *
 * ## 用法
 *
 *   # 需要后端在 8000 端口跑着
 *   TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
 *     -H "Content-Type: application/json" \
 *     -d '{"email":"member-a@imut.edu.cn","password":"Scia-A-2026"}' \
 *     | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
 *
 *   node _audit.mjs "$TOKEN" root library reader search topics ...
 *
 * 首页写 `root`（其余写路径名，不带前导斜杠 —— Git Bash 会把 `/x` 转成 Windows 路径）。
 */
import { readFileSync, writeFileSync } from "node:fs";
import { launch as launchBrowser } from "../_browser.mjs";
import { roleFor, tokenFor } from "../_accounts.mjs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/* ---- 皮肤口径（2026-12-07 S0）----
 *
 * 判定阈值不再写死，从 `frontend/scripts/skin-rules.json` 读。
 * 与 verify-radius.mjs 共用同一份配置 —— 两处各写一份的话，
 * 「脚本说绿、审计说红」这种互相矛盾迟早出现，而且很难判断哪个对。
 *
 *   SKIN=paper node _audit.mjs "$TOKEN"    ← v2 稿纸
 *   SKIN=blue  node _audit.mjs "$TOKEN"    ← D 描边细线（默认）
 */
const SKIN = process.env.SKIN || "blue";
const RULES_PATH = join(
  fileURLToPath(new URL(".", import.meta.url)),
  "..", "..", "frontend", "scripts", "skin-rules.json",
);
let RULES;
try {
  RULES = JSON.parse(readFileSync(RULES_PATH, "utf8"))[SKIN];
} catch (e) {
  console.error(`✗ 读不到皮肤口径 ${SKIN}：${RULES_PATH}\n  ${e.message}`);
  process.exit(2);
}
if (!RULES) {
  console.error(`✗ skin-rules.json 里没有 "${SKIN}" 这一档（可选：paper / blue）`);
  process.exit(2);
}

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const [token, outJson, ...pages] = process.argv.slice(2);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const AUDIT_FN = `
(() => {
  const POPUP_SEL = ".el-popper, .el-dialog, .el-drawer, .el-dropdown__popper, .el-select__popper, .el-message, .el-message-box, .el-tooltip__popper";
  const SKIP_SEL = POPUP_SEL + ", svg, path, circle, rect, line, g, canvas";
  /* 合法的「必须有颜色」元素：色板与图表容器。
     它们不是装饰色块 —— 色板要显示颜色，图表配色由 ECharts 管。 */
  const COLOR_OK_SEL = ".anncolor, .swatch, .color-dot, .chart, .chart-box";

  function colorInfo(rgb) {
    const m = rgb.match(/rgba?\\(([^)]+)\\)/);
    if (!m) return { sat: 0, max: 0 };
    const p = m[1].split(",").map(x => parseFloat(x.trim()));
    const [r, g, b] = p;
    const a = p.length > 3 ? p[3] : 1;
    if (a < 0.05) return { sat: 0, max: 0 };
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    if (max === 0) return { sat: 0, max: 0 };
    return { sat: (max - min) / max, max };
  }

  /**
   * v2 允许的圆角（2026-12-02 加质感后）：
   *   · 0      —— 直角（默认）
   *   · 3px    —— 卡片/按钮/输入框的「刀口」，唯一新增档
   *   · 50%    —— 真圆（状态点、头像位）
   *   · 999px+ —— 真胶囊（进度条、dot）
   * 其余一律违规 —— 尤其 6/8/12 那三档旧值，它们是「消费级 App 圆角」的残留。
   */
  const RADIUS_OK = ${JSON.stringify(RULES.auditRadiusAllowed)};
  const RADIUS_RE = ${JSON.stringify(RULES.auditRadiusRegex)}.map((x) => new RegExp(x));
  function isAllowedRadius(radius) {
    if (RADIUS_OK.includes(radius)) return true;
    // ECharts 之类会把 999px 算成 1e+06px，单独兜一下
    return RADIUS_RE.some((re) => re.test(radius)) || /e\+0[6-9]px$/.test(radius);
  }

  const violations = [];
  for (const el of document.querySelectorAll("body *")) {
    if (el.closest(SKIP_SEL)) continue;
    if (el.tagName === "SVG" || el.tagName === "CANVAS") continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none" || parseFloat(cs.opacity) < 0.05) continue;

    const cls = (typeof el.className === "string" ? el.className : "").trim().split(/\\s+/).slice(0, 3).join(".") || el.tagName.toLowerCase();
    const radius = cs.borderTopLeftRadius;
    const shadow = cs.boxShadow;
    const bg = cs.backgroundColor;
    const ci = colorInfo(bg);
    const area = rect.width * rect.height;

    // ① 圆角
    if (!isAllowedRadius(radius)) {
      violations.push({ type: "radius", cls, detail: radius });
    }
    // ② 阴影：2026-12-02「加质感」后规则变了。
    //
    // 原来：一律不允许 elevation（v2 第一版是零阴影）。
    // 现在：**卡片允许且必须有** --shadow-paper（贴地+悬空+顶边高光）。
    //       要拦的是「非规范阴影」—— 随手写的 0 6px 20px、彩色光晕、第三套值。
    //       判据：阴影里是否含规范色 rgba(60, 48, 28（纸的厚度）或 rgba(22, 24, 29（弹层）。
    //
    // 仍放行两类「画线」而非「浮起」：
    //   · inset（v2 用 inset 画竖线/下划线）
    //   · ring 0 0 0 Npx（用 1px 环代替边框）
    const CANON = ${JSON.stringify(RULES.auditShadowCanon)};
    const layers = shadow.split(/,(?![^(]*\\))/);
    const isElevation = layers.some((ly) => {
      if (ly.includes("inset")) return false;
      const nums = ly.match(/(-?\\d+(?:\\.\\d+)?)px/g) || [];
      const x = parseFloat(nums[0] || "0");
      const y = parseFloat(nums[1] || "0");
      const blur = parseFloat(nums[2] || "0");
      return x !== 0 || y !== 0 || blur !== 0;
    });
    const isCanon = CANON.some((c) => shadow.includes(c));
    if (shadow !== "none" && shadow !== "" && isElevation && !isCanon) {
      violations.push({ type: "shadow", cls, detail: shadow.slice(0, 60) });
    }
    // ③ 饱和底色
    const nums = bg.replace(/[^0-9,]/g, "").split(",").map(Number);
    const isSeal = Math.abs((nums[0] || 0) - 178) < 30 && Math.abs((nums[1] || 0) - 58) < 30;
    const colorOk = el.closest(COLOR_OK_SEL) !== null;
    /* 皮肤级放行：blue 口径下主色系（蓝、浅蓝底、绿/红浅底）是设计的一部分，
     * 不是「消费级彩块」。名单在 skin-rules.json，逐值精确匹配 ——
     * 不做「蓝色相范围」那种模糊判断，否则随手一个 #2b7fff 也能混进来。 */
    const SAT_OK = ${JSON.stringify(RULES.auditSaturatedAllowed)};
    const isSkinColor = SAT_OK.includes(bg.replace(/\s/g, ""));
    if (ci.sat > 0.12 && ci.max > 60 && area > 200 && !isSeal && !colorOk && !isSkinColor) {
      violations.push({ type: "color", cls, detail: bg + " sat=" + ci.sat.toFixed(2) });
    }
  }
  return JSON.stringify(violations);
})()
`;

const WAIT_READY = `
new Promise(resolve => {
  let n = 0;
  const t = setInterval(() => {
    n++;
    const loading = document.querySelector(".el-loading-mask:not([style*='display: none'])");
    if (!loading || n > 30) { clearInterval(t); resolve(true); }
  }, 200);
})
`;

async function auditPage(page) {
  const name = page === "root" ? "home" : page;
  const url = page === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${page}`;

  /* 用共用启动器（_browser.mjs）：每次 mkdtemp 一个新 profile，close 时删掉。
   * 原来这里写死 `%TEMP%\edge-aud-{时间戳}` 且跑完不删 ——
   * 26 页 × 多次跑之后 Temp 里堆了 375 个目录 / 1 GB，
   * 最终 Edge 报「无法创建数据目录」并反复弹窗。见 _browser.mjs 头部说明。 */
  let b;
  try {
    b = await launchBrowser({ width: 1440, height: 900 });
  } catch (e) {
    return { name, error: `启动失败：${e.message}` };
  }

  try {
    await b.cdp("Page.enable");
    await b.cdp("Runtime.enable");
    /* 按角色换账号：admin 三页用学生 token 会被重定向到 /forbidden。
     * 历史报告里那三页一直是「0 违规」，实际量的是 403 页。 */
    const role = roleFor(page === "root" ? "/" : `/${page}`);
    await b.login(role === "member" ? token : await tokenFor(role));
    await b.cdp("Runtime.evaluate", {
      expression: `location.replace(${JSON.stringify(url)})`,
    });
    await sleep(4200);
    await b.cdp("Runtime.evaluate", { expression: WAIT_READY, awaitPromise: true });
    await sleep(600);

    const path = await b.evaluate("location.pathname", { awaitPromise: false });
    /* 断言落点。原来只把这个值打印出来，不做判断 —— 于是「量到 403 页」
     * 与「量到目标页」在输出里长得一样，只有 path 列不同，而没人会逐行核对。 */
    const want = page === "root" ? "/" : `/${page}`;
    if (path !== want) {
      return { name, path, error: `导航没落到 ${want}（当前 ${path}）——本次结果不可信`, total: null };
    }
    const raw = await b.evaluate(AUDIT_FN, { awaitPromise: false });
    let list = [];
    try {
      list = JSON.parse(raw);
    } catch {
      list = [];
    }

  const agg = new Map();
  for (const v of list) {
    const k = `${v.type}|${v.cls}`;
    if (!agg.has(k)) agg.set(k, { type: v.type, cls: v.cls, count: 0, detail: v.detail });
    agg.get(k).count++;
  }
    return {
      name,
      path,
      total: list.length,
      groups: [...agg.values()].sort((a, bb) => bb.count - a.count),
    };
  } finally {
    await b.close();
  }
}

console.log(`皮肤口径：${SKIN}（圆角允许 ${RULES.auditRadiusAllowed.join(" / ")}）`);

const results = [];
for (const p of pages) {
  const r = await auditPage(p);
  results.push(r);
  console.log(`${(r.name || p).padEnd(18)} ${String(r.total ?? "ERR").padStart(4)}  ${r.path || r.error || ""}`);
  if (r.groups) {
    for (const g of r.groups.slice(0, 8)) {
      console.log(`    ${g.type.padEnd(7)} ${String(g.count).padStart(3)}×  ${g.cls}   ${g.detail}`);
    }
  }
}

if (outJson) writeFileSync(outJson, JSON.stringify(results, null, 2));
console.log("\n合计违规:", results.reduce((s, r) => s + (r.total || 0), 0));
