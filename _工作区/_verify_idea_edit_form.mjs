/**
 * 验证 B1-5 的前端链路：编辑弹窗里真的有三个输入框，改完能被提交。
 *
 * 后端的 `_verify_idea_patch.py` 只能证明「后端支持这三个字段」——
 * 它绕过前端直接 PATCH，测不出「前端漏发字段」这个原缺陷。
 * 所以这里用 DOM 探针走真实 UI 路径：
 *   打开一条方案详情 → 点「修订」→ 数九个 form-item 的 label →
 *   改「可行性」→ 点保存 → 拦截 PATCH 请求体看有没有 feasibility。
 *
 * 用法：node _verify_idea_edit_form.mjs <token>
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const token = process.argv[2];
if (!token) {
  console.error("用法: node _verify_idea_edit_form.mjs <token>");
  process.exit(2);
}

const PORT = 9600 + Math.floor(Math.random() * 60);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(
  EDGE,
  [
    "--headless=new", "--disable-gpu", "--hide-scrollbars",
    `--remote-debugging-port=${PORT}`, "--window-size=1440,900",
    `--user-data-dir=C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-edit-${Date.now()}`,
  ],
  { stdio: "ignore" },
);

/** 第 1 步：拿第一行的坐标（真实鼠标事件要用视口坐标）。 */
const GET_ROW = `
(() => {
  const rows = Array.from(document.querySelectorAll("tr")).filter((tr) => tr.querySelector(".idea-title"));
  if (!rows.length) return JSON.stringify({ error: "列表没有方案行" });
  const r = rows[0].getBoundingClientRect();
  return JSON.stringify({
    x: Math.round(r.left + Math.min(120, r.width / 2)),
    y: Math.round(r.top + r.height / 2),
    title: (rows[0].querySelector(".idea-title")?.textContent || "").trim().slice(0, 40),
  });
})()
`;

/** 第 2 步：抽屉里点「修订」，返回弹窗 label。 */
const CLICK_EDIT_AND_READ = `
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const out = { labels: [], drawerOpened: false, dialogOpened: false, error: null };

  // 判据：看 .el-drawer__body 的实际尺寸。
  // 不能看 .el-drawer —— 它在外层容器里宽度恒为 0（实测 0×0，但 body 是 893×815）。
  const drawerEl = () => {
    const b = document.querySelector(".el-drawer__body");
    if (!b) return null;
    const r = b.getBoundingClientRect();
    return r.width > 100 && r.height > 100 ? b.closest(".el-drawer") ?? b : null;
  };
  const drawer = drawerEl();
  out.drawerOpened = !!drawer;
  if (!drawer) { out.error = "详情抽屉没打开"; return JSON.stringify(out); }

  const btns = Array.from(drawer.querySelectorAll("button"));
  const editBtn = btns.find((b) => /修订|编辑/.test((b.textContent || "").trim()));
  if (!editBtn) {
    out.error = "抽屉里没有「修订」按钮，实际：" +
      btns.map((b) => (b.textContent || "").trim()).filter(Boolean).join(" | ").slice(0, 140);
    return JSON.stringify(out);
  }
  const r = editBtn.getBoundingClientRect();
  out.editBtnPos = { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) };
  return JSON.stringify(out);
})()
`;

/** 第 3 步：弹窗开了以后读 label。 */
const READ_DIALOG = `
(() => {
  const out = { dialogOpened: false, labels: [] };
  const dlg = Array.from(document.querySelectorAll(".el-dialog"))
    .find((d) => {
      const b = d.querySelector(".el-dialog__body") ?? d;
      const r = b.getBoundingClientRect();
      return r.width > 100 && r.height > 50;
    });
  if (!dlg) return JSON.stringify(out);
  out.dialogOpened = true;
  out.labels = Array.from(dlg.querySelectorAll(".el-form-item__label"))
    .map((el) => (el.textContent || "").trim().replace(/[:：]$/, ""))
    .filter(Boolean);
  return JSON.stringify(out);
})()
`;


/**
 * 第 4 步：改「可行性」并保存，拦截 XHR 请求体，确认三个字段真的发出去了。
 *
 * 坑：项目用 axios 不是 fetch（api/http.ts:60 `axios.create`），
 * 拦 window.fetch 什么都抓不到。axios 浏览器端走 XHR 适配器，所以拦 XMLHttpRequest。
 * 另：页面里抛异常时 CDP 返回的是 exceptionDetails 而不是 value，要分开处理。
 */
const EDIT_AND_SAVE = `
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const out = { patchBody: null, patchCount: 0, error: null };

  const dlg = Array.from(document.querySelectorAll(".el-dialog")).find((d) => {
    const b = d.querySelector(".el-dialog__body") || d;
    const r = b.getBoundingClientRect();
    return r.width > 100 && r.height > 50;
  });
  if (!dlg) { out.error = "弹窗不在"; return JSON.stringify(out); }

  window.__patched = [];
  const OrigOpen = XMLHttpRequest.prototype.open;
  const OrigSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__m = String(method || "").toUpperCase();
    this.__u = String(url || "");
    return OrigOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function (body) {
    try {
      if (this.__m === "PATCH" && this.__u.indexOf("/ideas/") >= 0) {
        window.__patched.push({ url: this.__u, body: body });
        window.__restorePath = this.__u;
      }
    } catch (e) { /* ignore */ }
    return OrigSend.apply(this, arguments);
  };

  function labelOf(item) {
    const el = item.querySelector(".el-form-item__label");
    return el ? String(el.textContent || "").trim().replace(/[:：]$/, "") : "";
  }

  const items = Array.prototype.slice.call(dlg.querySelectorAll(".el-form-item"));
  let target = null;
  for (const it of items) { if (labelOf(it) === "可行性") { target = it; break; } }
  if (!target) { out.error = "找不到「可行性」"; return JSON.stringify(out); }

  const ta = target.querySelector("textarea");
  if (!ta) { out.error = "「可行性」不是 textarea"; return JSON.stringify(out); }

  const desc = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value");
  // 备份原值，测完要还原（这个探针会真的改库，不还原会污染演示数据）
  window.__origFeasibility = ta.value;
  window.__restorePath = window.__patched.length ? "" : "";
  out.original = ta.value;
  desc.set.call(ta, "[E2E] 可行性 " + Date.now());
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  await sleep(500);

  const btns = Array.prototype.slice.call(dlg.querySelectorAll("button"));
  let saveBtn = null;
  for (const b of btns) { if (String(b.textContent || "").indexOf("保存") >= 0) { saveBtn = b; break; } }
  if (!saveBtn) { out.error = "找不到保存按钮"; return JSON.stringify(out); }
  saveBtn.click();
  await sleep(2500);

  out.patchCount = window.__patched.length;
  if (out.patchCount > 0) {
    out.patchBody = window.__patched[out.patchCount - 1].body;
  }
  XMLHttpRequest.prototype.open = OrigOpen;
  XMLHttpRequest.prototype.send = OrigSend;
  return JSON.stringify(out);
})()
`;

/**
 * 第 5 步：还原。保存成功后弹窗自动关闭，点不到按钮，
 * 所以在页面上下文里直接发一次同源 PATCH（token 从 localStorage 取）。
 */
const RESTORE_VIA_HTTP = `
(async () => {
  const out = { ok: false, error: null };
  const token = localStorage.getItem("scia_access_token") || "";
  const path = window.__restorePath;
  const val = window.__origFeasibility;
  if (!path || val === undefined) { out.error = "缺少还原参数"; return JSON.stringify(out); }
  try {
    await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PATCH", path, true);
      xhr.setRequestHeader("Content-Type", "application/json");
      xhr.setRequestHeader("Authorization", "Bearer " + token);
      xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error("HTTP " + xhr.status)));
      xhr.onerror = () => reject(new Error("网络错误"));
      xhr.send(JSON.stringify({ feasibility: val }));
    });
    out.ok = true;
  } catch (e) {
    out.error = String(e && e.message ? e.message : e);
  }
  return JSON.stringify(out);
})()
`;

async function main() {
  await sleep(2400);
  let targets = [];
  try {
    targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
  } catch {
    console.error("✗ Edge 没起来");
    child.kill();
    return 2;
  }
  const t = targets.find((x) => x.type === "page") || targets[0];
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r));

  let id = 1;
  const cdp = (m, p = {}) => {
    const i = id++;
    ws.send(JSON.stringify({ id: i, method: m, params: p }));
    return new Promise((res) => {
      const hd = (ev) => {
        const d = JSON.parse(ev.data);
        if (d.id === i) { ws.removeEventListener("message", hd); res(d.result); }
      };
      ws.addEventListener("message", hd);
    });
  };

  await cdp("Page.enable");
  await cdp("Runtime.enable");
  // 必须显式设视口：headless 下 --window-size 只定窗口，不给页面 viewport，
  // 结果 el-drawer 量到的宽度是 0，误判成「没打开」。
  await cdp("Emulation.setDeviceMetricsOverride", {
    width: 1440, height: 900, deviceScaleFactor: 1, mobile: false,
  });
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
  await sleep(1600);
  await cdp("Runtime.evaluate", {
    expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
  });
  await cdp("Runtime.evaluate", { expression: `location.replace("http://127.0.0.1:8000/ideas")` });
  await sleep(4200);

  const evalJson = async (expr) => {
    const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
    // 页面里抛异常时 r.result 是 exceptionDetails，不是 value
    if (r.exceptionDetails) {
      const desc = r.exceptionDetails.exception?.description ?? r.exceptionDetails.text ?? "未知异常";
      return { error: "页面异常：" + String(desc).split("\n")[0].slice(0, 160) };
    }
    try { return JSON.parse(r.result.value); }
    catch { return { error: "探针解析失败，原始：" + String(r.result?.value).slice(0, 120) }; }
  };

  // ---- 1. 拿第一行坐标，用真实鼠标点开详情 ----
  const rowInfo = await evalJson(GET_ROW);
  if (rowInfo.error) { console.error(`✗ ${rowInfo.error}`); child.kill(); return 1; }
  console.log(`第一行：${rowInfo.title}`);

  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", {
      type, x: rowInfo.x, y: rowInfo.y, button: "left", clickCount: 1,
    });
  }

  // ---- 2. 等抽屉 ----
  let drawer = { drawerOpened: false };
  for (let i = 0; i < 30; i++) {
    await sleep(300);
    drawer = await evalJson(CLICK_EDIT_AND_READ);
    if (drawer.drawerOpened) break;
  }
  if (!drawer.drawerOpened) { console.error(`✗ ${drawer.error ?? "抽屉没打开"}`); child.kill(); return 1; }
  if (!drawer.editBtnPos) { console.error(`✗ ${drawer.error}`); child.kill(); return 1; }

  // ---- 3. 真实鼠标点「修订」 ----
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", {
      type, x: drawer.editBtnPos.x, y: drawer.editBtnPos.y, button: "left", clickCount: 1,
    });
  }
  await sleep(1500);

  const dlg = await evalJson(READ_DIALOG);

  // ---- 4. 改「可行性」并保存，抓 PATCH 请求体 ----
  let saveResult = { patchBody: null, error: null, original: undefined };
  if (dlg.dialogOpened) {
    saveResult = await evalJson(EDIT_AND_SAVE);
  }

  // ---- 还原：保存成功后弹窗会自动关闭，点不到「保存」按钮了。
  // 改用直接发 HTTP PATCH（在页面上下文里用 axios 已配好的 http 实例不可达，
  // 就用 XHR 发一次，token 从 localStorage 取）。
  let restoreResult = { ok: null, error: null };
  if (saveResult.patchBody) {
    restoreResult = await evalJson(RESTORE_VIA_HTTP);
  }

  ws.close();
  child.kill();
  await sleep(200);

  if (!dlg.dialogOpened) { console.log("✗ 编辑弹窗没打开"); return 1; }

  const REQUIRED = ["问题", "方法", "创新点", "可行性", "资源", "风险"];
  console.log(`\n弹窗共 ${dlg.labels.length} 个字段：${dlg.labels.join(" / ")}\n`);

  let bad = 0;
  for (const want of REQUIRED) {
    const ok = dlg.labels.includes(want);
    if (!ok) bad++;
    console.log(`  ${ok ? "✓" : "✗"} ${want}`);
  }

  // ---- 请求体检查（这才是「有没有真的发出去」的证据）----
  console.log("\n保存时发出的 PATCH 请求体：");
  if (!saveResult.patchBody) {
    console.log(`  ✗ 没抓到 PATCH（${saveResult.error ?? "未知原因"}）`);
    bad++;
  } else {
    let body = null;
    try { body = JSON.parse(saveResult.patchBody); } catch { body = null; }
    if (!body) {
      console.log(`  ✗ 请求体不是 JSON：${String(saveResult.patchBody).slice(0, 120)}`);
      bad++;
    } else {
      const keys = Object.keys(body).sort();
      console.log(`  字段：${keys.join(", ")}`);
      for (const f of ["problem", "feasibility", "resources"]) {
        const present = f in body;
        if (!present) bad++;
        console.log(`  ${present ? "✓" : "✗"} 请求体含 ${f}`);
      }
      if (body.feasibility) console.log(`  ✓ feasibility 值：${String(body.feasibility).slice(0, 40)}`);
    }
  }

  if (restoreResult.ok === true) console.log("✓ 已还原原值");
  else if (restoreResult.ok === false) console.log(`⚠️ 还原失败：${restoreResult.error}（请手工改回）`);

  console.log();
  if (bad === 0) {
    console.log("✓ B1-5 达标：三格在弹窗里，且保存时真的发出去了");
    return 0;
  }
  console.log(`✗ ${bad} 项不合格`);
  return 1;
}

main().then((c) => process.exit(c));
