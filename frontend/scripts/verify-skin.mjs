#!/usr/bin/env node
/**
 * 皮肤合规口径（M6，2026-12-13）：判「换皮肤有没有把刻意设计的区分度压平」。
 *
 * ## 为什么需要它
 *
 * `styles/skin/blue.css` 有 1397 行覆盖，改一处很容易连带压掉别处。
 * 三类事故**都不报错、截图也看不出来**：
 *
 *   1. **文字层级塌陷** —— 把 `--ink-600` 改成 `--ink-900`，
 *      正文与标题变成同一个颜色。截图上看「都挺清楚」，但层级没了
 *   2. **语义色变中性** —— 把 `--seal`（印章红）改成灰，危险提示不再"扎眼"。
 *      它是 `danger` 用的色，压平了用户就看不见警报
 *   3. **表面与底色重合** —— 卡片白与页面底同色，卡片边界消失
 *      （投影仪 / 低亮度屏上尤其明显，而那正是答辩现场的设备）
 *
 * 这三种**只能靠数值判**：52 张截图里 8px 与 0 都分不出，颜色差 3% 更看不出。
 * 而 `getComputedStyle` 是确定的。
 *
 * ## 判据是「相对关系」，不是绝对值
 *
 * 判相对关系而不是写死 `#4a5568`，是为了**允许正当改色**：
 * 换一版更漂亮的蓝、把 ink 整体调深，只要层级还在，就不该红。
 * 写死绝对值的话每次调色都要改脚本，久了没人维护，最后被 `--no-verify` 绕过。
 *
 * 阈值在 `scripts/skin-rules.json` 的 `contrast.floors` 里
 * （与 `verify:radius` 同一约定：口径进配置，逻辑留代码）。
 *
 * ## 两套皮肤都要跑，一次运行跑完（⚠️ 2026-12-19 起：只跑 blue）
 *
 * 只跑 blue 会漏掉「blue 改了但 paper 没改」这类不一致 ——
 * 但 2026-12-19 好用化改造批次 0 / X0-2 拍板：**只维护 blue，paper 不再维护（坏了不修）**。
 * 所以 `skin-rules.json` 的 `contrast.skins` 改成 `["blue"]`，本脚本只断言 blue。
 * paper 那套配置（allowedRadius 等）留在 json 里不动，但不再被检查。
 *
 * ## 用法
 *
 *   npm run verify:skin
 *
 * 需要后端在 8000 跑、Edge 可用。
 * 脚本自己登录演示账号（`member-a`）；要换账号就传 `SCIA_TOKEN=<token>`。
 */
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
/** 固定 profile：不固定的话每次跑都在 Temp 里新建一个 `edge-*` 目录。
 *  实测堆到 439 个之后 Edge 冷启动要 40 秒，脚本被 SIGTERM 杀掉，
 *  看起来像「页面坏了」—— 那是最难查的一类假失败。 */
const PROFILE = join(tmpdir(), "edge-verify-skin");
/** 端口必须与其它脚本错开（`verify-style-dom` 用 9401），否则抢不到
 *  调试端口时会连到**另一个实例的页面**，量到的不是这次导航的页面。 */
const PORT = 9411;
const BASE = "http://127.0.0.1:8000";

/** 演示账号。与 `_工作区/_tool/_accounts.mjs` 同一份口径（那边是探针工具，
 *  不在 npm 脚本的依赖范围里，所以这里重写一份，改密码时两处都要动）。 */
const DEMO = { email: "member-a@imut.edu.cn", password: "Scia-A-2026" };

/** 取值的 CSS 变量 → 脚本内短名。改名要同时改这里和下面的 `floors` 说明。 */
const TOKENS = {
  ink900: "--ink-900",
  ink600: "--ink-600",
  ink400: "--ink-400",
  bg: "--scia-bg",
  surface: "--scia-surface",
  seal: "--seal",
  primary: "--scia-primary",
};

const RULES_PATH = join(fileURLToPath(new URL(".", import.meta.url)), "skin-rules.json");
let CONTRAST;
try {
  CONTRAST = JSON.parse(readFileSync(RULES_PATH, "utf8")).contrast;
} catch (e) {
  console.error(`✗ 读不到皮肤口径：${RULES_PATH}\n  ${e.message}`);
  process.exit(2);
}
if (!CONTRAST || !CONTRAST.floors) {
  console.error("✗ skin-rules.json 里没有 contrast.floors 这一节（M6 加的口径）");
  process.exit(2);
}
const F = CONTRAST.floors;
// 2026-12-19：只保 blue（批次 0 / X0-2）—— 缺省值也跟着改成 ["blue"]
const SKINS = CONTRAST.skins ?? ["blue"];
const PROBE_PAGE = CONTRAST.probePage ?? "/library";

/* ---------------- 颜色工具（在 Node 侧算，不依赖页面） ---------------- */

/** `rgb(1,2,3)` / `rgba(1,2,3,0.5)` / `#101828` → [r,g,b]。解析失败返回 null。 */
function parseColor(raw) {
  if (!raw) return null;
  const s = String(raw).trim();
  const hex = s.match(/^#([0-9a-f]{6})$/i);
  if (hex) {
    const n = parseInt(hex[1], 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  const rgb = s.match(/^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i);
  if (rgb) return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])];
  return null;
}

/** WCAG 相对亮度。 */
function luminance([r, g, b]) {
  const f = (v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

/** 对比度（1.0 – 21.0）。两边相同返回 1。 */
function contrast(a, b) {
  const la = luminance(a);
  const lb = luminance(b);
  const [hi, lo] = la > lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

/** HSL 饱和度（0–1）。用来判「这个颜色还是不是有彩色」。 */
function saturation([r, g, b]) {
  const max = Math.max(r, g, b) / 255;
  const min = Math.min(r, g, b) / 255;
  if (max === min) return 0;
  const l = (max + min) / 2;
  return l > 0.5 ? (max - min) / (2 - max - min) : (max - min) / (max + min);
}

/**
 * 简化色差：RGB 欧氏距离 / √3，归一到 0–255。
 *
 * 不用完整 CIEDE2000：这里只需要「两个色是否明显不同」这一个判断，
 * 而 ΔE 的精细差异只在阈值附近才重要 —— 阈值 12 离"看起来一样"很远。
 */
function colorDistance(a, b) {
  return Math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) / Math.sqrt(3);
}

/* ---------------- 判据 ---------------- */

/**
 * `desc` 会在失败时打出来 —— 让人知道这条为什么存在，
 * 而不是看到「0.98 < 1.20」自己去猜该改哪里。
 */
const CHECKS = [
  {
    name: "标题 vs 正文",
    desc: "标题必须比正文重，否则层级塌陷（截图上都清楚，但重点没了）",
    value: (t) => contrast(t.ink900, t.ink600),
    min: F.headingVsBody,
    fmt: (v) => `${v.toFixed(2)}:1`,
  },
  {
    name: "正文 vs 弱化",
    desc: "次要信息（时间戳、提示）必须比正文淡，否则页面没有主次",
    value: (t) => contrast(t.ink600, t.ink400),
    min: F.bodyVsMuted,
    fmt: (v) => `${v.toFixed(2)}:1`,
  },
  {
    name: "正文 vs 页面底",
    desc: "WCAG AA 正文可读性下限",
    value: (t) => contrast(t.ink600, t.bg),
    min: F.bodyVsBg,
    fmt: (v) => `${v.toFixed(2)}:1`,
  },
  {
    name: "卡片 vs 页面底",
    desc: "卡片边界要能看出来（低亮度屏 / 投影仪上低于阈值就消失）",
    value: (t) => contrast(t.surface, t.bg),
    min: F.cardVsBg,
    fmt: (v) => `${v.toFixed(3)}:1`,
  },
  {
    name: "seal 饱和度",
    desc: "印章红是危险 / 强调色，变灰了用户看不见警报",
    value: (t) => saturation(t.seal),
    min: F.sealSaturation,
    fmt: (v) => `${(v * 100).toFixed(0)}%`,
  },
  {
    name: "主色 vs 正文",
    desc: "链接和主按钮不能和正文一个颜色（平了就分不出哪里可点）",
    value: (t) => colorDistance(t.primary, t.ink600),
    min: F.primaryVsBody,
    fmt: (v) => `Δ${v.toFixed(0)}`,
  },
];

/* ---------------- 登录 ---------------- */

async function fetchToken() {
  if (process.env.SCIA_TOKEN) return process.env.SCIA_TOKEN;
  let r;
  try {
    r = await fetch(`${BASE}/api/v1/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(DEMO),
    });
  } catch (e) {
    // 后端没在跑时，`fetch` 抛的是 `ECONNREFUSED` —— 不说清楚会被当成脚本 bug
    console.error(`✗ 连不上后端 ${BASE}（${e.cause?.code ?? e.message}）`);
    console.error("  先启动后端：cd backend && python -m uvicorn app.main:app --port 8000");
    process.exit(2);
  }
  if (!r.ok) {
    console.error(`✗ 演示账号登录失败：HTTP ${r.status}（${DEMO.email}）`);
    console.error("  账号密码变了就改脚本里的 DEMO，或传 SCIA_TOKEN=<token>");
    process.exit(2);
  }
  return (await r.json()).access_token;
}

/* ---------------- 浏览器（自包含 CDP，与 verify-style-dom 同套路） ---------------- */

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function open() {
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
    { stdio: "ignore" },
  );
  // 启动失败不能静默：spawn 的 error 事件不处理会变成未捕获异常，
  // 而 stdout 上什么都没提示，看起来像「脚本卡住」
  child.on("error", (e) => {
    console.error(`✗ 拉不起 Edge：${EDGE}\n  ${e.message}`);
    process.exit(2);
  });

  let up = false;
  for (let i = 0; i < 60; i++) {
    await sleep(300);
    try {
      if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) {
        up = true;
        break;
      }
    } catch {
      /* 还没起来 */
    }
  }
  if (!up) {
    console.error(`✗ Edge 调试端口 ${PORT} 18 秒内没起来`);
    process.exit(2);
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

  const evaluate = async (expression) => {
    const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (r?.exceptionDetails) {
      throw new Error(`页面里执行出错：${r.exceptionDetails.exception?.description ?? ""}`);
    }
    return r?.result?.value;
  };

  await cdp("Page.enable");
  await cdp("Runtime.enable");

  return { cdp, evaluate, close: () => ws.close() };
}

/* ---------------- 执行 ---------------- */

const token = await fetchToken();
let failed = 0;
let total = 0;

const b = await open();
try {
  for (const skin of SKINS) {
    // 顺序很重要：**先在同一源上写 localStorage，再导航**。
    // localStorage 按源隔离：若在 `about:blank` 上写，写的是 about:blank 的存储，
    // 换到 127.0.0.1 读不到 —— 等于什么都没写，而且不报错（最容易假绿的一种）。
    // 先导航到 /login 拿到 127.0.0.1 这个源，写值，再去目标页 —— main.ts
    // 在 mount 前读 `scia_skin`，顺序天然正确。
    await b.cdp("Page.navigate", { url: `${BASE}/login` });
    await sleep(1400);
    await b.evaluate(`
      (() => {
        localStorage.setItem("scia_access_token", ${JSON.stringify(token)});
        localStorage.setItem("scia_skin", ${JSON.stringify(skin)});
        return true;
      })()
    `);
    await b.cdp("Page.navigate", { url: `${BASE}${PROBE_PAGE}` });
    await sleep(2600);

    const raw = await b.evaluate(`
      (() => {
        const cs = getComputedStyle(document.documentElement);
        const out = {
          skin: document.documentElement.dataset.skin || "(none)",
          h1: (document.querySelector("h1")?.textContent || "").trim().slice(0, 24),
          path: location.pathname,
        };
        ${Object.entries(TOKENS)
          .map(([k, v]) => `out[${JSON.stringify(k)}] = cs.getPropertyValue(${JSON.stringify(v)}).trim();`)
          .join("\n        ")}
        return out;
      })()
    `);

    console.log(`\n=== 皮肤 ${skin}（实际 data-skin="${raw.skin}"，落点 ${raw.path}）===`);

    // 落点与皮肤都必须断言。否则量到 403 页 / 另一套皮肤时**所有判据都会通过**，
    // 那是假绿 —— 比报错危险得多（`_accounts.mjs` 记过 3 页量到 /forbidden 的事）。
    if (raw.path === "/forbidden") {
      console.log("  ✗ 被重定向到 /forbidden —— 量到的不是目标页，本次结果不可信");
      failed += CHECKS.length;
      total += CHECKS.length;
      continue;
    }
    if (raw.skin !== skin) {
      console.log(`  ✗ 皮肤没切过去（期望 ${skin}，实际 ${raw.skin}），本次结果不可信`);
      failed += CHECKS.length;
      total += CHECKS.length;
      continue;
    }

    // 解析成数值，缺一个就整条判失败（不要静默跳过 —— 变量改名了必须知道）
    const vals = {};
    const missing = [];
    for (const [k, cssName] of Object.entries(TOKENS)) {
      const parsed = parseColor(raw[k]);
      if (parsed) vals[k] = parsed;
      else missing.push(`${cssName}="${raw[k]}"`);
    }
    if (missing.length) {
      console.log(`  ✗ 这些变量取不到或不认识：${missing.join(", ")}`);
      console.log("    变量改名了就改本脚本的 TOKENS（否则这几条永远判不了）");
      failed += CHECKS.length;
      total += CHECKS.length;
      continue;
    }

    for (const check of CHECKS) {
      total++;
      const v = check.value(vals);
      if (v >= check.min) {
        console.log(`  ✓ ${check.name.padEnd(14)} ${check.fmt(v).padStart(9)}  (≥ ${check.min})`);
      } else {
        failed++;
        console.log(`  ✗ ${check.name.padEnd(14)} ${check.fmt(v).padStart(9)}  (需 ≥ ${check.min})`);
        console.log(`      ${check.desc}`);
      }
    }
  }
} finally {
  b.close();
}

console.log(
  `\n${total - failed}/${total} 通过` +
    (failed === 0
      ? " —— 皮肤没压掉刻意设计的区分度"
      : `，${failed} 项不达标 —— 改 skin/*.css 时把某处区分度压平了`),
);
process.exit(failed === 0 ? 0 : 1);
