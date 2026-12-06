/**
 * B3-15 验收：标注侧栏。
 *
 * ## 判据（计划表原文）
 *
 * 「按页分组、点击定位、可编辑备注」→「点侧栏条目滚到原文并高亮」
 *
 * ## 「定位」必须验到「页真的画出来了」
 *
 * 计划表的坑：**定位要等页面渲染完再滚，否则滚到空白**。
 * 只断言「scrollTop 变了」是测不出来的 —— 滚过去照样变，只是那片是白的。
 * 所以每条定位都同时断言：页码对 + 目标页 `data-rendered="1"` + 有深色像素。
 *
 * 用法：node _verify-b3-15.mjs <token> <doc-id>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, docId] = process.argv.slice(2);
if (!token || !docId) {
  console.error("用法：node _verify-b3-15.mjs <token> <doc-id>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/** 直接建几条标注（跨 3 页），不依赖画布拖选 —— 那已在 B3-14 验过。 */
const SEEDS = [
  { page: 1, kind: "highlight", color: "yellow", text: "第一页的一句话" },
  { page: 1, kind: "underline", color: "green", text: "第一页另一句" },
  { page: 4, kind: "strikeout", color: "pink", text: "第四页的结论" },
  {
    page: 7,
    kind: "note",
    color: "blue",
    text: "第七页的图注",
    comment: "这张图的坐标轴单位要核对",
  },
];

async function reset() {
  const resp = await fetch(`${BASE}/library/documents/${docId}/annotations`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  const body = await resp.json();
  for (const item of body.items ?? []) {
    await fetch(`${BASE}/library/annotations/${item.id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    });
  }
  return body.items?.length ?? 0;
}

async function seed() {
  const created = [];
  for (const item of SEEDS) {
    const resp = await fetch(`${BASE}/library/documents/${docId}/annotations`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        page: item.page,
        kind: item.kind,
        color: item.color,
        // 一条横线形状的框，位置随页号错开，方便肉眼区分
        rects: [{ x: 0.12, y: 0.2 + item.page * 0.02, w: 0.5, h: 0.02 }],
        text: item.text,
        comment: item.comment ?? null,
      }),
    });
    if (resp.status === 201) {
      created.push(await resp.json());
    }
  }
  return created;
}

const cleared = await reset();
const seeded = await seed();
console.log(`（清掉 ${cleared} 条，新建 ${seeded.length} 条跨 3 页）`);
check("造出 4 条跨 3 页的标注", seeded.length === 4, seeded.map((s) => `p${s.page}`).join("/"));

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
    "--window-size=1440,1000",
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
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${docId}` });
await sleep(2000);
await evalJson(`(() => {
  const label = [...document.querySelectorAll(".el-radio-button")]
    .find((el) => el.innerText.trim().includes("PDF"));
  if (label) label.click();
  return "ok";
})()`);
await sleep(3200);

/* ---------------- ① 页签与分组 ---------------- */

const tabs = await evalJson(`(() => {
  const labels = [...document.querySelectorAll(".reader__side-tabs .el-radio-button")].map((el) =>
    el.innerText.trim(),
  );
  return JSON.stringify({ labels });
})()`);
check(
  "右侧出现「处理 / 标注」两个页签",
  (tabs.labels ?? []).length === 2 && (tabs.labels ?? []).some((l) => l.startsWith("标注")),
  (tabs.labels ?? []).join(" / "),
);
check(
  "标注页签上带条数",
  (tabs.labels ?? []).some((l) => /标注（4）/.test(l)),
  (tabs.labels ?? []).join(" / "),
);

await evalJson(`(() => {
  const label = [...document.querySelectorAll(".reader__side-tabs .el-radio-button")]
    .find((el) => el.innerText.includes("标注"));
  if (label) label.click();
  return "ok";
})()`);
await sleep(600);

const grouped = await evalJson(`(() => {
  const groups = [...document.querySelectorAll(".anno-side__group")].map((el) => ({
    page: el.querySelector(".anno-side__page")?.innerText.trim() ?? "",
    count: el.querySelectorAll(".anno-side__row").length,
    summaries: [...el.querySelectorAll(".anno-side__summary")].map((s) => s.innerText.trim()),
  }));
  return JSON.stringify({ groups, empty: Boolean(document.querySelector(".anno-side__empty")) });
})()`);
check("侧栏按页分了 3 组", (grouped.groups ?? []).length === 3, JSON.stringify((grouped.groups ?? []).map((g) => g.page)));
check(
  "第 1 页那组有 2 条（同页多条不合并）",
  (grouped.groups ?? [])[0]?.count === 2,
  `第 1 组 ${(grouped.groups ?? [])[0]?.count} 条`,
);
// 分组标题里可能带着「你在这儿」这枚小标记，先只取「第 N 页」那一句
const pageOrder = (grouped.groups ?? []).map(
  (g) => (String(g.page).match(/第 (\d+) 页/) ?? [])[1] ?? "?",
);
check(
  "页序是升序（1 → 4 → 7）",
  pageOrder.join(",") === "1,4,7",
  pageOrder.join(" → "),
);
check(
  "便签那行显示的是备注（不是原文）",
  (grouped.groups ?? [])[2]?.summaries?.[0]?.includes("坐标轴单位"),
  (grouped.groups ?? [])[2]?.summaries?.[0] ?? "-",
);

/* ---------------- ② 点击定位：滚到第 7 页且真的画出来 ---------------- */

await evalJson(`(() => {
  const groups = [...document.querySelectorAll(".anno-side__group")];
  const last = groups[groups.length - 1];
  const row = last?.querySelector(".anno-side__main");
  if (row) row.click();
  return "ok";
})()`);

/*
 * 闪一下只有 1.6 秒，而「等页面渲染完 + 闪」是异步的 ——
 * 「睡 2.6 秒再看」必然错过（第一版就这么误判成「没闪」）。
 * 改成每 100ms 轮询，记录**曾经出现过**的最大数量。
 */
let maxFocused = 0;
for (let i = 0; i < 40; i++) {
  await sleep(100);
  const now = await evalJson(`(() => JSON.stringify({
    focused: document.querySelectorAll(".anno.is-focused, .anno-pin.is-focused").length,
    rendered7: document.querySelector('.pdfv__page[data-page="7"]')?.dataset.rendered === "1",
  }))()`);
  maxFocused = Math.max(maxFocused, now.focused ?? 0);
  if (maxFocused > 0 && now.rendered7 === true) {
    break;
  }
}
await sleep(900);

const located = await evalJson(`(() => {
  const scroller = document.querySelector(".pdfv__scroll");
  const page7 = document.querySelector('.pdfv__page[data-page="7"]');
  const rendered7 = page7?.dataset.rendered === "1";
  let dark = 0;
  const canvas = page7?.querySelector("canvas");
  if (canvas && canvas.width > 0) {
    const ctx = canvas.getContext("2d");
    const data = ctx.getImageData(0, 0, Math.min(canvas.width, 400), Math.min(canvas.height, 300)).data;
    for (let i = 0; i < data.length; i += 4) if (data[i] < 120) dark += 1;
  }
  return JSON.stringify({
    pageInput: document.querySelector(".pdfv__page-input input")?.value ?? "",
    scrollTop: scroller ? Math.round(scroller.scrollTop) : -1,
    rendered7,
    dark,
    focused: document.querySelectorAll(".anno.is-focused, .anno-pin.is-focused").length,
  });
})()`);

check("点侧栏第 7 页的条目 → 页码变成 7", located.pageInput === "7", `输入框 ${located.pageInput}`);
check("真的滚过去了（scrollTop > 0）", (located.scrollTop ?? 0) > 1000, `scrollTop=${located.scrollTop}`);
check(
  "**目标页真的渲染出来了**（不是滚到一片空白）",
  located.rendered7 === true && (located.dark ?? 0) > 100,
  `rendered=${located.rendered7} 深色像素=${located.dark}`,
);
check("目标标注被高亮闪了一下", maxFocused >= 1, `轮询到最多 ${maxFocused} 个 is-focused`);

/* 闪 1.6 秒后自动消失（不是常亮）：从首次看到算起再等 2 秒 */
await sleep(2000);
const afterFlash = await evalJson(`(() => JSON.stringify({ focused: document.querySelectorAll(".anno.is-focused, .anno-pin.is-focused").length }))()`);
check("闪一下之后恢复普通状态（不常亮）", (afterFlash.focused ?? 1) === 0, `${afterFlash.focused} 个`);

/* ---------------- ③ 回第 1 页 ---------------- */

await evalJson(`(() => {
  const row = document.querySelector(".anno-side__group .anno-side__main");
  if (row) row.click();
  return "ok";
})()`);
await sleep(2200);
const back = await evalJson(`(() => JSON.stringify({
  pageInput: document.querySelector(".pdfv__page-input input")?.value ?? "",
  here: [...document.querySelectorAll(".anno-side__here")].map((e) => e.parentElement.innerText.trim()),
}))()`);
check("点第 1 页条目 → 回到第 1 页", back.pageInput === "1", `输入框 ${back.pageInput}`);
check(
  "「你在这儿」标在当前页那一组上",
  (back.here ?? []).some((text) => text.includes("第 1 页")),
  (back.here ?? []).join(" | ") || "（没有标记）",
);

/* ---------------- ④ 改备注 ---------------- */

const editOpen = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".anno-side__row")];
  const target = rows.find((r) => (r.innerText ?? "").includes("第四页的结论"));
  if (!target) return JSON.stringify({ ok: false });
  const btn = [...target.querySelectorAll("button")].find((b) => b.innerText.includes("备注"));
  if (!btn) return JSON.stringify({ ok: false, reason: "no-button" });
  btn.click();
  return JSON.stringify({ ok: true, label: btn.innerText.trim() });
})()`);
await sleep(500);
check("点「加备注」展开输入框", editOpen.ok === true, `按钮文案「${editOpen.label}」`);

const comment = `侧栏补的备注 ${Date.now().toString(36).slice(-4)}`;
await evalJson(`(() => {
  const box = document.querySelector(".anno-side__edit textarea");
  if (!box) return "no-box";
  box.focus();
  return "ok";
})()`);
await cdp("Input.insertText", { text: comment });
await sleep(300);
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".anno-side__edit-actions button")]
    .find((b) => b.innerText.trim() === "保存");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(1600);

const saved = await evalJson(`(() => JSON.stringify({
  toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
  stillEditing: Boolean(document.querySelector(".anno-side__edit textarea")),
  summaries: [...document.querySelectorAll(".anno-side__summary")].map((s) => s.innerText.trim()),
}))()`);
check("保存后收起编辑框", saved.stillEditing === false);
check(
  "摘要变成刚写的备注",
  (saved.summaries ?? []).some((text) => text.includes(comment.slice(0, 8))),
  (saved.summaries ?? []).join(" / ").slice(0, 60),
);

// 回到服务端确认落库（不信 toast）
const persisted = await fetch(`${BASE}/library/documents/${docId}/annotations`, {
  headers: { Authorization: `Bearer ${token}` },
}).then((r) => r.json());
const page4Row = persisted.items.find((item) => item.page === 4);
check(
  "备注真的落库了",
  (page4Row?.comment ?? "").includes(comment),
  page4Row?.comment ?? "(空)",
);

/* ---------------- ⑤ 换页时「你在这儿」跟着走 ---------------- */

await evalJson(`(() => {
  const input = document.querySelector(".pdfv__page-input input");
  input.focus(); input.select();
  return "ok";
})()`);
await cdp("Input.insertText", { text: "4" });
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(2200);
const moved = await evalJson(`(() => JSON.stringify({
  pageInput: document.querySelector(".pdfv__page-input input")?.value ?? "",
  here: [...document.querySelectorAll(".anno-side__here")].map((e) => e.parentElement.innerText.trim()),
  focused: document.querySelectorAll(".anno.is-focused, .anno-pin.is-focused").length,
}))()`);
check("手动翻页后页码是 4", moved.pageInput === "4", `输入框 ${moved.pageInput}`);
check(
  "「你在这儿」跟到第 4 页那组",
  (moved.here ?? []).some((text) => text.includes("第 4 页")),
  (moved.here ?? []).join(" | ") || "（没有标记）",
);

/* ---------------- ⑥ 布局：页签不撑开页面 ---------------- */

const layout = await evalJson(`(() => {
  const doc = document.documentElement;
  const main = document.querySelector(".layout__main");
  const side = document.querySelector(".reader__pane--side");
  const tabs = document.querySelector(".reader__side-tabs");
  return JSON.stringify({
    pageOverflow: Math.round(doc.scrollHeight - doc.clientHeight),
    mainOverflow: main ? Math.round(main.scrollHeight - main.clientHeight) : -1,
    sideWidth: side ? Math.round(side.getBoundingClientRect().width) : -1,
    tabsWidth: tabs ? Math.round(tabs.getBoundingClientRect().width) : -1,
  });
})()`);
check("整页 0 溢出", (layout.pageOverflow ?? 99) <= 1, `溢出 ${layout.pageOverflow}px`);
check("主区 0 溢出", (layout.mainOverflow ?? 99) <= 1, `溢出 ${layout.mainOverflow}px`);
check(
  "页签条没横向撑破侧栏",
  (layout.tabsWidth ?? 999) <= (layout.sideWidth ?? 0),
  `页签 ${layout.tabsWidth}px / 侧栏 ${layout.sideWidth}px`,
);

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
