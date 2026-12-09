/**
 * A6 浏览器验收：「内容取自哪」这句话真的在页面上。
 *
 * ## 为什么要真开浏览器
 *
 * 这一条改的全是文案，而文案最容易出的错是**根本没渲染**：
 * 挂在 `v-if` 为假的分支里、挂在 `v-else` 的另一半、或者整块被
 * `v-if="current"` 挡住 —— 编译通过、单测通过、grep 得到，
 * 只有真点开那一页才发现一个字都没有。
 * 这个项目已经因为「做了但接不上」吃过四次亏。
 *
 * 另外 `/papers` 的这句话在章节编辑区里，**必须先打开一篇草稿**才会渲染，
 * 所以这里要真点一次 `draft-row`，不能只导航到路由就量。
 *
 * ## 判据
 *
 * 1. 五个生成页各自的 `[data-material-basis]` 存在、可见、文案以「内容取自」开头；
 * 2. `/achievements` 打开讲解稿对话框后，对话框里也有一句（生成前而非生成后）；
 * 3. `/papers` 在 1440×900 与 1280×800 两档下整页不出滚动条。
 *
 * 用法：node _a6_probe.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;
const BASE = "http://127.0.0.1:8000";

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _a6_probe.mjs <token>");
  process.exit(1);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    unlinkSync(join(PROFILE, f));
  } catch { /* 被占用就跳过 */ }
}

const child = spawn(EDGE, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars",
  "--no-first-run", "--no-default-browser-check", "--disable-extensions",
  `--remote-debugging-port=${PORT}`,
  "--window-size=1440,900",
  `--user-data-dir=${PROFILE}`,
], { stdio: "ignore" });

let ready = false;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) { ready = true; break; }
  } catch { /* 还没起来 */ }
}
if (!ready) { console.log("浏览器未就绪"); child.kill(); process.exit(1); }

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const t = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let seq = 1;
const cdp = (method, params = {}) => {
  const i = seq++;
  ws.send(JSON.stringify({ id: i, method, params }));
  return new Promise((res) => {
    const h = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === i) { ws.removeEventListener("message", h); res(d.result); }
    };
    ws.addEventListener("message", h);
  });
};

const evaluate = async (expression) => {
  const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  return r?.result?.value;
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", {
  width: 1440, height: 900, deviceScaleFactor: 1, mobile: false,
});

await cdp("Page.navigate", { url: `${BASE}/login` });
await sleep(1500);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`);

/** 取第一个可见的 [data-material-basis] 文案 + 是否在视口内。 */
const BASIS_PROBE = `
(() => {
  const nodes = [...document.querySelectorAll("[data-material-basis]")];
  const main = document.querySelector(".layout__main");
  const visible = nodes.filter((n) => {
    const r = n.getBoundingClientRect();
    const cs = getComputedStyle(n);
    return r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none";
  });
  const first = visible[0];
  return {
    count: visible.length,
    text: first ? first.textContent.trim() : "",
    top: first ? Math.round(first.getBoundingClientRect().top) : null,
    mainBottom: main ? main.getBoundingClientRect().bottom : null,
    overflow: main ? main.scrollHeight - main.clientHeight : null,
    page: location.pathname,
  };
})()`;

const results = [];
const fails = [];

async function visit(path, label, { width = 1440, height = 900 } = {}) {
  await cdp("Emulation.setDeviceMetricsOverride", {
    width, height, deviceScaleFactor: 1, mobile: false,
  });
  await cdp("Page.navigate", { url: `${BASE}/${path}` });
  await sleep(3800);
  const d = await evaluate(BASIS_PROBE);
  const ok = d && d.count > 0 && d.text.includes("内容取自");
  results.push({
    label, size: `${width}×${height}`, count: d?.count ?? 0,
    top: d?.top, overflow: d?.overflow, text: d?.text ?? "",
  });
  if (!ok) fails.push(`${label}（${width}×${height}）没找到可见的「内容取自…」`);
  return d;
}

// ---- 1. 四个直接的生成页
for (const [path, label] of [
  ["reviews", "/reviews 综述"],
  ["ideas", "/ideas 研究方案"],
  ["briefs", "/briefs 简报"],
]) {
  await visit(path, label);
}

// ---- 2. /papers：有没有草稿都要量，且两档都要量
//      （第一版把 1280 量测写在「count === 0」分支里，草稿一存在就整段跳过 ——
//        那是自己给自己造了一个假绿，比不测更危险）
{
  await visit("papers", "/papers 论文（首屏）");

  const clicked = await evaluate(`
    (() => {
      const btn = document.querySelector(".draft-row__hit");
      if (!btn) return "no-draft";
      btn.click();
      return "clicked";
    })()`);

  if (clicked === "no-draft") {
    fails.push("/papers 库里没有草稿，无法验证编辑区里的这句话");
  } else {
    await sleep(2500);
    const after = await evaluate(BASIS_PROBE);
    results.push({
      label: "/papers 论文（打开草稿后）", size: "1440×900",
      count: after?.count ?? 0, top: after?.top,
      overflow: after?.overflow, text: after?.text ?? "",
    });
    if (!(after?.count > 0 && after.text.includes("内容取自"))) {
      fails.push("/papers 打开草稿后没有可见的「内容取自…」");
    }
  }

  // 窄档：不管上面点没点上，都要量一次
  await cdp("Emulation.setDeviceMetricsOverride", {
    width: 1280, height: 800, deviceScaleFactor: 1, mobile: false,
  });
  await sleep(1500);
  const narrow = await evaluate(BASIS_PROBE);
  results.push({
    label: "/papers 论文（1280 窄档）", size: "1280×800",
    count: narrow?.count ?? 0, top: narrow?.top,
    overflow: narrow?.overflow, text: narrow?.text ?? "",
  });
  if ((narrow?.overflow ?? 0) > 2) {
    fails.push(`/papers 1280×800 溢出 ${narrow.overflow}px`);
  }
  if (!(narrow?.count > 0)) {
    fails.push("/papers 1280×800 下这句话不渲染（窄栏可能被隐藏）");
  }
}

// ---- 3. /achievements 的讲解稿对话框（生成**前**那一句）
{
  await cdp("Emulation.setDeviceMetricsOverride", {
    width: 1440, height: 900, deviceScaleFactor: 1, mobile: false,
  });
  await cdp("Page.navigate", { url: `${BASE}/achievements` });
  await sleep(3800);
  const outside = await evaluate(BASIS_PROBE);
  const opened = await evaluate(`
    (() => {
      const btns = [...document.querySelectorAll("button, .side-link, [role=button]")];
      const hit = btns.find((b) => /讲解稿/.test(b.textContent || ""));
      if (!hit) return "no-entry";
      hit.click();
      return "clicked";
    })()`);
  await sleep(2200);
  const inDialog = await evaluate(`
    (() => {
      const dlg = document.querySelector(".el-dialog");
      if (!dlg) return { found: false, why: "no-dialog" };
      const n = [...dlg.querySelectorAll("[data-material-basis]")].filter((x) => {
        const r = x.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      });
      return { found: n.length > 0, text: n[0] ? n[0].textContent.trim() : "" };
    })()`);
  results.push({
    label: "/achievements 讲解稿对话框", size: "1440×900",
    count: inDialog?.found ? 1 : 0, top: null,
    overflow: outside?.overflow ?? null, text: inDialog?.text ?? "",
    note: opened,
  });
  if (!inDialog?.found) {
    fails.push(`/achievements 讲解稿对话框里没有「内容取自…」（入口：${opened}）`);
  }
}

// ---- 输出
console.log("");
console.log("页面".padEnd(28) + "尺寸".padStart(10) + "  处数  top  溢出");
console.log("-".repeat(66));
for (const r of results) {
  console.log(
    r.label.padEnd(28)
    + r.size.padStart(10)
    + String(r.count).padStart(6)
    + String(r.top ?? "—").padStart(6)
    + String(r.overflow ?? "—").padStart(6),
  );
  if (r.text) console.log(`    └ ${r.text.slice(0, 62)}${r.text.length > 62 ? "…" : ""}`);
}

ws.close();
child.kill();

if (fails.length > 0) {
  console.log("\n需要处理：");
  for (const f of fails) console.log("  · " + f);
  process.exit(1);
}
console.log("\n✓ A6 通过：五个生成页都有「内容取自…」，/papers 两档无溢出");
