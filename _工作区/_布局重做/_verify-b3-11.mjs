/**
 * B3-11 验收：检索框自动补全 `/library/suggest`。
 *
 * ## 判据（计划表原话）
 *
 * 「只搜 title + authors_text；返回 `{id,title,year}`；输入 2 字返回 ≤8 条，P95 < 200ms」
 *
 * ## 四句判据之外还要验什么
 *
 * | 项 | 不验会怎样 |
 * |---|---|
 * | 前缀候选排在中段命中之前 | 打「激光」时最像的那篇排到第五位，用户以为补全没用 |
 * | 同一篇不重复出现 | 前缀段与子串段各命中一次，候选从 8 条降到 7 条 |
 * | `%%` 只回 0 条 | 通配符没转义时前缀段变成「任意开头」→ 回满 8 条，看着像「补全很准」 |
 * | 1 个字不发请求 | 每敲一个字打一次接口，输入法组词时更凶 |
 * | 下拉不被面容器裁掉 | `.face-body` 是 `overflow:hidden`，不 teleport 就少半截 |
 *
 * 用法：node _verify-b3-11.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const SUGGEST = `${BASE}/library/suggest`;
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-b3-11.mjs <token>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const H = { Authorization: `Bearer ${token}` };

async function suggest(q, extra = {}) {
  const url = new URL(SUGGEST);
  url.searchParams.set("q", q);
  for (const [k, v] of Object.entries(extra)) url.searchParams.set(k, String(v));
  const resp = await fetch(url, { headers: H });
  if (!resp.ok) throw new Error(`补全失败 ${resp.status} ${await resp.text()}`);
  return (await resp.json()).items;
}

/* ---------------- ① 形状与条数 ---------------- */

const base = await suggest("激光");
check("2 字能返回候选", base.length > 0, `${base.length} 条`);
check("条数 ≤ 8", base.length <= 8, `${base.length} 条`);
check(
  "字段只有 id / title / year",
  base.every((item) => JSON.stringify(Object.keys(item).sort()) === '["id","title","year"]'),
  Object.keys(base[0] ?? {}).join("/"),
);
check(
  "候选的标题或作者确实含关键词",
  base.every(
    (item) => item.title.includes("激光") || item.title.toLowerCase().includes("laser"),
  ),
  base[0]?.title?.slice(0, 24) ?? "",
);

const one = await suggest("激");
check("1 个字返回空表（且不是报错）", one.length === 0, `${one.length} 条`);

// limit 是**上限**不是「必须给这么多」：演示库里「激光」只有 2 条，
// 断言写成 ===3 会把「本来就不足」误判成「limit 没生效」
const limited = await suggest("激光", { limit: 3 });
check(
  "limit 被遵守（取上限与实际条数的较小值）",
  limited.length === Math.min(3, base.length),
  `${limited.length} 条（上限 3 / 命中共 ${base.length}）`,
);
const limited1 = await suggest("金融", { limit: 1 });
check("limit=1 只回 1 条", limited1.length === 1, `${limited1.length} 条`);

const bad = await fetch(`${SUGGEST}?q=${encodeURIComponent("激光")}&limit=0`, { headers: H });
check("limit 越界返回 422（不是静默返回全部）", bad.status === 422, `HTTP ${bad.status}`);

/* ---------------- ② 通配符 ---------------- */

const wildcard = await suggest("%%");
check(
  "`%%` 返回 0 条（通配符已转义；不转义会回满 8 条）",
  wildcard.length === 0,
  `${wildcard.length} 条`,
);

/* ---------------- ③ 作者命中 ---------------- */

// 从库里取一个真实作者名，用它搜
const docsResp = await fetch(`${BASE}/library/documents?page=1&page_size=40`, { headers: H });
const docs = (await docsResp.json()).items;
const withAuthor = docs.find((d) => (d.authors?.[0] ?? "").length >= 2);
if (withAuthor) {
  const author = withAuthor.authors[0];
  const byAuthor = await suggest(author);
  check(
    `搜作者名「${author}」能命中`,
    byAuthor.some((item) => item.id === withAuthor.id),
    `${byAuthor.length} 条`,
  );
  check("作者命中的候选也不超过 8 条", byAuthor.length <= 8, `${byAuthor.length} 条`);
} else {
  check("库里有带作者的文献（作者补全可验）", false, "40 篇里没有作者");
}

/* ---------------- ④ 排序：前缀优先于中段 ---------------- */

// 从真实标题里取一个 2 字前缀，找到一个「以它开头」的标题与一个「中段含它」的标题
const titles = docs.map((d) => d.title);
let prefixProbe = null;
for (const title of titles) {
  const head = title.slice(0, 2);
  if (head.length < 2) continue;
  const startsWith = titles.filter((t) => t.startsWith(head));
  const containsOnly = titles.filter((t) => t.includes(head) && !t.startsWith(head));
  if (startsWith.length > 0 && containsOnly.length > 0) {
    prefixProbe = { head, startsWith: startsWith[0], containsOnly: containsOnly[0] };
    break;
  }
}
if (prefixProbe) {
  const ranked = await suggest(prefixProbe.head);
  const firstIndex = ranked.findIndex((item) => item.title === prefixProbe.startsWith);
  const midIndex = ranked.findIndex((item) => item.title === prefixProbe.containsOnly);
  check(
    `前缀候选排在前面（「${prefixProbe.head}」）`,
    firstIndex >= 0 && (midIndex === -1 || firstIndex < midIndex),
    `前缀 #${firstIndex + 1} / 中段 #${midIndex + 1}`,
  );
  const ids = ranked.map((item) => item.id);
  check("同一篇不重复出现", new Set(ids).size === ids.length, `${ids.length} 条 / ${new Set(ids).size} 唯一`);
} else {
  check("找到同时存在「前缀命中」与「中段命中」的探针", false, "演示库里凑不出来");
}

/* ---------------- ⑤ P95（判据里的性能指标） ---------------- */

// 用库里真实标题的前缀当查询，各打 3 次，共 30+ 个样本
const probes = [];
for (const title of titles) {
  const head = title.slice(0, 2);
  if (head.length === 2 && !probes.includes(head)) probes.push(head);
  if (probes.length >= 12) break;
}
const timings = [];
for (const probe of probes) {
  for (let i = 0; i < 3; i++) {
    const started = process.hrtime.bigint();
    await suggest(probe);
    timings.push(Number(process.hrtime.bigint() - started) / 1e6);
  }
}
timings.sort((a, b) => a - b);
const p95 = timings[Math.min(Math.floor(timings.length * 0.95), timings.length - 1)];
const p50 = timings[Math.floor(timings.length / 2)];
check(
  `P95 < 200ms（${timings.length} 次，${probes.length} 个前缀）`,
  p95 < 200,
  `p50=${p50.toFixed(1)}ms p95=${p95.toFixed(1)}ms max=${timings.at(-1).toFixed(1)}ms`,
);

/* ---------------- ⑥ 浏览器 ---------------- */

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用跳过 */
  }
}

const child = spawn(
  EDGE,
  [
    "--headless=new",
    "--disable-gpu",
    "--hide-scrollbars",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,900",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

let ready = false;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) {
      ready = true;
      break;
    }
  } catch {
    /* 还没起 */
  }
}
if (!ready) {
  console.log("浏览器未就绪");
  child.kill();
  process.exit(1);
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let msgId = 1;
const cdp = (method, params = {}) => {
  const id = msgId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((res) => {
    const handler = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === id) {
        ws.removeEventListener("message", handler);
        res(d.result);
      }
    };
    ws.addEventListener("message", handler);
  });
};

async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r?.exceptionDetails) return { err: r.exceptionDetails.exception?.description ?? "求值异常" };
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return { err: "无法解析", raw: String(raw).slice(0, 160) };
  }
}

/** 记下所有补全请求，用来判断「1 个字到底发没发请求」。 */
const suggestRequests = [];
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Network.enable");
ws.addEventListener("message", (ev) => {
  const d = JSON.parse(ev.data);
  if (d.method === "Network.requestWillBeSent" && d.params.request.url.includes("/library/suggest")) {
    suggestRequests.push(d.params.request.url);
  }
});

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(4200);

async function focusSearch() {
  return evalJson(`(() => {
    const input = document.querySelector(".face-bar__search input");
    if (!input) return JSON.stringify({ ok: false });
    input.focus();
    input.select();
    return JSON.stringify({ ok: document.activeElement === input });
  })()`);
}

async function clearSearch() {
  await focusSearch();
  await cdp("Input.dispatchKeyEvent", {
    type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2,
  });
  await cdp("Input.dispatchKeyEvent", {
    type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2,
  });
  await cdp("Input.dispatchKeyEvent", {
    type: "keyDown", key: "Delete", code: "Delete", windowsVirtualKeyCode: 46, nativeVirtualKeyCode: 46,
  });
  await cdp("Input.dispatchKeyEvent", {
    type: "keyUp", key: "Delete", code: "Delete", windowsVirtualKeyCode: 46,
  });
  await sleep(300);
}

async function readDropdown() {
  return evalJson(`(() => {
    // 补全浮层是 teleport 到 body 的，且只有可见的那一个才有尺寸
    const pop = [...document.querySelectorAll(".el-autocomplete__popper")]
      .find((el) => el.getBoundingClientRect().height > 0);
    if (!pop) return JSON.stringify({ open: false, items: [] });
    const rect = pop.getBoundingClientRect();
    const items = [...pop.querySelectorAll("li")].map((el) => ({
      title: el.querySelector(".suggest-item__title")?.innerText.trim() ?? el.innerText.trim(),
      year: el.querySelector(".suggest-item__year")?.innerText.trim() ?? "",
    }));
    return JSON.stringify({
      open: true,
      items,
      top: Math.round(rect.top),
      bottom: Math.round(rect.bottom),
      left: Math.round(rect.left),
      right: Math.round(rect.right),
      viewportH: window.innerHeight,
      viewportW: window.innerWidth,
      inViewport: rect.top >= 0 && rect.left >= 0 && rect.bottom <= window.innerHeight && rect.right <= window.innerWidth,
    });
  })()`);
}

/* 打 1 个字：不该发请求、也不该弹层 */
const before = suggestRequests.length;
await clearSearch();
await cdp("Input.insertText", { text: "激" });
await sleep(900);
let drop = await readDropdown();
check("1 个字不发补全请求", suggestRequests.length === before, `新增 ${suggestRequests.length - before} 次`);
check("1 个字不弹下拉", drop.open === false);

/* 打 2 个字：弹层出现 */
await cdp("Input.insertText", { text: "光" });
await sleep(1200);
drop = await readDropdown();
check("2 个字弹出下拉", drop.open === true, `${(drop.items ?? []).length} 条`);
check("下拉里有候选", (drop.items ?? []).length > 0, (drop.items ?? [])[0]?.title?.slice(0, 24) ?? "");
check("下拉未被裁掉（在视口内）", drop.inViewport === true, `${drop.top}~${drop.bottom}px`);
check(
  "候选行显示了年份（有年份的那些）",
  (drop.items ?? []).some((item) => /^\d{4}$/.test(item.year)),
  (drop.items ?? []).map((i) => i.year).join("/"),
);

/* ↓ 再回车：选中候选项 → 输入框变成完整标题并重新搜索 */
const firstTitle = drop.items[0].title;
await cdp("Input.dispatchKeyEvent", {
  type: "rawKeyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40, nativeVirtualKeyCode: 40,
});
await cdp("Input.dispatchKeyEvent", {
  type: "keyUp", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40,
});
await sleep(400);
await cdp("Input.dispatchKeyEvent", {
  type: "rawKeyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", {
  type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13,
});
await sleep(2200);

const picked = await evalJson(`(() => {
  const input = document.querySelector(".face-bar__search input");
  const rows = [...document.querySelectorAll(".face-body .el-table__body .el-table__row")];
  return JSON.stringify({
    value: input?.value ?? "",
    rowCount: rows.length,
    firstRow: rows[0]?.querySelector(".doc-title__link")?.innerText.trim() ?? "",
  });
})()`);
check(
  "选中候选项：输入框被补成完整标题",
  picked.value === firstTitle,
  `「${(picked.value ?? "").slice(0, 26)}」`,
);
check(
  "选中候选项：列表按完整标题重查（命中那一篇）",
  picked.rowCount >= 1 && picked.firstRow === firstTitle,
  `${picked.rowCount} 行 / ${(picked.firstRow ?? "").slice(0, 24)}`,
);

/* Esc 关下拉 */
await clearSearch();
await cdp("Input.insertText", { text: "激光" });
await sleep(1200);
drop = await readDropdown();
const openedBeforeEsc = drop.open === true;
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27,
});
await cdp("Input.dispatchKeyEvent", {
  type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27,
});
await sleep(600);
drop = await readDropdown();
check("Esc 能关掉下拉", openedBeforeEsc && drop.open === false);

/* 布局：整页 / 面内 0 溢出 */
const layout = await evalJson(`(() => {
  const doc = document.documentElement;
  const face = document.querySelector(".face-body");
  const bar = document.querySelector(".face-bar");
  return JSON.stringify({
    pageOverflow: Math.round(doc.scrollHeight - doc.clientHeight),
    faceOverflow: face ? Math.round(face.scrollHeight - face.clientHeight) : -1,
    barHeight: bar ? Math.round(bar.getBoundingClientRect().height) : -1,
    barOverflow: bar ? bar.scrollWidth - bar.clientWidth : -1,
    inputH: (() => {
      const el = document.querySelector(".face-bar__search .el-input__wrapper");
      return el ? Math.round(el.getBoundingClientRect().height) : -1;
    })(),
    selectH: (() => {
      const el = document.querySelector(".face-bar__select .el-select__wrapper");
      return el ? Math.round(el.getBoundingClientRect().height) : -1;
    })(),
  });
})()`);
check("整页 0 溢出", (layout.pageOverflow ?? 99) <= 1, `溢出 ${layout.pageOverflow}px`);
check("面内 0 溢出", (layout.faceOverflow ?? 99) <= 1, `溢出 ${layout.faceOverflow}px`);
// 基线的正确取法不是写死一个数，而是「与**同一行里的下拉框**比」：
// 两个都是 EP 控件，换成 el-autocomplete 之后如果它多包了一层带内边距的壳，
// 高度就会比下拉框高出来 —— 那是肉眼很难发现、但会把整条工具条顶开的偏差
check(
  "输入框与同一行的下拉框等高（换组件没撑高）",
  layout.inputH > 0 && layout.inputH === layout.selectH,
  `输入 ${layout.inputH}px / 下拉 ${layout.selectH}px`,
);
check(
  "工具条没被撑开、没有横向溢出",
  (layout.barHeight ?? 999) <= 52 && (layout.barOverflow ?? 99) <= 1,
  `高 ${layout.barHeight}px / 横溢 ${layout.barOverflow}px`,
);

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
