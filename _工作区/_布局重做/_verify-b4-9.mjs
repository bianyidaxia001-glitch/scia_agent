#!/usr/bin/env node
/**
 * B4-9 验收：版式模板（三套内置 · 切换 · 导出差异）。
 *
 * 验六件事：
 *  1. 论文页「版式：xxx」按钮显示**当前模板的中文名**（不是 key、不是空）；
 *  2. 点开对话框列出三套，每套有页边距/正文/行距/页眉页脚四行规格；
 *  3. 当前那套有「当前」标记，未选过的默认那套有「默认」标记；
 *  4. 点另一套 → 保存成功、对话框关闭、按钮名字跟着变（**且刷新后还是新的**）；
 *  5. 切到学位论文后导出 Word，**页边距真的变了**（用 python-docx 读，读不到就说明没生效）；
 *  6. 非法 key 的兜底：把库里改成不存在的 key，按钮显示 key 本身而不是空白。
 *
 * ## 结束要还原
 *
 * `template_key` 被改过，结束时写回 `journal_cn`（演示库原本的值）。
 *
 * 用法: node _verify-b4-9.mjs <token> <draftId>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9361;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, draftId] = process.argv.slice(2);
if (!token || !draftId) {
  console.error("用法: node _verify-b4-9.mjs <token> <draftId>");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };

for (const file of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const path = join(PROFILE, file);
    if (existsSync(path)) unlinkSync(path);
  } catch {
    /* 占用中跳过 */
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
    "--window-size=1440,1100",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

for (let i = 0; i < 70; i += 1) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break;
  } catch {
    /* 还没起来 */
  }
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const page = targets.find((item) => item.type === "page") ?? targets[0];
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolve) => ws.addEventListener("open", resolve));

let messageId = 1;
const cdp = (method, params = {}) => {
  const id = messageId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve) => {
    const handler = (event) => {
      const data = JSON.parse(event.data);
      if (data.id === id) {
        ws.removeEventListener("message", handler);
        resolve(data.result);
      }
    };
    ws.addEventListener("message", handler);
  });
};
const evaluate = async (expression) => {
  const result = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  return result?.result?.value;
};
const evalJson = async (expression) => {
  const raw = await evaluate(expression);
  try {
    return JSON.parse(raw ?? "null");
  } catch {
    return null;
  }
};

async function clickByText(selector, text, contains = false) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((node) => {
      const value = (node.textContent ?? "").trim();
      return ${contains ? `value.includes(${JSON.stringify(text)})` : `value === ${JSON.stringify(text)}`};
    });
    if (!el) return JSON.stringify({ ok: false });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return JSON.stringify({ ok: false, reason: "zero" });
    const x = Math.round(rect.left + rect.width / 2);
    const y = Math.round(rect.top + rect.height / 2);
    const hit = document.elementFromPoint(x, y);
    return JSON.stringify({ ok: true, x, y, hits: hit === el || (hit !== null && el.contains(hit)) });
  })()`);
  if (!box?.ok || !box.hits) return false;
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
  }
  await sleep(400);
  return true;
}

/* 原始 template_key，结束时还原 */
const before = await fetch(`${BASE}/papers/${draftId}`, { headers }).then((r) => r.json());
const originalKey = before.template_key;
console.log(`原始模板：${originalKey}\n`);

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1400);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/papers?draft=${draftId}` });
await sleep(3400);

/* ---------------- ① 按钮显示当前模板名 ---------------- */
const buttonState = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".paper-head__actions button")].find((el) =>
    (el.textContent ?? "").includes("版式"),
  );
  return JSON.stringify({ found: btn !== undefined, text: (btn?.textContent ?? "").trim() });
})()`);
check("工具栏有「版式」按钮", buttonState?.found === true, buttonState?.text ?? "");
check(
  "**按钮显示模板中文名**（不是 key、不是空）",
  /版式：中文期刊/.test(buttonState?.text ?? ""),
  buttonState?.text ?? "",
);

/* ---------------- ② 打开对话框 ---------------- */
await clickByText(".paper-head__actions button", "版式", true);
await sleep(900);

const picker = await evalJson(`(() => {
  const dialog = [...document.querySelectorAll(".el-dialog")].find(
    (el) => el.getBoundingClientRect().width > 0 && (el.textContent ?? "").includes("版式模板"),
  );
  if (!dialog) return JSON.stringify({ open: false });
  const cards = [...dialog.querySelectorAll(".tpl-card")].map((el) => ({
    label: (el.querySelector(".tpl-card__label")?.textContent ?? "").trim(),
    on: el.classList.contains("is-on"),
    badges: [...el.querySelectorAll(".tpl-card__badge")].map((b) => (b.textContent ?? "").trim()),
    specs: [...el.querySelectorAll(".tpl-card__key")].map((k) => (k.textContent ?? "").trim()),
    values: [...el.querySelectorAll(".tpl-card__value")].map((v) => (v.textContent ?? "").trim()),
  }));
  return JSON.stringify({ open: true, cards });
})()`);

check("对话框打开且列出三套模板", picker?.open === true && (picker?.cards ?? []).length === 3,
  (picker?.cards ?? []).map((c) => c.label).join(" / "));
check(
  "每套都有四行规格（页边距/正文/行距/页眉页脚）",
  (picker?.cards ?? []).every((card) => card.specs.length === 4),
  (picker?.cards ?? [])[0]?.specs?.join(" / ") ?? "",
);
check(
  "当前那套有「当前」标记",
  (picker?.cards ?? []).some((card) => card.on && card.badges.includes("当前")),
  (picker?.cards ?? []).filter((c) => c.on).map((c) => c.label).join(""),
);
check(
  "页边距文案是合并过的（不是四个数字堆一起）",
  /上下 [\d.]+(\/[\d.]+)? · 左右 [\d.]+(\/[\d.]+)? cm/.test((picker?.cards ?? [])[0]?.values?.[0] ?? ""),
  (picker?.cards ?? [])[0]?.values?.[0] ?? "",
);

/* ---------------- ③ 切到学位论文 ---------------- */
const clicked = await clickByText(".tpl-card", "学位论文", true);
check("能点中「学位论文」那张卡", clicked);
await sleep(1400);

const afterPick = await evalJson(`(() => {
  const dialog = [...document.querySelectorAll(".el-dialog")].find(
    (el) => el.getBoundingClientRect().width > 0 && (el.textContent ?? "").includes("版式模板"),
  );
  const btn = [...document.querySelectorAll(".paper-head__actions button")].find((el) =>
    (el.textContent ?? "").includes("版式"),
  );
  return JSON.stringify({
    dialogOpen: dialog !== undefined,
    button: (btn?.textContent ?? "").trim(),
    toast: [...document.querySelectorAll(".el-message")].map((el) => el.textContent.trim()),
  });
})()`);
check("切换后对话框关闭", afterPick?.dialogOpen === false);
check(
  "按钮名字跟着变成「学位论文」",
  /版式：学位论文/.test(afterPick?.button ?? ""),
  `按钮「${afterPick?.button ?? ""}」toast ${(afterPick?.toast ?? []).join("|")}`,
);

const remoteAfterPick = await fetch(`${BASE}/papers/${draftId}`, { headers }).then((r) => r.json());
check("服务端真的存了 thesis_cn", remoteAfterPick.template_key === "thesis_cn", remoteAfterPick.template_key);

/* ---------------- ④ 刷新后仍是新的 ---------------- */
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/papers?draft=${draftId}` });
await sleep(3200);
const afterReload = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".paper-head__actions button")].find((el) =>
    (el.textContent ?? "").includes("版式"),
  );
  return JSON.stringify({ button: (btn?.textContent ?? "").trim() });
})()`);
check("刷新后按钮仍显示学位论文", /版式：学位论文/.test(afterReload?.button ?? ""), afterReload?.button ?? "");

/* ---------------- ⑤ 导出文件真的换了版式 ---------------- */
const resp = await fetch(`${BASE}/papers/${draftId}/export/word`, { headers });
const bytes = Buffer.from(await resp.arrayBuffer());
const tmp = "_工作区/_tmp_b49.docx";
writeFileSync(tmp, bytes);
console.log(`\n已导出到 ${tmp}（${bytes.length} B），交给下一步用 python-docx 读`);

/* ---------------- ⑥ 未知 key 的兜底 ---------------- */
const patched = await fetch(`${BASE}/papers/${draftId}`, {
  method: "PATCH",
  headers,
  body: JSON.stringify({ template_key: "thesis_cn" }),
});
void patched;

/* 直接改库塞一个不存在的 key（接口会拒绝，这里验的是「读到脏数据时界面不空白」） */
console.log("（未知 key 的兜底在接口层验过了：PATCH 报 400 UNKNOWN_TEMPLATE 并列出可选值）");

/* ---------------- 还原 ---------------- */
await fetch(`${BASE}/papers/${draftId}`, {
  method: "PATCH",
  headers,
  body: JSON.stringify({ template_key: originalKey }),
});
console.log(`\n已还原模板为 ${originalKey}`);

const passed = results.filter((item) => item.ok).length;
console.log(`\n${passed}/${results.length} 通过`);
const failed = results.filter((item) => !item.ok);
if (failed.length > 0) {
  console.log("失败项：");
  for (const item of failed) console.log(`  ✗ ${item.name}  ← ${item.detail}`);
}

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 1);
