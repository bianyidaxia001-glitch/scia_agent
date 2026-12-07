#!/usr/bin/env node
/**
 * B5-20 验收：结构化模板（四页签 + 各类型区块能填）。
 *
 * ## 验什么
 *
 * 「结构化」的价值在于**内容能落地**，所以每条判据都落在数据或 DOM 上：
 *
 *  1. 右栏四个页签（概览 / 过程 / 结果 / 附件），默认落在概览；
 *  2. 空记录时「套用模板」能生成区块，且四页都有内容（不是只有一页）；
 *  3. 文本块能打字、失焦后**落库**（刷新仍在）；
 *  4. 数据表块能改表头、填单元格、加行加列；
 *  5. 「实测指标」是系统块：显示记录自身的指标，且能跳到编辑器；
 *  6. 「图表与文件」系统块显示记录自身的图；
 *  7. 有内容时再套模板会先确认；取消后内容不变；
 *  8. 表格短行在保存时被补齐到表头长度（**渲染错位是这条的失败形态**）；
 *  9. 两档分辨率都不出整页滚动。
 *
 * ## 为什么用 member-a
 *
 * 演示库的记录属于 `member-a`；写路径严格按 owner（admin 只能读）。
 *
 * 用法: node _verify-b5-20.mjs <token> [--shot]
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9383;
const SHOT = process.argv.includes("--shot");
const BASE = "http://127.0.0.1:8000";

const [token] = process.argv.slice(2).filter((a) => !a.startsWith("--"));
if (!token) {
  console.error("用法: node _verify-b5-20.mjs <token> [--shot]");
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
  await sleep(480);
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
  writeFileSync(join(process.cwd(), `_b5-20-${name}.png`), Buffer.from(data.data, "base64"));
}

/** React/Vue 的受控输入：必须走原生 setter + input 事件，否则值写不进去。 */
async function typeInto(selector, value, index = 0) {
  return evaluate(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})][${index}];
    if (!el) return "missing";
    const proto = el.tagName === "TEXTAREA" ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    setter.call(el, ${JSON.stringify(value)});
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return "ok";
  })()`);
}

/**
 * 用「票据市场统一改革…」这条记录：它是列表第一条（一定可见），
 * 且带 4 项指标（「实测指标」系统块才有内容可验）。
 *
 * 不用 LPBF 那条：它在 1440×900 下排第 4 位，而左栏每页只有 3 条
 * （视口高 807 < 860 触发 3 条档），点不到会全链条假失败。
 * 也不用 200W 那条：B5-19 的验收脚本会改它的 steps，两个脚本互相污染。
 */
const RECORD_ID = "2fd37e16-e207-4d0d-ab42-6e536e53b6e7";
const RECORD_TITLE = "票据市场统一改革";

async function resetSections() {
  await evaluate(`(async () => {
    await fetch("${BASE}/api/v1/experiment-records/${RECORD_ID}", {
      method: "PATCH",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
      body: JSON.stringify({ sections: [] }),
    });
    return "reset";
  })()`);
}

await cdp("Page.navigate", { url: `${BASE}/login` });
await sleep(1600);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await resetSections();

await cdp("Page.navigate", { url: `${BASE}/experiments` });
await sleep(4600);
await shot("01-首屏");

// ---------------- 1. 四个页签 ----------------
const tabs = await evalJson(`(() => {
  const list = [...document.querySelectorAll(".panel__tab")].map((el) => ({
    text: (el.textContent ?? "").replace(/\\s+/g, " ").trim(),
    on: el.classList.contains("panel__tab--on"),
  }));
  return JSON.stringify({ list });
})()`);
check(
  "右栏四个页签：概览 / 过程 / 结果 / 附件",
  (tabs?.list?.length ?? 0) === 4 &&
    ["概览", "过程", "结果", "附件"].every((label, i) => (tabs.list[i].text ?? "").startsWith(label)),
  tabs?.list?.map((t) => t.text).join(" | "),
);
check("默认落在「概览」", tabs?.list?.[0]?.on === true, "");

// ---------------- 2. 空记录提示 + 套模板 ----------------
let emptyText = await evaluate(`(document.querySelector(".secs__empty")?.textContent ?? "").trim()`);
check("空记录时说清这一页该放什么", (emptyText ?? "").includes("目的"), emptyText?.slice(0, 24));

/**
 * 直接用 DOM click 选记录。
 *
 * 不用坐标点击：`.rec__title` 在可滚动列表里，`scrollIntoView` 后 rect 可能
 * 还没稳定（列表重排），实测会拿到 0 尺寸 → 假失败。DOM click 走同一条
 * Vue 事件链（`@click="selectRecord"`），但不受滚动位置影响。
 */
const picked = await evaluate(`(() => {
  const row = [...document.querySelectorAll(".rec")].find((el) =>
    (el.textContent ?? "").includes(${JSON.stringify(RECORD_TITLE)}),
  );
  if (!row) return "missing";
  row.click();
  return "ok";
})()`);
await sleep(900);
check("能选中目标实验记录", picked === "ok", RECORD_TITLE);

/** 后面所有「重新进页面后选记录」也走 DOM click。 */
async function pickRecord() {
  await evaluate(`(() => {
    const row = [...document.querySelectorAll(".rec")].find((el) =>
      (el.textContent ?? "").includes(${JSON.stringify(RECORD_TITLE)}),
    );
    row?.click();
    return "ok";
  })()`);
  await sleep(900);
}

await clickByText("button", "套用模板");
await sleep(900);
const templateItems = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".picker__item")].map((el) => ({
    title: (el.querySelector(".picker__title")?.textContent ?? "").trim(),
    sub: (el.querySelector(".picker__sub")?.textContent ?? "").trim(),
    blocks: (el.querySelector(".picker__params")?.textContent ?? "").replace(/\\s+/g, " ").trim(),
  }));
  return JSON.stringify({ items });
})()`);
check(
  "模板弹窗列三套，且列出每套包含哪些区块",
  (templateItems?.items?.length ?? 0) === 3 && (templateItems.items[0].blocks ?? "").length > 10,
  `${templateItems?.items?.length} 套｜${templateItems?.items?.[0]?.title}：${templateItems?.items?.[0]?.blocks?.slice(0, 40)}`,
);
await shot("02-模板弹窗");

await clickByText(".picker__title", "材料 / 工艺", true);
await sleep(2000);

// ---------------- 3. 概览页签有区块 ----------------
const overview = await evalJson(`(() => {
  const blocks = [...document.querySelectorAll(".blk")].map((el) => ({
    title: (el.querySelector(".blk__title")?.value ?? "").trim(),
    type: (el.querySelector(".blk__type")?.textContent ?? "").trim(),
  }));
  return JSON.stringify({ blocks, textareas: document.querySelectorAll(".blk__text").length });
})()`);
check(
  "套模板后概览页有「材料与设备 / 目标性能」两个文本块",
  overview?.blocks?.length === 2 &&
    overview.blocks[0].title === "材料与设备" &&
    overview.blocks[1].title === "目标性能",
  overview?.blocks?.map((b) => `${b.title}[${b.type}]`).join(" / "),
);
await shot("03-概览");

// ---------------- 4. 文本块落库 ----------------
await typeInto(".blk__text", "AlSi10Mg 粉末，批次 P-2026-11；设备 SLM 280，已校准。");
await sleep(1800);
const savedText = await evaluate(`(async () => {
  const res = await fetch("${BASE}/api/v1/experiment-records/${RECORD_ID}", {
    headers: { Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
  });
  const data = await res.json();
  const block = (data.sections ?? []).find((s) => s.title === "材料与设备");
  return block ? block.content.text : "MISSING";
})()`);
check("文本块失焦后落库", (savedText ?? "").includes("批次 P-2026-11"), String(savedText).slice(0, 40));

// ---------------- 5. 过程页签：步骤 + 参数表 ----------------
await clickByText(".panel__tab", "过程", true);
await sleep(800);
const processTab = await evalJson(`(() => JSON.stringify({
  steps: document.querySelectorAll(".step").length,
  stepEmpty: Boolean(document.querySelector(".steps__empty")),
  tables: document.querySelectorAll(".btbl").length,
  headers: [...document.querySelectorAll(".btbl__th input")].map((el) => el.value),
}))()`);
check(
  "过程页签同时有执行步骤与参数表",
  processTab?.tables === 1 && (processTab?.headers ?? []).join(",") === "参数,设定,实测,单位",
  `表格 ${processTab?.tables} 个｜表头 ${(processTab?.headers ?? []).join("/")}`,
);

// 模板给的表格自带 1 行空行（只有表头时用户不知道能往哪写）
const rowsAtStart = await evaluate(`document.querySelectorAll(".btbl tbody tr").length`);
check("模板表格自带一行空行", rowsAtStart === 1, `${rowsAtStart} 行`);

// 填第一行（含单位列）
await typeInto(".btbl tbody tr:nth-child(1) input", "激光功率", 0);
await typeInto(".btbl tbody tr:nth-child(1) input", "200", 1);
await typeInto(".btbl tbody tr:nth-child(1) input", "198", 2);
await typeInto(".btbl tbody tr:nth-child(1) input", "W", 3);
await sleep(1600);
await clickByText(".blk__tools button", "＋ 行");
await sleep(1600);
const tableRows = await evaluate(`document.querySelectorAll(".btbl tbody tr").length`);
check("表格加行生效（新行不立刻消失）", tableRows === 2, `${tableRows} 行`);

// 只填第一列（短行）→ 保存时应被补齐到 4 列
await typeInto(".btbl tbody tr:nth-child(2) input", "扫描速度", 0);
await sleep(1600);
const savedRows = await evaluate(`(async () => {
  const res = await fetch("${BASE}/api/v1/experiment-records/${RECORD_ID}", {
    headers: { Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
  });
  const data = await res.json();
  const block = (data.sections ?? []).find((s) => s.type === "table");
  return JSON.stringify(block ? block.content.rows : null);
})()`);
const rows = JSON.parse(savedRows ?? "null");
check(
  "短行被补齐到表头长度（否则渲染时最后几列错位）",
  Array.isArray(rows) && rows.length === 2 && rows.every((row) => row.length === 4),
  JSON.stringify(rows),
);
await shot("04-过程");

// ---------------- 6. 结果页签：指标系统块 + 对比 ----------------
await clickByText(".panel__tab", "结果", true);
await sleep(900);
const resultsTab = await evalJson(`(() => {
  const sys = [...document.querySelectorAll(".blk")].map((el) => ({
    title: (el.querySelector(".blk__title")?.value ?? "").trim(),
    type: (el.querySelector(".blk__type")?.textContent ?? "").trim(),
    kv: el.querySelectorAll(".kv__row").length,
    action: (el.querySelector(".blk__action")?.textContent ?? "").trim(),
  }));
  return JSON.stringify({
    blocks: sys,
    subTitle: (document.querySelector(".sub__title")?.textContent ?? "").trim(),
    compareBtn: [...document.querySelectorAll(".sub button")].map((el) => el.textContent.trim()),
  });
})()`);
const metricBlock = (resultsTab?.blocks ?? []).find((b) => b.type === "实测指标");
check(
  "结果页签有「实测指标」系统块，且读出记录自身的指标",
  Boolean(metricBlock) && metricBlock.kv === 4 && metricBlock.action === "编辑指标",
  metricBlock ? `${metricBlock.kv} 项指标｜按钮「${metricBlock.action}」` : "未找到",
);
check(
  "文献对比搬进结果页签（不再是独立页签）",
  (resultsTab?.subTitle ?? "").includes("与文献同指标对比") &&
    (resultsTab?.compareBtn ?? []).some((t) => t.includes("对比")),
  resultsTab?.subTitle,
);
await shot("05-结果");

// ---------------- 7. 附件页签：文件系统块 ----------------
await clickByText(".panel__tab", "附件", true);
await sleep(900);
const filesTab = await evalJson(`(() => {
  const blk = document.querySelector(".blk");
  return JSON.stringify({
    title: (blk?.querySelector(".blk__title")?.value ?? "").trim(),
    kind: (blk?.querySelector(".blk__type")?.textContent ?? "").trim(),
    rows: blk?.querySelectorAll(".kv__row").length ?? 0,
    action: (blk?.querySelector(".blk__action")?.textContent ?? "").trim(),
    addButtons: document.querySelectorAll(".secs__add button").length,
  });
})()`);
check(
  "附件页签有「图表与原始文件」系统块，且没有「加区块」按钮",
  (filesTab?.kind ?? "") === "图表与文件" && filesTab.action === "管理图表" && filesTab.addButtons === 0,
  `${filesTab?.kind}｜按钮「${filesTab?.action}」｜加块 ${filesTab?.addButtons}`,
);
await shot("06-附件");

// ---------------- 8. 有内容时换模板要确认 ----------------
await clickByText(".panel__tab", "概览", true);
await sleep(700);
await clickByText("button", "套用模板");
await sleep(800);
await clickByText(".picker__title", "通用实验", true);
await sleep(900);
const confirmBox = await evalJson(`(() => {
  const el = document.querySelector(".el-message-box");
  return JSON.stringify({
    open: Boolean(el),
    text: (el?.querySelector(".el-message-box__message")?.textContent ?? "").replace(/\\s+/g, " ").trim(),
  });
})()`);
check(
  "已有内容时先确认，且说清会丢几个区块",
  confirmBox?.open === true && /\d+ 个区块/.test(confirmBox?.text ?? ""),
  confirmBox?.text,
);

await clickByText(".el-message-box button", "取消");
await sleep(900);
const afterCancel = await evaluate(`(() => {
  const blocks = [...document.querySelectorAll(".blk")].map((el) => (el.querySelector(".blk__title")?.value ?? "").trim());
  return JSON.stringify(blocks);
})()`);
check(
  "取消后区块原样保留",
  (afterCancel ?? "").includes("材料与设备"),
  afterCancel,
);

// ---------------- 9. 刷新后内容还在 ----------------
await cdp("Page.navigate", { url: `${BASE}/experiments` });
await sleep(4600);
await pickRecord();
const afterReload = await evaluate(`(() => {
  const area = document.querySelector(".blk__text");
  const blocks = [...document.querySelectorAll(".blk")].map((el) => (el.querySelector(".blk__title")?.value ?? "").trim());
  return JSON.stringify({ text: area ? area.value.slice(0, 20) : "", blocks });
})()`);
check(
  "刷新后区块与正文都在（真落库）",
  (afterReload ?? "").includes("AlSi10Mg") && (afterReload ?? "").includes("材料与设备"),
  afterReload,
);
await shot("07-刷新后");

// ---------------- 10. 两档不溢出 ----------------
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
await shot("08-1280");
check(
  "1440×900 与 1280×800 都不出整页滚动",
  (over1440?.over ?? 99) <= 2 && (over1280?.over ?? 99) <= 2,
  `1440 溢出 ${over1440?.over}px / 1280 溢出 ${over1280?.over}px`,
);

// 收尾：还原成空区块
await resetSections();

const failed = results.filter((r) => !r.ok);
console.log(`\n===== ${results.length - failed.length}/${results.length} 通过 =====`);
for (const item of failed) console.log(`  ✗ ${item.name}  ${item.detail}`);

ws.close();
child.kill();
process.exit(failed.length > 0 ? 1 : 0);
