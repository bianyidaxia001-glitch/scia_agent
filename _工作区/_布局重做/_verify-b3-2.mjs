/**
 * B3-2 列排序的真实浏览器验收。
 *
 * ## 判据（计划表原话）
 *
 * 「4 列各双向排序正确；分页顺序稳定」
 *
 * ## 为什么必须点表头
 *
 * `sortable="custom"` 有两种静默失效：
 *
 * 1. **没接 `sort-change`**：表头会显示上下箭头、`aria-sort` 也变了，
 *    但表格一行都不动 —— 看着像「数据库里本来就这个顺序」；
 * 2. **`el-table` 自己排了当前页**：6 行确实按年份排好了，
 *    可它是「当前页内排序」，用户以为全库就这 6 篇。
 *
 * 第 2 种只能靠「翻页后仍有序」区分，所以第③段专门翻页。
 *
 * 用法：node _verify-b3-2.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-b3-2.mjs <token>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用就跳过 */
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
const t = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (m, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method: m, params }));
  return new Promise((res) => {
    const h = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === i) {
        ws.removeEventListener("message", h);
        res(d.result);
      }
    };
    ws.addEventListener("message", h);
  });
};

async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (r?.exceptionDetails) return { err: r.exceptionDetails.exception?.description ?? "求值异常" };
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return { err: "无法解析", raw: String(raw).slice(0, 160) };
  }
}

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/** 记下所有列表请求的 URL，用来确认「排序真的发到了后端」。 */
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Network.enable");
const requests = [];
ws.addEventListener("message", (ev) => {
  const d = JSON.parse(ev.data);
  if (d.method === "Network.requestWillBeSent" && d.params.request.url.includes("/library/documents?")) {
    requests.push(d.params.request.url);
  }
});

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(4200);

/** 点某一列的表头（第 `times` 次：1=升序，2=降序，3=取消）。 */
async function clickHeader(label, times = 1) {
  for (let i = 0; i < times; i++) {
    await evalJson(`(() => {
      const th = [...document.querySelectorAll(".face-body .el-table__header th")]
        .find((el) => el.innerText.trim().startsWith(${JSON.stringify(label)}));
      if (!th) return JSON.stringify({ ok: false });
      th.click();
      return JSON.stringify({ ok: true });
    })()`);
    await sleep(1600);
  }
}

/** 读某列表头当前的排序状态：asc / desc / none。 */
async function headerState(label) {
  return evalJson(`(() => {
    const th = [...document.querySelectorAll(".face-body .el-table__header th")]
      .find((el) => el.innerText.trim().startsWith(${JSON.stringify(label)}));
    if (!th) return JSON.stringify({ state: "missing" });
    const cls = th.className;
    return JSON.stringify({
      state: cls.includes("ascending") ? "asc" : cls.includes("descending") ? "desc" : "none",
    });
  })()`);
}

/**
 * 把某一列点回「未排序」。
 *
 * el-table 是三态循环（asc → desc → none），所以**不能靠数点击次数**：
 * 前面每一段都可能已经把它点到了不同状态，写死次数必然错位
 * （第一版就是这么错的：第 ③ 段多点了三次，后面的断言全歪）。
 */
async function clearSort(label) {
  for (let i = 0; i < 3; i++) {
    const state = await headerState(label);
    if (state.state === "none" || state.state === "missing") return true;
    await clickHeader(label, 1);
  }
  return false;
}

/** 读表格里的可见值。`col` 是第几个 td（0 起）。 */
async function readColumn(col) {
  return evalJson(`(() => {
    const rows = [...document.querySelectorAll(".face-body .el-table__body .el-table__row")];
    return JSON.stringify({
      values: rows.map((r) => r.querySelectorAll("td")[${col}]?.innerText.trim() ?? ""),
      rows: rows.length,
    });
  })()`);
}

/* ---------------- ① 年份：升序 / 降序 ---------------- */
const firstRequestCount = requests.length;
await clickHeader("年份", 1);
let d = await readColumn(2);
let years = d.values.map((v) => (v === "—" ? null : Number(v)));
check("按年份升序：值真的递增", years.filter((y) => y !== null).every((y, i, arr) => i === 0 || arr[i - 1] <= y), years.join("/"));
check("升序时最小年份在第一行", years[0] !== null && years[0] <= Math.min(...years.filter((y) => y !== null)), `${years[0]}`);
const ascReq = requests.slice(firstRequestCount).find((u) => u.includes("sort=year"));
check("请求真的带上了 sort=year&order=asc", Boolean(ascReq && ascReq.includes("order=asc")), ascReq ? ascReq.split("?")[1] : "(没发)");

await clickHeader("年份", 1);
d = await readColumn(2);
years = d.values.map((v) => (v === "—" ? null : Number(v)));
check("再点一次变降序：值递减", years.filter((y) => y !== null).every((y, i, arr) => i === 0 || arr[i - 1] >= y), years.join("/"));
check("降序时最大年份在第一行", years[0] !== null && years[0] >= Math.max(...years.filter((y) => y !== null)), `${years[0]}`);

/* ---------------- ② 其它三列都能排 ---------------- */
/**
 * 与**服务端返回的顺序**逐位比对。
 *
 * 不能拿 `localeCompare` 当标准：SQLite 的 `ORDER BY` 用 BINARY collation（字节序），
 * 而 JS 的 `localeCompare` 按语言规则 —— 大小写、中文、标点都会给出不同结果。
 * 「界面顺序 === 接口顺序」才是这一项真正要验的东西（前端有没有把排序参数丢掉）。
 */
async function apiOrderMatchesUi(field, uiCol) {
  const ui = await readColumn(uiCol);
  const api = await evalJson(`(async () => {
    const token = localStorage.getItem("scia_access_token");
    const resp = await fetch("http://127.0.0.1:8000/api/v1/library/documents?page=1&page_size=6&sort=" + ${JSON.stringify(field)} + "&order=asc", {
      headers: { Authorization: "Bearer " + token },
    });
    const body = await resp.json();
    // 比的是**同一字段**：之前这里取 title 去和 UI 的 venue 列比，
    // 于是「期刊排序」永远报不一致（而排序其实是对的）—— 断言取错列
    return JSON.stringify({ values: body.items.map((i) => (i[${JSON.stringify(field)}] ?? "").toString()) });
  })()`);
  // 界面单元格可能带「待人工复核」标签、星标符号、或 em dash 占位
  const uiValues = ui.values.map((v) =>
    v.replace(/^[★☆]\s*/, "").replace(/\s*待人工复核\s*$/, "").trim(),
  );
  const apiValues = (api.values ?? []).map((v) => v.trim());
  /**
   * 逐位比：先**压掉所有空白**再比。
   *
   * 标题列被 CSS 折行截断（`-webkit-line-clamp`），`innerText` 可能只有前半段；
   * 而中文标题里的全角空格、英文标题里的换行都会让 `===` 失败。
   * 所以判据是「两者互为前缀」而不是完全相等 —— 要验的是**顺序**，
   * 不是文本是否一字不差（文本由列渲染负责，已在别处验过）。
   */
  const squash = (text) => text.replace(/\s+/g, "");
  const same =
    uiValues.length > 0 &&
    uiValues.every((v, i) => {
      const expected = apiValues[i] ?? "";
      if (expected === "") return v === "—" || v === "";
      const a = squash(v);
      const b = squash(expected);
      if (a === "" || b === "") return false;
      return a.startsWith(b) || b.startsWith(a);
    });
  return { same, uiValues, apiValues };
}

await clearSort("年份");
await clickHeader("期刊/会议", 1);
let cmp = await apiOrderMatchesUi("venue", 3);
if (cmp.same !== true) {
  // 失败时把两边都打出来：只报「不一致」没法判断是前端丢参数还是列索引错
  console.log("  UI :", JSON.stringify(cmp.uiValues));
  console.log("  API:", JSON.stringify(cmp.apiValues));
}
check("期刊升序：界面顺序与服务端一致", cmp.same === true, cmp.uiValues.slice(0, 2).join(" / "));

await clickHeader("标题", 1);
cmp = await apiOrderMatchesUi("title", 1);
check("标题升序：界面顺序与服务端一致", cmp.same === true, cmp.uiValues[0]?.slice(0, 24) ?? "");

/* ---------------- ③ 翻页后仍有序（区分「页内排序」与「服务端排序」） ---------------- */
await clearSort("年份");
await clickHeader("年份", 1); // 升序
const page1 = await readColumn(2);
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".pagination .el-pager li")].find((el) => el.textContent.trim() === "2");
  if (btn) btn.click();
  return JSON.stringify({ ok: Boolean(btn) });
})()`);
await sleep(2200);
const page2 = await readColumn(2);
const p1 = page1.values.map((v) => (v === "—" ? null : Number(v))).filter((v) => v !== null);
const p2 = page2.values.map((v) => (v === "—" ? null : Number(v))).filter((v) => v !== null);
check(
  "翻到第 2 页后年份仍 ≥ 第 1 页的最大值（服务端排序，不是页内排序）",
  p1.length > 0 && p2.length > 0 && Math.min(...p2) >= Math.max(...p1),
  `第1页 ${p1[0]}~${p1[p1.length - 1]} / 第2页 ${p2[0]}~${p2[p2.length - 1]}`,
);

/* ---------------- ④ 停在第 2 页时改排序 → 必须回到第 1 页 ---------------- */
// 顺序很关键：先真的翻到第 2 页，**再**点表头
await clickHeader("年份", 1); // asc → desc
await sleep(1200);
const pageAfterSort = await evalJson(`(() => {
  const active = document.querySelector(".pagination .el-pager li.is-active");
  return JSON.stringify({ page: active ? active.textContent.trim() : "" });
})()`);
check("停在第 2 页时改排序：页码回到 1", pageAfterSort.page === "1", `当前第 ${pageAfterSort.page} 页`);

/* ---------------- ⑤ 第三次点击取消排序，回到默认顺序 ---------------- */
const wasCleared = await clearSort("年份");
const afterClear = await evalJson(`(() => {
  const idx = ${JSON.stringify(requests)};
  return JSON.stringify({ last: idx[idx.length - 1]?.split("?")[1] ?? "" });
})()`);
check("第三次点击能取消排序（表头无箭头状态）", wasCleared === true);
check("取消后请求不再带 sort 参数", !(afterClear.last ?? "").includes("sort="), afterClear.last);

/* ---------------- ⑥ 取消排序后：界面顺序 === 接口的默认顺序 ---------------- */
//
// 「星标置顶」是后端的默认口径（有专门的后端用例钉住）。前端这一侧要验的是
// **取消排序后不去污染默认顺序** —— 第一版把「第三次点击」当成了「按该列再排一次」，
// 于是默认顺序里的星标置顶就没了。这里直接比「界面 vs 不带 sort 的接口」。
const defaultCmp = await evalJson(`(async () => {
  const token = localStorage.getItem("scia_access_token");
  const resp = await fetch("http://127.0.0.1:8000/api/v1/library/documents?page=1&page_size=6", {
    headers: { Authorization: "Bearer " + token },
  });
  const body = await resp.json();
  const rows = [...document.querySelectorAll(".face-body .el-table__body .el-table__row")];
  const uiTitles = rows.map((r) =>
    (r.querySelectorAll("td")[1]?.innerText ?? "")
      .replace(/^[★☆]\s*/, "").replace(/\s*待人工复核\s*$/, "").replace(/\s+/g, "").trim(),
  );
  const apiTitles = body.items.map((i) => i.title.replace(/\s+/g, ""));
  return JSON.stringify({
    same: uiTitles.length === apiTitles.length &&
      uiTitles.every((t, i) => t.startsWith(apiTitles[i]) || apiTitles[i].startsWith(t)),
    ui: uiTitles.slice(0, 2),
    api: apiTitles.slice(0, 2),
  });
})()`);
check(
  "取消排序后 = 接口的默认顺序（星标优先 + 时间倒序）",
  defaultCmp.same === true,
  `${(defaultCmp.ui ?? []).join(" / ").slice(0, 60)}`,
);

/* ---------------- ⑦ 排序不破坏布局 ---------------- */
const layout = await evalJson(`(() => {
  const face = document.querySelector(".axis-face");
  const table = document.querySelector(".face-body .el-table");
  const th = document.querySelector(".face-body .el-table__header th");
  return JSON.stringify({
    overflow: document.documentElement.scrollHeight - document.documentElement.clientHeight,
    headerH: th ? Math.round(th.getBoundingClientRect().height) : 0,
    tableW: table ? Math.round(table.getBoundingClientRect().width) : 0,
  });
})()`);
// 表头高度与骨架屏的 `header-height=44` 不是一回事：44 是列头自身高度，
// 外层 th 还带边框/内边距。这里判「没有因为排序箭头而变高」——
// 基线取 60px（实测未排序时 59px），多 1px 都说明箭头把行高顶开了
check("加排序箭头后表头没变高", layout.headerH <= 60, `表头 ${layout.headerH}px`);
check("整页仍 0 溢出", (layout.overflow ?? 999) <= 1, `溢出 ${layout.overflow}px`);

const failed = results.filter((r) => !r.ok);
console.log("\n" + "-".repeat(56));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);
if (failed.length) for (const f of failed) console.log("  ✗", f.name);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
