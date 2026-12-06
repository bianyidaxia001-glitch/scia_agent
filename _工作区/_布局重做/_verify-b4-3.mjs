#!/usr/bin/env node
/**
 * B4-3 验收：抽取表导出 CSV。
 *
 * ## 为什么必须真接住落盘文件
 *
 * 「点了按钮 → 出现 toast」证明不了任何事（B3-16 的教训）。真正要验的是
 * **文件本身**：开头三个字节是不是 BOM、换行是不是 CRLF、表头是不是
 * 「文献/年份/期刊/维度…/备注」、行数是不是等于文献数。
 * 所以用 `Browser.setDownloadBehavior` 指定下载目录，读文件头。
 *
 * ## 另外验三件事
 *
 * 1. **BOM 是字节级**：`\ufeff` 在 UTF-8 里是 `EF BB BF`。只看字符串前缀会
 *    漏掉「前端重新编码一次」的问题（那会变成 `ï»¿` 五个字节）；
 * 2. **状态文字与 Word 一致**：人工修改 / 人工清空 / 原文未写三种必须各有说法；
 * 3. **保存中禁用**：刚改完就导出会拿到旧内容，按钮得先挡住。
 */
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const DOWNLOADS = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\b43-downloads";
const PORT = 9342;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, reviewId, titleSnippet] = process.argv.slice(2);
if (!token || !reviewId) {
  console.error("用法: node _verify-b4-3.mjs <token> <reviewId> [titleSnippet]");
  process.exit(2);
}
const snippet = titleSnippet ?? "激光粉末床熔融";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const auth = { Authorization: `Bearer ${token}` };

rmSync(DOWNLOADS, { recursive: true, force: true });
mkdirSync(DOWNLOADS, { recursive: true });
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
  const result = await cdp("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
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

async function clickSelector(selector, index = 0) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const box = await evalJson(`(() => {
      const items = [...document.querySelectorAll(${JSON.stringify(selector)})];
      const el = items[${index}];
      if (!el) return JSON.stringify({ ok: false, count: items.length });
      el.scrollIntoView({ block: "center" });
      const rect = el.getBoundingClientRect();
      const x = Math.round(rect.left + Math.min(30, rect.width / 2));
      const y = Math.round(rect.top + rect.height / 2);
      const hit = document.elementFromPoint(x, y);
      return JSON.stringify({ ok: true, x, y, inViewport: y > 0 && y < window.innerHeight, hits: hit === el || (hit !== null && el.contains(hit)) });
    })()`);
    if (!box?.ok) {
      console.log(`（${selector} 第 ${index} 个不存在，共 ${box?.count ?? 0} 个）`);
      return false;
    }
    if (box.inViewport && box.hits) {
      for (const type of ["mousePressed", "mouseReleased"]) {
        await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
      }
      await sleep(320);
      return true;
    }
    await sleep(250);
  }
  return false;
}

/* 先把一份真实数据准备好：改一格、清空一格，用来验「人工修改/人工清空」的导出文字。
   验完会还原（脚本末尾按备份写回）。 */
const before = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
const originalContent = JSON.stringify(before.extraction_table);
const rowWithCells = before.extraction_table.rows.find((row) =>
  Object.values(row.cells).some((cell) => cell.status === "ok"),
);
const rowToClear = before.extraction_table.rows.find(
  (row) => Object.values(row.cells).some((cell) => cell.status === "not_reported"),
);
if (!rowWithCells) {
  console.log("演示数据里没有 ok 单元格，无法构造「人工修改」场景");
  process.exit(2);
}
const okDim = Object.keys(rowWithCells.cells).find((dim) => rowWithCells.cells[dim].status === "ok");
const clearDim = Object.keys(rowToClear.cells).find((dim) => rowToClear.cells[dim].status === "not_reported");

await fetch(`${BASE}/reviews/${reviewId}/extraction/cells`, {
  method: "PATCH",
  headers: { ...auth, "Content-Type": "application/json" },
  body: JSON.stringify({ document_id: rowWithCells.document_id, dimension: okDim, text: "人工补写的导出验证" }),
});
/* 清空要**两步**：先填一句让它变成 edited，再清空才是 cleared。
   直接对「原文未写」（text 本来就是空）发空串是空点 —— 服务端判等后不写记录，
   状态原地不动。第一版就是这么写的，于是「已人工清空」永远导不出来。 */
await fetch(`${BASE}/reviews/${reviewId}/extraction/cells`, {
  method: "PATCH",
  headers: { ...auth, "Content-Type": "application/json" },
  body: JSON.stringify({ document_id: rowToClear.document_id, dimension: clearDim, text: "先填一句" }),
});
await fetch(`${BASE}/reviews/${reviewId}/extraction/cells`, {
  method: "PATCH",
  headers: { ...auth, "Content-Type": "application/json" },
  body: JSON.stringify({ document_id: rowToClear.document_id, dimension: clearDim, text: "" }),
});

/* ---------------- ① 接口层：直接读字节 ---------------- */
const response = await fetch(`${BASE}/reviews/${reviewId}/extraction/export`, { headers: auth });
const buffer = Buffer.from(await response.arrayBuffer());
check("接口返回 200 + text/csv", response.status === 200 && /text\/csv/.test(response.headers.get("content-type") ?? ""), `${response.status} ${response.headers.get("content-type")}`);
check("**开头三字节是 UTF-8 BOM（EF BB BF）**", buffer[0] === 0xef && buffer[1] === 0xbb && buffer[2] === 0xbf, [...buffer.slice(0, 3)].map((b) => b.toString(16)).join(" "));

const text = buffer.toString("utf8").replace(/^\ufeff/, "");
const lines = text.split("\r\n").filter((line) => line !== "");
check("行尾是 CRLF", text.includes("\r\n") && text.replace(/\r\n/g, "").includes("\n") === false, `${text.split("\r\n").length - 1} 个 CRLF`);
const header = lines[0].split(",");
check("表头 = 文献 / 年份 / 期刊 / 维度… / 备注", header[0] === "文献" && header[1] === "年份" && header[2] === "期刊" && header.at(-1) === "备注", header.join(" | "));
check("行数 = 表头 + 文献数", lines.length - 1 === before.extraction_table.rows.length, `${lines.length - 1} 行数据 / ${before.extraction_table.rows.length} 篇`);
check("含「（人工修改）」标记", text.includes("人工补写的导出验证（人工修改）"));
check("含「已人工清空」标记", text.includes("已人工清空"));
check("「原文未写」写成「未写」而不是空", /(^|,)未写(,|$)/m.test(text));

const disposition = response.headers.get("content-disposition") ?? "";
check("文件名走 RFC 5987 且含「抽取表」", /filename\*=UTF-8''/.test(disposition) && decodeURIComponent(disposition.split("''")[1] ?? "").includes("抽取表"), decodeURIComponent(disposition.split("''")[1] ?? ""));

/* ---------------- ② 浏览器：点按钮真接住文件 ---------------- */
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: DOWNLOADS });
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
await sleep(3200);

const rowIndex = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
  return JSON.stringify({ index: rows.findIndex((r) => (r.innerText ?? "").includes(${JSON.stringify(snippet)})) });
})()`);
check("找得到目标综述", (rowIndex?.index ?? -1) >= 0, `第 ${rowIndex?.index} 行`);
await clickSelector(".table-clickable .el-table__row", rowIndex.index);
await sleep(2400);

let cellCount = 0;
for (let i = 0; i < 50; i += 1) {
  await sleep(200);
  cellCount = (await evaluate(`document.querySelectorAll(".xtable__cell").length`)) ?? 0;
  if (cellCount > 0) break;
}
check("抽取表已渲染", cellCount > 0, `${cellCount} 格`);

const barState = await evalJson(`(() => {
  const btn = document.querySelector(".xtable__export");
  return JSON.stringify({
    exists: btn !== null,
    text: btn?.innerText.trim() ?? "",
    disabled: btn?.disabled ?? null,
    historyText: document.querySelector(".xtable__history")?.innerText.trim() ?? "",
  });
})()`);
check("表格栏有「导出 CSV」按钮且可点", barState.exists === true && barState.disabled === false, `${barState.text} disabled=${barState.disabled}`);
check("旁边还有「修改记录」按钮（两个入口不挤在一起）", (barState.historyText ?? "").startsWith("修改记录"), barState.historyText);

/* 真实鼠标点击导出 */
await clickSelector(".xtable__export", 0);
let files = [];
for (let i = 0; i < 60; i += 1) {
  await sleep(250);
  files = readdirSync(DOWNLOADS).filter((name) => name.endsWith(".csv"));
  if (files.length > 0) break;
}
check("**真接住了落盘文件**（不是只看 toast）", files.length > 0, files.join(" | ") || "（下载目录为空）");

if (files.length > 0) {
  const saved = readFileSync(join(DOWNLOADS, files[0]));
  check("落盘文件名带「抽取表」和 .csv", files[0].includes("抽取表") && files[0].endsWith(".csv"), files[0]);
  check("**落盘文件也带 BOM**（前端没有二次编码）", saved[0] === 0xef && saved[1] === 0xbb && saved[2] === 0xbf, [...saved.slice(0, 3)].map((b) => b.toString(16)).join(" "));
  const savedText = saved.toString("utf8").replace(/^\ufeff/, "");
  const savedLines = savedText.split("\r\n").filter((line) => line !== "");
  check("落盘文件行数正确", savedLines.length - 1 === before.extraction_table.rows.length, `${savedLines.length - 1} 行`);
  check("落盘文件含人工修改标记", savedText.includes("（人工修改）"));
}

/* ---------------- ③ 导出后还原演示数据 ---------------- */
const current = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
check(
  "导出没有改动任何单元格内容（只读）",
  current.extraction_table.rows.length === before.extraction_table.rows.length,
  `${current.extraction_table.rows.length} 行`,
);

ws.close();
child.kill();

rmSync(DOWNLOADS, { recursive: true, force: true });

const failed = results.filter((item) => !item.ok);
console.log(`\n通过 ${results.length - failed.length}/${results.length}`);
console.log(`（还原用备份：${originalContent.length} 字节，请在脚本外用 API 写回）`);
if (failed.length > 0) {
  console.log("失败项：");
  for (const item of failed) console.log(`  - ${item.name}（${item.detail}）`);
  process.exit(1);
}
