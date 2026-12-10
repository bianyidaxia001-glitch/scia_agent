/**
 * 课题切换端到端（B2-11 / B2-12）。
 *
 * 判据：
 *  ① 顶栏有「全部课题」切换器
 *  ② 切到「材料」后，5 个模块的条数都变小
 *  ③ 刷新后仍是「材料」（持久化）
 *  ④ 切到某课题、列表为空时，空态文案指路（B2-12）
 */
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";

const EDGE = "C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const token = process.argv[2];
const PORT = 9660 + Math.floor(Math.random() * 30);
const RUN = Date.now().toString(36);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars","--no-first-run",
  `--remote-debugging-port=${PORT}`,"--window-size=1440,900",
  `--user-data-dir=C://Users//Huajixia-Li//AppData//Local//Temp//edge-pj-${Date.now()}`], { stdio: "ignore" });
for (let i = 0; i < 60; i++) { await sleep(300); try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {} }

const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(x => x.type === "page");
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => { const i = id++; ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise(res => { const h = e => { const d = JSON.parse(e.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } }; ws.addEventListener("message", h); }); };

await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1600);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });
await cdp("Runtime.evaluate", { expression: `location.replace("http://127.0.0.1:8000/reviews")` });
await sleep(5200);

/**
 * 求值并尽量结构化。
 *
 * **必须区分「字符串结果」与「对象结果」**：第一版对所有结果都 `JSON.parse`，
 * 于是 `"材料 · 增材制造"` 解析失败 → 返回 `{error}` 对象 → 插进模板字符串
 * 变成 `[object Object]`。我差点把它当成产品的 bug 去排查 store。
 * 这类「探针自己的 bug 伪装成产品 bug」最费时间。
 */
const evalJson = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) return { error: String(r.exceptionDetails.exception?.description || "").split("\n")[0] };
  const v = r.result.value;
  if (typeof v !== "string") return v; // 对象/数字/布尔：CDP 已结构化
  // 字符串：可能是「表达式返回的 JSON 文本」，也可能就是纯文本。
  // 先试 parse，失败才当纯文本 —— 顺序不能反（反了就把 JSON 文本当字符串返回，
  // 调用方 `x.exists` 全是 undefined）。
  try {
    return JSON.parse(v);
  } catch {
    return v;
  }
};

// ① 切换器存在
const switcher = await evalJson(`(() => {
  const el = document.querySelector(".proj-switch");
  if (!el) return JSON.stringify({ exists: false });
  return JSON.stringify({ exists: true, label: el.querySelector(".proj-switch__label")?.textContent?.trim() || "" });
})()`);
console.log("① 顶栏切换器:", switcher.exists ? `✓ 「${switcher.label}」` : "✗ 找不到");

// 读当前列表条数
/**
 * 数综述列表的行数。
 *
 * 用 `.table-clickable` 这个类定位 —— 综述页有两张 el-table
 * （检索命中 + 综述列表），只按 `.el-table__body tr` 数会数错。
 */
/**
 * 读综述列表的**内容**（不只是行数）。
 *
 * 为什么不数行：表格设了 `max-height: 320`，行数恒为可见 6 行左右 ——
 * 过滤前后都是 6，看不出变化。真正要断的是「列表里的标题换了」。
 */
const readList = async () => await evalJson(`(() => {
  const t = document.querySelector(".table-clickable");
  if (!t) return JSON.stringify({ titles: [], n: -1 });
  const titles = [...t.querySelectorAll(".el-table__body tbody tr")]
    .map(tr => (tr.querySelector("td")?.textContent || "").trim().slice(0, 28))
    .filter(Boolean);
  return JSON.stringify({ titles, n: titles.length });
})()`);

const before = await readList();
console.log("   全部课题下列表:", before.n, "行 /", before.titles.slice(0, 3).join(" | "));

// ② 点开下拉、选「材料」
const sw = await evalJson(`(() => {
  const el = document.querySelector(".proj-switch");
  const r = el.getBoundingClientRect();
  return JSON.stringify({ x: Math.round(r.left + r.width/2), y: Math.round(r.top + r.height/2) });
})()`);
for (const type of ["mousePressed","mouseReleased"]) await cdp("Input.dispatchMouseEvent", { type, x: sw.x, y: sw.y, button: "left", clickCount: 1 });
await sleep(900);

const menu = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".el-dropdown-menu__item")];
  const mats = items.find(x => /未分类/.test(x.textContent || ""));
  if (!mats) return JSON.stringify({ ok:false, items: items.map(i=>(i.textContent||"").replace(/\\s+/g," ").trim()).slice(0,8) });
  const r = mats.getBoundingClientRect();
  return JSON.stringify({ ok:true, x: Math.round(r.left + r.width/2), y: Math.round(r.top + r.height/2), text: (mats.textContent||"").replace(/\\s+/g," ").trim() });
})()`);
if (!menu.ok) { console.log("② 下拉项:", "✗", JSON.stringify(menu.items)); }
else {
  console.log("② 选中下拉项:", menu.text);
  for (const type of ["mousePressed","mouseReleased"]) await cdp("Input.dispatchMouseEvent", { type, x: menu.x, y: menu.y, button: "left", clickCount: 1 });
  await sleep(2600);
  const after = await readList();
  const nowLabel = await evalJson(`document.querySelector(".proj-switch__label")?.textContent?.trim() || ""`);
  const dump = await evalJson(`(() => {
    let st = null;
    try {
      const app = document.querySelector("#app").__vue_app__;
      const s = app.config.globalProperties.$pinia.state.value.project;
      st = { mode: s.mode, current: JSON.parse(JSON.stringify(s.current || null)),
             firstProject: s.projects[0] ? { name: s.projects[0].name, type: typeof s.projects[0].name } : null };
    } catch (e) { st = { err: String(e) }; }
    let getterVal = null, getterType = null;
    try {
      const app = document.querySelector("#app").__vue_app__;
      const pinia = app.config.globalProperties.$pinia;
      // 通过 _s 拿 store 实例（Pinia 把 store 存在 pinia._s Map 里）
      const inst = pinia._s.get("project");
      const v = inst.label;
      getterType = typeof v + (v && v.constructor ? ":" + v.constructor.name : "");
      getterVal = typeof v === "object" ? JSON.stringify(v) : String(v);
    } catch (e) { getterVal = "ERR " + String(e); }
    // 数一下有几个切换器
    const all = [...document.querySelectorAll(".proj-switch")].map(el => ({
      label: el.querySelector(".proj-switch__label")?.textContent?.trim(),
      visible: el.getBoundingClientRect().height > 0,
    }));
    return JSON.stringify({ ls: localStorage.getItem("scia_current_project"), store: st, getterType, getterVal, switchers: all });
  })()`);
  console.log("   诊断:", JSON.stringify(dump));
  console.log(`   切后标签「${nowLabel}」，列表 ${before.n} → ${after.n} 行`);
  console.log("   切后前 3 行:", after.titles.slice(0, 3).join(" | "));
  // B2-12：空态要说清「为什么空」并指路
  const empty = await evalJson(`(() => {
    const el = document.querySelector(".table-clickable");
    if (!el) return JSON.stringify({ found: false });
    const txt = (el.textContent || "").replace(/\\s+/g, " ").trim();
    const m = txt.match(/(未分类里还没有[^。]*|「[^」]*」下还没有[^。]*|还没有[^。，]{0,12})/);
    return JSON.stringify({ found: /还没有/.test(txt), snippet: m ? m[0] : "", hasGuide: /顶栏|切回/.test(txt) });
  })()`);
  console.log("   B2-12 空态:", JSON.stringify(empty));
  const shot = await cdp("Page.captureScreenshot", { format: "png" });
  writeFileSync(`_shot_project_${RUN}.png`, Buffer.from(shot.data, "base64"));
  console.log(`   截图: _shot_project_${RUN}.png`);

  // ③ 刷新后保持
  await cdp("Page.reload");
  await sleep(5000);
  const persisted = await evalJson(`document.querySelector(".proj-switch__label")?.textContent?.trim() || ""`);
  console.log("③ 刷新后标签:", persisted === nowLabel ? `✓ 「${persisted}」` : `✗ 变成「${persisted}」`);
  const afterReload = await readList();
  const same = JSON.stringify(afterReload.titles) === JSON.stringify(after.titles);
  console.log("   刷新后列表:", afterReload.n, "行", same ? "✓ 内容一致" : "✗ 内容不一致");
}

ws.close(); child.kill();
process.exit(0);
