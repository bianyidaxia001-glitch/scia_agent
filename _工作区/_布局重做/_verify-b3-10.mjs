/**
 * B3-10 验收：作者 + 正文检索。
 *
 * ## 判据（计划表原话）
 *
 * 「搜作者名能命中；搜正文片段能命中」
 *
 * ## 只验这两句是不够的，所以下面多验五件事
 *
 * 检索扩范围真正的风险不是「搜不到」，而是「搜到了但不对」：
 *
 * 1. **正文命中让同一篇出现多行** —— 正文里出现 3 次就 3 行，`total` 也翻 3 倍；
 * 2. **正文命中越权** —— 别人的私有文献被搜出来；
 * 3. **通配符没转义** —— 搜 `…100%` 变成「包含 100 的任意串」；
 * 4. **界面上无法解释** —— 用户看到一行「哪都不含关键词」的文献，会以为搜索坏了；
 * 5. **空关键词变成「搜一个空格」** —— 列表凭空少一半。
 *
 * 用法：node _verify-b3-10.mjs <token> <stamp>
 *   第二个参数用来区分轮次（标题/DOI/正文标记都带它），否则第二轮会撞上一轮的数据。
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const LIB = `${BASE}/library/documents`;
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, rawStamp] = process.argv.slice(2);
if (!token || !rawStamp) {
  console.error("用法：node _verify-b3-10.mjs <token> <stamp>");
  process.exit(1);
}
const stamp = String(rawStamp).trim();
const BODY_TOKEN = `B310BODY${stamp}`;
const AUTHOR_TOKEN = `王B310${stamp}`;
const KW_TOKEN = `b310kw${stamp}`;
const ABS_TOKEN = `b310abs${stamp}`;
const PCT_TOKEN = `b310pct${stamp}`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

const H = (t) => ({ Authorization: `Bearer ${t}` });

async function loginAs(email, password) {
  const resp = await fetch(`${BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!resp.ok) throw new Error(`登录失败 ${email} ${resp.status}`);
  return (await resp.json()).access_token;
}

async function searchDocs(t, q, extra = {}) {
  const url = new URL(LIB);
  if (q !== null) url.searchParams.set("q", q);
  url.searchParams.set("page_size", "50");
  for (const [k, v] of Object.entries(extra)) url.searchParams.set(k, String(v));
  const resp = await fetch(url, { headers: H(t) });
  if (!resp.ok) throw new Error(`检索失败 ${resp.status} ${await resp.text()}`);
  return resp.json();
}

async function importManual(t, item) {
  const resp = await fetch(`${LIB}/import`, {
    method: "POST",
    headers: { ...H(t), "Content-Type": "application/json" },
    body: JSON.stringify({ source_type: "manual", items: [item], visibility: "private" }),
  });
  if (resp.status !== 201) throw new Error(`录入失败 ${resp.status} ${await resp.text()}`);
  return (await resp.json()).created[0];
}

async function uploadPdf(t, path, name) {
  const { readFileSync } = await import("node:fs");
  const bytes = readFileSync(path);
  const form = new FormData();
  form.append("file", new Blob([bytes], { type: "application/pdf" }), name);
  const resp = await fetch(`${LIB}/upload`, {
    method: "POST",
    headers: H(t),
    body: form,
  });
  if (resp.status !== 201) throw new Error(`上传失败 ${resp.status} ${await resp.text()}`);
  return (await resp.json()).created[0];
}

/* ---------------- ① 造数据 ---------------- */

const tokenA = await loginAs("member-a@imut.edu.cn", "Scia-A-2026");
const tokenB = await loginAs("member-b@imut.edu.cn", "Scia-B-2026");

const metaDoc = await importManual(tokenA, {
  title: `B3-10 题录命中样本 ${stamp}`,
  authors: [AUTHOR_TOKEN, "李四"],
  year: 2025,
  venue: "材料工程",
  doi: `10.9999/b310.${stamp}.a`,
  abstract: `摘要里写着 ${ABS_TOKEN} 这个标记。`,
  keywords: [KW_TOKEN, "增材制造"],
});
check("造出题录样本", Boolean(metaDoc?.id), metaDoc?.title ?? "");

const pdfDoc = await uploadPdf(tokenA, `_工作区/_b310/body-${stamp}.pdf`, `b310-${stamp}.pdf`);
check("造出带正文的样本（PDF 上传）", Boolean(pdfDoc?.id), `id=${String(pdfDoc?.id).slice(0, 8)}`);

/* ---------------- ② 作者 / 关键词 / 摘要 命中 ---------------- */

let body = await searchDocs(tokenA, AUTHOR_TOKEN);
check(
  "搜作者名能命中（B3-10 第一条判据）",
  body.total === 1 && body.items[0]?.id === metaDoc.id,
  `total=${body.total}`,
);

body = await searchDocs(tokenA, KW_TOKEN);
check("搜原作者关键词能命中", body.total === 1 && body.items[0]?.id === metaDoc.id, `total=${body.total}`);

body = await searchDocs(tokenA, ABS_TOKEN);
check("搜摘要仍能命中（回归：原有字段没被挤掉）", body.total === 1, `total=${body.total}`);

body = await searchDocs(tokenA, `10.9999/b310.${stamp}.a`);
check("搜 DOI 仍能命中（回归）", body.total === 1, `total=${body.total}`);

// 作者检索不能要求「有原文」：只有题录的文献也要搜得到
check("题录样本没有原文（作者检索不依赖分块）", !metaDoc.file_name, metaDoc.file_name ?? "无");

/* ---------------- ③ 正文命中 ---------------- */

body = await searchDocs(tokenA, BODY_TOKEN);
check(
  "搜正文片段能命中（B3-10 第二条判据）",
  body.total === 1 && body.items[0]?.id === pdfDoc.id,
  `total=${body.total}`,
);
check(
  "正文命中不产生重复行（正文里出现 3 次，结果仍 1 行）",
  body.items.length === 1,
  `${body.items.length} 行`,
);

body = await searchDocs(tokenA, BODY_TOKEN.toLowerCase());
check("正文检索大小写不敏感（小写搜到大写原文）", body.total === 1, `total=${body.total}`);

body = await searchDocs(tokenB, BODY_TOKEN);
check(
  "别人的私有正文搜不到（可见性口径）",
  body.total === 0,
  `member-b 搜到 ${body.total} 条`,
);

/* ---------------- ④ 通配符转义 ---------------- */

const pctHit = await importManual(tokenA, {
  title: `${PCT_TOKEN}100%`,
  authors: ["转义样本"],
  year: 2024,
});
await importManual(tokenA, {
  title: `${PCT_TOKEN}100 小时的老化试验`,
  authors: ["转义干扰项"],
  year: 2024,
});

body = await searchDocs(tokenA, `${PCT_TOKEN}100%`);
check(
  "搜 `…100%` 只命中真的含百分号的那条（% 已转义）",
  body.total === 1 && body.items[0]?.id === pctHit.id,
  `total=${body.total}（未转义时会是 2）`,
);

const underscore = await importManual(tokenA, {
  title: `${PCT_TOKEN} 变量 a_b 的含义`,
  authors: ["下划线样本"],
  year: 2024,
});
await importManual(tokenA, {
  title: `${PCT_TOKEN} 变量 axb 的含义`,
  authors: ["下划线干扰项"],
  year: 2024,
});
body = await searchDocs(tokenA, `${PCT_TOKEN} 变量 a_b`);
check(
  "搜 `a_b` 不把 `axb` 一起捞回来（_ 已转义）",
  body.total === 1 && body.items[0]?.id === underscore.id,
  `total=${body.total}`,
);

/* ---------------- ⑤ 空关键词 / 无命中 ---------------- */

const all = await searchDocs(tokenA, null);
const blank = await searchDocs(tokenA, "   ");
check(
  "空白关键词 = 不筛选（不是「搜一个空格」）",
  blank.total === all.total,
  `空白 ${blank.total} / 全部 ${all.total}`,
);

body = await searchDocs(tokenA, `绝对不存在的词${stamp}`);
check("搜不存在的词返回 0 条", body.total === 0, `total=${body.total}`);

/* ---------------- ⑥ 浏览器：正文命中标记 ---------------- */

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

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(tokenA)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(4200);

/** 往搜索框里真打字并回车（自造 input 事件不会更新 v-model）。 */
async function typeSearch(keyword) {
  await evalJson(`(() => {
    const input = document.querySelector(".face-bar__search input");
    if (!input) return JSON.stringify({ ok: false });
    input.focus();
    input.select();
    return JSON.stringify({ ok: document.activeElement === input });
  })()`);
  await cdp("Input.insertText", { text: keyword });
  await sleep(250);
  await cdp("Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Enter",
    code: "Enter",
    windowsVirtualKeyCode: 13,
    nativeVirtualKeyCode: 13,
    text: "\r",
  });
  await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
  await sleep(2200);
}

/** 读结果行：标题 + 是否带「正文命中」标记。 */
async function readRows() {
  return evalJson(`(() => {
    const rows = [...document.querySelectorAll(".face-body .el-table__body .el-table__row")];
    return JSON.stringify({
      count: rows.length,
      rows: rows.map((r) => ({
        title: r.querySelector(".doc-title__link")?.innerText.trim() ?? "",
        tags: [...r.querySelectorAll(".el-tag")].map((e) => e.innerText.trim()),
      })),
    });
  })()`);
}

const placeholder = await evalJson(`(() => {
  const input = document.querySelector(".face-bar__search input");
  return JSON.stringify({
    placeholder: input?.getAttribute("placeholder") ?? "",
    aria: input?.getAttribute("aria-label") ?? "",
  });
})()`);
check(
  "搜索框提示写清「作者 / 正文」（范围变了要说）",
  /作者/.test(placeholder.placeholder ?? "") && /正文/.test(placeholder.placeholder ?? ""),
  placeholder.placeholder,
);
check(
  "读屏文案也覆盖作者与正文",
  /作者/.test(placeholder.aria ?? "") && /正文/.test(placeholder.aria ?? ""),
);

await typeSearch(BODY_TOKEN);
let rows = await readRows();
check("界面上搜正文片段能搜到 1 行", rows.count === 1, `${rows.count} 行`);
check(
  "这一行标了「正文命中」（否则用户不知道它为什么在结果里）",
  (rows.rows?.[0]?.tags ?? []).includes("正文命中"),
  (rows.rows?.[0]?.tags ?? []).join("/") || "无标记",
);

await typeSearch(AUTHOR_TOKEN);
rows = await readRows();
check("界面上搜作者名能搜到 1 行", rows.count === 1, `${rows.count} 行`);
check(
  "作者命中**不**标「正文命中」（误标会让人不再看这个标签）",
  !(rows.rows?.[0]?.tags ?? []).includes("正文命中"),
  (rows.rows?.[0]?.tags ?? []).join("/") || "无标记",
);

await typeSearch(`${PCT_TOKEN}100%`);
rows = await readRows();
check("界面上搜 `…100%` 只 1 行（转义在 UI 路径也生效）", rows.count === 1, `${rows.count} 行`);

// 清空搜索框，检查整页布局没被新标记挤坏
await evalJson(`(() => {
  const input = document.querySelector(".face-bar__search input");
  input.focus(); input.select();
  return "ok";
})()`);
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Delete", code: "Delete", windowsVirtualKeyCode: 46, nativeVirtualKeyCode: 46,
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Delete", code: "Delete", windowsVirtualKeyCode: 46 });
await sleep(300);
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(2200);

const layout = await evalJson(`(() => {
  const main = document.querySelector(".layout__main");
  const doc = document.documentElement;
  const body = document.querySelector(".face-body");
  return JSON.stringify({
    pageOverflow: Math.round(doc.scrollHeight - doc.clientHeight),
    mainOverflow: main ? Math.round(main.scrollHeight - main.clientHeight) : -1,
    faceOverflow: body ? Math.round(body.scrollHeight - body.clientHeight) : -1,
  });
})()`);
check("整页 0 溢出（新标记没把行高顶开）", (layout.pageOverflow ?? 99) <= 1, `溢出 ${layout.pageOverflow}px`);
check("面内 0 溢出", (layout.faceOverflow ?? 99) <= 1, `溢出 ${layout.faceOverflow}px`);

ws.close();
child.kill();

/* ---------------- 汇总 ---------------- */

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
