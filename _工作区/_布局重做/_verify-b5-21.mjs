#!/usr/bin/env node
/**
 * B5-21 验收：实验记录附件（白名单 / 50MB / 强制下载 / zip 只存不解压）。
 *
 * ## 为什么大部分判据在接口层而不是 DOM
 *
 * 附件这一项的价值 90% 在**安全边界**上，而那在界面上完全看不出来：
 * 一个 `.csv` 里其实是 HTML，页面上就是一条正常的文件名。
 * 所以这里同时验两层：
 *
 * - **接口层**（用页面里的 fetch 带真 token）：白名单、大小、下载三个 header、
 *   zip 炸弹拒绝、越权 404；
 * - **DOM 层**：附件列表能看、能下、能删、刷新后仍在，且 **原生 file input
 *   真的被隐藏**（不隐藏时会变成一个可见的「选择文件」控件 —— B5-17 踩过）。
 *
 * 用法: node _verify-b5-21.mjs <token> [--shot]
 */
import { spawn } from "node:child_process";
import { existsSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9386;
const SHOT = process.argv.includes("--shot");
const BASE = "http://127.0.0.1:8000";

const [token] = process.argv.slice(2).filter((a) => !a.startsWith("--"));
if (!token) {
  console.error("用法: node _verify-b5-21.mjs <token> [--shot]");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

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
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,900",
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
  if (result?.exceptionDetails) console.log("  ⚠ 异常：", result.exceptionDetails.text);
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

async function clickAt(x, y) {
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
  }
  await sleep(450);
}

async function clickByText(selector, text, contains = false) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((node) => {
      const value = (node.textContent ?? "").trim();
      return ${contains ? `value.includes(${JSON.stringify(text)})` : `value === ${JSON.stringify(text)}`};
    });
    if (!el) return JSON.stringify({ ok: false });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return JSON.stringify({ ok: false, why: "zero" });
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (!box?.ok) return false;
  await clickAt(box.x, box.y);
  return true;
}

async function shot(name) {
  if (!SHOT) return;
  const data = await cdp("Page.captureScreenshot", { format: "png" });
  writeFileSync(join(process.cwd(), `_b5-21-${name}.png`), Buffer.from(data.data, "base64"));
}

/** 用页面里的 fetch 打接口（带真 token），返回 { status, headers, body } */
async function api(method, path, init = {}) {
  const raw = await evaluate(`(async () => {
    const res = await fetch("${BASE}${path}", {
      method: ${JSON.stringify(method)},
      headers: { Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
      ${init.rawBody ? `body: ${init.rawBody},` : ""}
      ${init.body ? `body: ${JSON.stringify(init.body)},` : ""}
      ${init.headers ? `headers: ${JSON.stringify(init.headers)},` : ""}
    });
    const text = await res.text();
    return JSON.stringify({
      status: res.status,
      headers: Object.fromEntries(res.headers.entries()),
      body: text.slice(0, 600),
    });
  })()`);
  return JSON.parse(raw ?? "null");
}

/** 在页面里构造一个 File 并 POST（模拟真实上传，不依赖本机文件系统） */
async function uploadFile(recordId, name, contentBase64, type = "application/octet-stream") {
  const raw = await evaluate(`(async () => {
    const bin = atob(${JSON.stringify(contentBase64)});
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const file = new File([bytes], ${JSON.stringify(name)}, { type: ${JSON.stringify(type)} });
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("${BASE}/api/v1/experiment-records/${recordId}/attachments", {
      method: "POST",
      headers: { Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
      body: form,
    });
    const text = await res.text();
    return JSON.stringify({ status: res.status, body: text.slice(0, 400) });
  })()`);
  return JSON.parse(raw ?? "null");
}

const RECORD_ID = "2fd37e16-e207-4d0d-ab42-6e536e53b6e7";
const RECORD_TITLE = "票据市场统一改革";
const b64 = (text) => Buffer.from(text, "utf-8").toString("base64");

/** 清空该记录的附件（每次重跑都从零开始，避免 20 个上限把测试自身挡住） */
async function resetAttachments() {
  const list = await api("GET", `/api/v1/experiment-records/${RECORD_ID}/attachments`);
  for (const row of JSON.parse(list?.body ?? "[]")) {
    await api("DELETE", `/api/v1/experiment-records/${RECORD_ID}/attachments/${row.id}`);
  }
}

await cdp("Page.navigate", { url: `${BASE}/login` });
await sleep(1600);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);

// ---------------- 接口层：白名单 ----------------
// 先把页面停在同源地址，fetch 才能带 localStorage 里的 token
await cdp("Page.navigate", { url: `${BASE}/experiments` });
await sleep(4600);
await resetAttachments();

const csvUpload = await uploadFile(RECORD_ID, "试验数据.csv", b64("a,b\n1,2\n"));
check("csv 能上传（201）", csvUpload?.status === 201, `status=${csvUpload?.status}`);

const htmlUpload = await uploadFile(RECORD_ID, "evil.html", b64("<script>alert(1)</script>"), "text/html");
check(
  "HTML 被白名单拒绝（415）",
  htmlUpload?.status === 415 && (htmlUpload?.body ?? "").includes("UNSUPPORTED_ATTACHMENT_TYPE"),
  `status=${htmlUpload?.status}`,
);

const exeUpload = await uploadFile(RECORD_ID, "evil.exe", b64("MZ"));
check("exe 被拒绝", exeUpload?.status === 415, `status=${exeUpload?.status}`);

// ---------------- 接口层：下载三个 header ----------------
const list = await api("GET", `/api/v1/experiment-records/${RECORD_ID}/attachments`);
const rows = JSON.parse(list?.body ?? "[]");
const csvId = rows[0]?.id;

const dl = await api("GET", `/api/v1/experiment-records/${RECORD_ID}/attachments/${csvId}/file`);
const disposition = dl?.headers?.["content-disposition"] ?? "";
check(
  "下载是强行 attachment（不在浏览器里渲染）",
  disposition.startsWith("attachment;"),
  disposition.slice(0, 60),
);
check(
  "下载带 nosniff（禁止浏览器猜类型）",
  (dl?.headers?.["x-content-type-options"] ?? "") === "nosniff",
  dl?.headers?.["x-content-type-options"],
);
check(
  "下载不暴露真实类型（octet-stream）",
  (dl?.headers?.["content-type"] ?? "").startsWith("application/octet-stream"),
  dl?.headers?.["content-type"],
);

// ---------------- 接口层：zip 炸弹 ----------------
/* 压缩炸弹必须是**真的 zip**：把 1 MB 全零 deflate 进包里（约 1.1 KB），
   压缩比 ~900:1。第一版直接把 1 MB 全零当 zip 内容传 ——
   那是「损坏的压缩包」，命中的是 BAD_ZIP 而不是体积/比例判据，判据本身就测歪了。 */
const bombBuf = (() => {
  const raw = readFileSync(join(process.cwd(), "_zeros.zip"));
  return raw.toString("base64");
})();
const bomb = await uploadFile(RECORD_ID, "zeros.zip", bombBuf);
check(
  "压缩炸弹被拒（压缩比异常）",
  bomb?.status === 400 && (bomb?.body ?? "").includes("ZIP_SUSPICIOUS"),
  `status=${bomb?.status}`,
);

const fakeZip = await uploadFile(RECORD_ID, "fake.zip", b64("not a zip"));
check(
  "假 zip 报「不是有效压缩包」而不是 500",
  fakeZip?.status === 400 && (fakeZip?.body ?? "").includes("BAD_ZIP"),
  `status=${fakeZip?.status}`,
);

// ---------------- 接口层：越权 ----------------
const noAuth = await evaluate(`(async () => {
  const res = await fetch("${BASE}/api/v1/experiment-records/${RECORD_ID}/attachments/${csvId}/file");
  return String(res.status);
})()`);
check("无 token 取文件是 401", noAuth === "401", `status=${noAuth}`);

// ---------------- DOM 层：附件页签 ----------------
const picked = await evaluate(`(() => {
  const row = [...document.querySelectorAll(".rec")].find((el) =>
    (el.textContent ?? "").includes(${JSON.stringify(RECORD_TITLE)}),
  );
  row?.click();
  return row ? "ok" : "missing";
})()`);
await sleep(900);
check("能选中目标记录", picked === "ok", RECORD_TITLE);

await clickByText(".panel__tab", "附件", true);
await sleep(900);

const attachUi = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".kv__row--file")].map((el) => ({
    name: (el.querySelector(".kv__k")?.textContent ?? "").trim(),
    tag: (el.querySelector(".kv__tag")?.textContent ?? "").trim(),
    size: (el.querySelector(".kv__v")?.textContent ?? "").trim(),
    hasDownload: Boolean(el.querySelector(".kv__link")),
    hasDelete: Boolean(el.querySelector(".kv__del")),
  }));
  const input = document.querySelector(".attach-input");
  const btn = [...document.querySelectorAll(".blk__action")]
    .map((el) => el.textContent.trim())
    .find((t) => t.includes("上传附件"));
  return JSON.stringify({
    rows,
    inputHidden: input ? getComputedStyle(input).display === "none" : null,
    accept: input?.getAttribute("accept") ?? "",
    uploadLabel: btn ?? "",
  });
})()`);

check(
  "附件页列出刚上传的 csv（文件名 / 类型 / 体积）",
  (attachUi?.rows?.length ?? 0) === 1 &&
    attachUi.rows[0].name === "试验数据.csv" &&
    attachUi.rows[0].tag === "数据表" &&
    attachUi.rows[0].size === "1 KB",
  JSON.stringify(attachUi?.rows?.[0] ?? null),
);
check(
  "每行有「下载」与「删除」两个动作",
  attachUi?.rows?.[0]?.hasDownload === true && attachUi?.rows?.[0]?.hasDelete === true,
  "",
);
check(
  "原生 file input 真的被隐藏（否则页面上多一个「选择文件」控件）",
  attachUi?.inputHidden === true,
  `display:none=${attachUi?.inputHidden}`,
);
check(
  "file input 的 accept 与后端白名单一致",
  (attachUi?.accept ?? "").includes(".csv") && (attachUi?.accept ?? "").includes(".zip"),
  attachUi?.accept,
);
check(
  "上传按钮显示「已用/上限」",
  (attachUi?.uploadLabel ?? "").includes("1/20"),
  attachUi?.uploadLabel,
);
await shot("01-附件列表");

// ---------------- DOM 层：上传第二个附件 ----------------
// 用 DOM 直接触发 change（真点「选择文件」在 headless 里拿不到系统对话框）
await evaluate(`(() => {
  const input = document.querySelector(".attach-input");
  const file = new File([new Uint8Array([104,105])], "说明.txt", { type: "text/plain" });
  const dt = new DataTransfer();
  dt.items.add(file);
  input.files = dt.files;
  input.dispatchEvent(new Event("change", { bubbles: true }));
  return "ok";
})()`);
await sleep(2000);

const afterUpload = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".kv__row--file")].map((el) => ({
    name: (el.querySelector(".kv__k")?.textContent ?? "").trim(),
    tag: (el.querySelector(".kv__tag")?.textContent ?? "").trim(),
  }));
  return JSON.stringify({ rows });
})()`);
check(
  "界面上传后列表变成两条（含 txt）",
  (afterUpload?.rows?.length ?? 0) === 2 &&
    afterUpload.rows.some((r) => r.name === "说明.txt" && r.tag === "文本"),
  afterUpload?.rows?.map((r) => `${r.name}[${r.tag}]`).join(" / "),
);

// ---------------- DOM 层：删一个 ----------------
await evaluate(`(() => {
  const rows = [...document.querySelectorAll(".kv__row--file")];
  const target = rows.find((el) => (el.textContent ?? "").includes("说明.txt"));
  target?.querySelector(".kv__del")?.click();
  return "clicked";
})()`);
await sleep(700);
await clickByText(".el-message-box button", "删除");
await sleep(1600);

const afterDelete = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".kv__row--file")].map((el) =>
    (el.querySelector(".kv__k")?.textContent ?? "").trim(),
  );
  return JSON.stringify({ rows });
})()`);
check(
  "删除后列表只剩 csv（先确认再删）",
  (afterDelete?.rows?.length ?? 0) === 1 && (afterDelete?.rows?.[0] ?? "").includes("试验数据"),
  afterDelete?.rows?.join(" / "),
);

// ---------------- 刷新后仍在 ----------------
await cdp("Page.navigate", { url: `${BASE}/experiments` });
await sleep(4600);
await evaluate(`(() => {
  const row = [...document.querySelectorAll(".rec")].find((el) =>
    (el.textContent ?? "").includes(${JSON.stringify(RECORD_TITLE)}),
  );
  row?.click();
})()`);
await sleep(900);
await clickByText(".panel__tab", "附件", true);
await sleep(900);
const afterReload = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".kv__row--file")].map((el) =>
    (el.querySelector(".kv__k")?.textContent ?? "").trim(),
  );
  return JSON.stringify({ rows });
})()`);
check(
  "刷新后附件仍在（真落库）",
  (afterReload?.rows?.length ?? 0) === 1,
  afterReload?.rows?.join(" / "),
);
await shot("02-刷新后");

// ---------------- 图表区仍在（附件没把「图表」挤掉） ----------------
const bothSections = await evalJson(`(() => {
  const subs = [...document.querySelectorAll(".blk__sub")].map((el) => el.textContent.trim());
  return JSON.stringify({ subs });
})()`);
check(
  "附件与图表分两段列（用户分得清该传哪种）",
  (bothSections?.subs ?? []).includes("图表") && (bothSections?.subs ?? []).includes("附件"),
  bothSections?.subs?.join(" / "),
);

// ---------------- 两档不溢出 ----------------
const over1440 = await evalJson(`(() => {
  const main = document.querySelector(".layout__main");
  return JSON.stringify({ over: main.scrollHeight - main.clientHeight });
})()`);
await cdp("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false });
await sleep(1000);
const over1280 = await evalJson(`(() => {
  const main = document.querySelector(".layout__main");
  return JSON.stringify({ over: main.scrollHeight - main.clientHeight });
})()`);
await shot("03-1280");
check(
  "1440×900 与 1280×800 都不出整页滚动",
  (over1440?.over ?? 99) <= 2 && (over1280?.over ?? 99) <= 2,
  `1440 溢出 ${over1440?.over}px / 1280 溢出 ${over1280?.over}px`,
);

// 收尾：清掉测试附件
await resetAttachments();

const failed = results.filter((r) => !r.ok);
console.log(`\n===== ${results.length - failed.length}/${results.length} 通过 =====`);
for (const item of failed) console.log(`  ✗ ${item.name}  ${item.detail}`);

ws.close();
child.kill();
process.exit(failed.length > 0 ? 1 : 0);
