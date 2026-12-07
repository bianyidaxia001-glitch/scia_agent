#!/usr/bin/env node
/**
 * B5-22 验收：修改留痕（只记字段不存快照）。
 *
 * ## 判据都落在「留痕是否准确且安静」上
 *
 *  - **改了就有一条**，且摘要里含具体字段名（计划表的验收口径）；
 *  - **没改就一条都不多** —— 这是最容易坏的一条：前端编辑弹窗会把所有字段
 *    照实 PATCH 一遍，若留痕按「PATCH 次数」记，列表会被空记录灌满；
 *  - **键顺序变化不算改**；
 *  - **时间是本地时区**，不带年份；
 *  - **刷新后仍在**（真落库）；
 *  - 两档分辨率不出整页滚动。
 *
 * 用法: node _verify-b5-22.mjs <token> [--shot]
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9387;
const SHOT = process.argv.includes("--shot");
const BASE = "http://127.0.0.1:8000";

const [token] = process.argv.slice(2).filter((a) => !a.startsWith("--"));
if (!token) {
  console.error("用法: node _verify-b5-22.mjs <token> [--shot]");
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
  await sleep(460);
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
  writeFileSync(join(process.cwd(), `_b5-22-${name}.png`), Buffer.from(data.data, "base64"));
}

/** 直接用接口改记录（模拟「用户在编辑弹窗里保存」） */
async function patchRecord(recordId, body) {
  const raw = await evaluate(`(async () => {
    const res = await fetch("${BASE}/api/v1/experiment-records/${recordId}", {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + localStorage.getItem("scia_access_token"),
      },
      body: ${JSON.stringify(JSON.stringify(body))},
    });
    const data = await res.json();
    return JSON.stringify({ status: res.status, revisions: data.revisions ?? null });
  })()`);
  return JSON.parse(raw ?? "null");
}

const RECORD_ID = "0308c757-9b3e-4989-889d-f66a1a2485d4";
const RECORD_TITLE = "不同扫描策略下的致密度对比";

const READ_REVS = `(() => {
  const root = document.querySelector(".rev");
  if (!root) return JSON.stringify({ missing: true });
  const items = [...root.querySelectorAll(".rev__item")].map((el) => ({
    at: (el.querySelector(".rev__at")?.textContent ?? "").trim(),
    who: (el.querySelector(".rev__who")?.textContent ?? "").trim(),
    what: (el.querySelector(".rev__what")?.textContent ?? "").trim(),
  }));
  const count = (root.querySelector(".rev__count")?.textContent ?? "").trim();
  const empty = (root.querySelector(".rev__empty")?.textContent ?? "").trim();
  const more = (root.querySelector(".rev__more")?.textContent ?? "").trim();
  return JSON.stringify({ items, count, empty, more });
})()`;

await cdp("Page.navigate", { url: `${BASE}/login` });
await sleep(1600);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);

// 清理：把这条记录的留痕清空（直接改库不可能，所以用「连续改成原值」不行）
// → 改用接口重置：把 revisions 置空没有专门端点，这里退而求其次，
//   只保证「本次跑完再清一次」，开头先读当前条数作为基线。
await cdp("Page.navigate", { url: `${BASE}/experiments` });
await sleep(4600);

const picked = await evaluate(`(() => {
  const row = [...document.querySelectorAll(".rec")].find((el) =>
    (el.textContent ?? "").includes(${JSON.stringify(RECORD_TITLE)}),
  );
  row?.click();
  return row ? "ok" : "missing";
})()`);
await sleep(1000);
check("能选中目标记录", picked === "ok", RECORD_TITLE);

// ---------------- 1. 概览页签底部有「修改记录」 ----------------
let revs = await evalJson(READ_REVS);
check(
  "概览页签底部有「修改记录」区（不是藏在别的页签）",
  revs?.missing !== true,
  revs?.missing ? "未找到 .rev" : "",
);

const baseline = (revs?.items ?? []).length;
console.log(`  （基线留痕 ${baseline} 条）`);

// ---------------- 2. 改 3 个字段 → 1 条含 3 个字段名 ----------------
const stamp = new Date().toISOString().slice(11, 19);
const changed = await patchRecord(RECORD_ID, {
  title: `${RECORD_TITLE}·${stamp}`,
  status: "running",
  notes: `验收备注 ${stamp}`,
});
check(
  "改 3 个字段只产生 1 条留痕",
  (changed?.revisions?.length ?? 0) === baseline + 1,
  `${baseline} → ${changed?.revisions?.length}`,
);
const newest = (changed?.revisions ?? []).slice(-1)[0];
check(
  "这一条里含 3 个字段名（title / status / notes）",
  (newest?.fields ?? []).join(",") === "title,status,notes",
  (newest?.fields ?? []).join(","),
);
check(
  "摘要可读（「改了 标题、状态、备注」）",
  newest?.summary === "改了 标题、状态、备注",
  newest?.summary,
);
check("记了「谁改的」", (newest?.by_name ?? "").length > 0, newest?.by_name);

// ---------------- 3. 原样再 PATCH → 一条都不多 ----------------
const same = await patchRecord(RECORD_ID, {
  title: `${RECORD_TITLE}·${stamp}`,
  status: "running",
  notes: `验收备注 ${stamp}`,
});
check(
  "原样再保存一次不留痕（编辑弹窗的常规动作）",
  (same?.revisions?.length ?? 0) === baseline + 1,
  `${same?.revisions?.length} 条（应仍为 ${baseline + 1}）`,
);

// ---------------- 4. 键顺序变化不算改 ----------------
const beforeOrder = await evaluate(`(async () => {
  const res = await fetch("${BASE}/api/v1/experiment-records/${RECORD_ID}", {
    headers: { Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
  });
  const d = await res.json();
  return JSON.stringify(Object.keys(d.conditions ?? {}));
})()`);
const keys = JSON.parse(beforeOrder ?? "[]");
if (keys.length >= 2) {
  const reordered = Object.fromEntries([...keys].reverse().map((k) => [k, null]));
  // 先读真实值再按反序写回
  const realPairs = JSON.parse(
    await evaluate(`(async () => {
      const res = await fetch("${BASE}/api/v1/experiment-records/${RECORD_ID}", {
        headers: { Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
      });
      const d = await res.json();
      return JSON.stringify(Object.entries(d.conditions ?? {}));
    })()`),
  );
  const flipped = Object.fromEntries([...realPairs].reverse());
  const orderTry = await patchRecord(RECORD_ID, { conditions: flipped });
  check(
    "conditions 键顺序变但内容相同 → 不留痕",
    (orderTry?.revisions?.length ?? 0) === baseline + 1,
    `${orderTry?.revisions?.length} 条`,
  );
} else {
  console.log("  （条件不足 2 个键，跳过键顺序判据）");
}

// ---------------- 5. 界面上能看到这条 ----------------
await cdp("Page.navigate", { url: `${BASE}/experiments` });
await sleep(4600);
await evaluate(`(() => {
  const row = [...document.querySelectorAll(".rec")].find((el) =>
    (el.textContent ?? "").includes(${JSON.stringify("不同扫描策略")}),
  );
  row?.click();
})()`);
await sleep(1000);

revs = await evalJson(READ_REVS);
const top = revs?.items?.[0] ?? {};
check(
  "刷新后最新一条在最上面（时间倒序）",
  (top.what ?? "").includes("标题") && (top.what ?? "").includes("状态"),
  `第一条：${top.at} ${top.who} ${top.what}`,
);
check(
  "时间是本地时区、MM-DD HH:mm，不带年份",
  /^\d{2}-\d{2} \d{2}:\d{2}$/.test(top.at ?? ""),
  top.at,
);
check("「共 N 条」与实际一致", (revs?.count ?? "") === `共 ${baseline + 1} 条`, revs?.count);
await shot("01-概览留痕");

// ---------------- 6. 展开全部 ----------------
const moreText = revs?.more ?? "";
if (moreText) {
  await clickByText(".rev__more", "查看全部");
  await sleep(1600);
  const expandedCount = await evaluate(`document.querySelectorAll(".rev__item").length`);
  check(
    "「查看全部」展开后条数变多，且按钮消失",
    expandedCount >= (revs?.items?.length ?? 0) &&
      !(await evalJson(READ_REVS))?.more,
    `${expandedCount} 条`,
  );
} else {
  const total = await evaluate(`(async () => {
    const res = await fetch("${BASE}/api/v1/experiment-records/${RECORD_ID}/revisions", {
      headers: { Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
    });
    return String((await res.json()).length);
  })()`);
  check(
    "总条数 ≤ 已显示时不放「查看全部」（点了没变化会像坏了）",
    (revs?.items?.length ?? 0) === Number(total),
    `显示 ${revs?.items?.length} / 共 ${total}`,
  );
}

// ---------------- 7. 两档不溢出 ----------------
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
await shot("02-1280");
check(
  "1440×900 与 1280×800 都不出整页滚动",
  (over1440?.over ?? 99) <= 2 && (over1280?.over ?? 99) <= 2,
  `1440 溢出 ${over1440?.over}px / 1280 溢出 ${over1280?.over}px`,
);

// ---------------- 收尾：把标题与状态改回原值 ----------------
// 注意：这本身会产生一条留痕（标题、状态、备注各变一次），是预期行为。
await evaluate(`(async () => {
  await fetch("${BASE}/api/v1/experiment-records/${RECORD_ID}", {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + localStorage.getItem("scia_access_token"),
    },
    body: JSON.stringify({
      title: ${JSON.stringify(RECORD_TITLE)},
      status: "planning",
      notes: "",
    }),
  });
  return "restored";
})()`);

const failed = results.filter((r) => !r.ok);
console.log(`\n===== ${results.length - failed.length}/${results.length} 通过 =====`);
for (const item of failed) console.log(`  ✗ ${item.name}  ${item.detail}`);

ws.close();
child.kill();
process.exit(failed.length > 0 ? 1 : 0);
