/**
 * 单元素诊断：打印默认 / hover / focus-visible 的完整计算值，
 * 并列出「命中该元素且声明了 background-color / color」的 CSS 规则（带来源文件）。
 *
 * 用法：node _diag.mjs <token> <page> <selector>
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const BASE = "http://127.0.0.1:8000";
const PORT = 9413;

const [token, page, selector] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = spawn(EDGE, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
  `--remote-debugging-port=${PORT}`, "--window-size=1440,900", `--user-data-dir=${PROFILE}`,
], { stdio: "ignore" });
for (let i = 0; i < 80; i++) {
  await sleep(300);
  try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {}
}

let id = 1, ws;
const waiters = new Map();
const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find((x) => x.type === "page");
ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
ws.addEventListener("message", (e) => {
  const d = JSON.parse(e.data);
  const w = d.id && waiters.get(d.id);
  if (!w) return;
  waiters.delete(d.id);
  d.error ? w.rej(new Error(d.error.message)) : w.res(d.result);
});
const cdp = (method, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method, params }));
  return new Promise((res, rej) => waiters.set(i, { res, rej }));
};
const evalJS = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
  return r.result.value;
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("DOM.enable");
await cdp("CSS.enable");

await cdp("Page.navigate", { url: `${BASE}/login` });
await sleep(1100);
await evalJS(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`);
await cdp("Page.navigate", { url: `${BASE}/${page === "root" ? "" : page}` });
await sleep(4600);

const ok = await evalJS(`(() => {
  const e = document.querySelector(${JSON.stringify(selector)});
  if (!e) return false;
  e.setAttribute("data-diag", "1");
  return true;
})()`);
if (!ok) { console.log("找不到元素:", selector); process.exit(1); }

const SNAP = `(() => {
  const e = document.querySelector("[data-diag]");
  const cs = getComputedStyle(e);
  const own = (k) => cs.getPropertyValue(k);
  return {
    bg: own("background-color"), color: own("color"),
    bc: own("border-color"), shadow: own("box-shadow"),
    oc: own("outline-color"), ow: own("outline-width"), os: own("outline-style"), oo: own("outline-offset"),
    vHoverBg: own("--el-button-hover-bg-color") || "(未定义)",
    vBg: own("--el-button-bg-color") || "(未定义)",
    vHoverText: own("--el-button-hover-text-color") || "(未定义)",
  };
})()`;

const dict = await evalJS(SNAP);
console.log("默认  ", JSON.stringify(dict, null, 1));

const doc = await cdp("DOM.getDocument", { depth: -1 });
const q = await cdp("DOM.querySelector", { nodeId: doc.root.nodeId, selector: "[data-diag]" });

await cdp("CSS.forcePseudoState", { nodeId: q.nodeId, forcedPseudoClasses: ["hover"] });
const hov = await evalJS(SNAP);
console.log("hover ", JSON.stringify(hov, null, 1));

await cdp("CSS.forcePseudoState", { nodeId: q.nodeId, forcedPseudoClasses: ["focus-visible"] });
const foc = await evalJS(SNAP);
console.log("focus ", JSON.stringify(foc, null, 1));

// 列出命中元素、声明了 background-color / color / outline 的规则
const ms = await cdp("CSS.getMatchedStylesForNode", { nodeId: q.nodeId });
const hits = [];
for (const m of ms.matchedCSSRules ?? []) {
  const sel = m.rule.selectorList.text;
  for (const p of m.rule.style.cssProperties ?? []) {
    if (!["background-color", "color", "background", "outline", "outline-color", "box-shadow"].includes(p.name)) continue;
    if (!p.value) continue;
    hits.push(`${(m.rule.origin || "").padEnd(8)} ${sel.slice(0, 50).padEnd(52)} ${p.name}: ${p.value.slice(0, 40)}`);
  }
}
console.log("\n命中规则（声明了背景/文字/焦点）:");
for (const h of hits.slice(0, 40)) console.log("  " + h);

await cdp("CSS.forcePseudoState", { nodeId: q.nodeId, forcedPseudoClasses: [] });
ws.close();
browser.kill();
