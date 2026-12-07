#!/usr/bin/env node
/**
 * B4-16c 验收：导出 Word 时表格 / 插图 / 公式都正确呈现。
 *
 * 验十二件事，核心是「打开 Word 真的看得见」而不是「接口返回 200」：
 *
 *  1. 导出接口返回 X-Math-* 响应头（公式降级情况）；
 *  2. 产物是合法 docx（PK 头），能反解；
 *  3. 表格有 **Table Grid 框线样式**（不是默认无框线）；
 *  4. 表格有表头、`colspan` 真的合并了；
 *  5. 插图真的插进去了（inline_shapes 有 1 张）；
 *  6. 图注段「图 1 · …」在（不是被当正文缩进）；
 *  7. 公式进了 `m:oMath`（Word 可编辑）；
 *  8. 独立公式拿到编号 (1)(2)（居中制表位 + 右对齐编号）；
 *  9. **没有 `oMathPara`**（那个会把编号挤到下一行）；
 * 10. 正文里没有字面量 `<p>` / `<img`（富文本没被判成纯文本）；
 * 11. 加粗保留（`<strong>` 变成 run.bold）；
 * 12. UI 上点「导出 Word」能出提示（说明前端读到了公式报告）。
 *
 * ## 结束要还原
 *
 * 会真改正文（写入含表格/图/公式的富文本），结束写回原文。
 *
 * 用法: node _verify-b4-16c.mjs <token> <draftId> [sectionKind]
 */
import { spawn, execFileSync } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync, readFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9365;
const BASE = "http://127.0.0.1:8000/api/v1";
const PYTHON = "D:/WEIA/venvs/scia-backend/Scripts/python.exe";
const WORK = "C:/Users/Huajixia-Li/Desktop/科研辅助agent/_工作区/_布局重做";

const [token, draftId, sectionKind = "methods"] = process.argv.slice(2);
if (!token || !draftId) {
  console.error("用法: node _verify-b4-16c.mjs <token> <draftId> [sectionKind]");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
const PAGE = `http://127.0.0.1:8000/papers?draft=${draftId}&section=${sectionKind}`;
const DOCX_PATH = join(WORK, "_b4-16c.docx");

for (const file of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const path = join(PROFILE, file);
    if (existsSync(path)) unlinkSync(path);
  } catch {
    /* 占用中跳过 */
  }
}

/* ---------------- 备份 ---------------- */
const sectionsRaw = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const target = sectionsRaw.find((s) => s.section_kind === sectionKind);
const backup = sectionsRaw.map((s) => ({ id: s.id, content: s.content, revision: s.revision }));
console.log(`目标章：${target?.title} / ${(target?.content ?? "").length} 字符\n`);

async function restoreAll() {
  const live = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
  for (const item of backup) {
    const now = live.find((s) => s.id === item.id);
    if (now === undefined || now.content === item.content) continue;
    await fetch(`${BASE}/papers/sections/${item.id}`, {
      method: "PUT",
      headers,
      body: JSON.stringify({ content: item.content, expected_revision: now.revision }),
    });
  }
}

/* ---------------- 造一段含表格 / 图 / 公式的正文 ---------------- */
const pngDataUrl =
  "data:image/png;base64," +
  execFileSync(
    PYTHON,
    [
      "-c",
      [
        "import base64,io",
        "from PIL import Image",
        "b=io.BytesIO()",
        "Image.new('RGB',(600,400),'#1f4e79').save(b,format='PNG')",
        "print(base64.b64encode(b.getvalue()).decode())",
      ].join(";"),
    ],
    { encoding: "utf8" },
  ).trim();

const rich = [
  "<p>本节用 <strong>激光粉末床熔融</strong> 成形，熔池温度满足 $T > 1500$ K，",
  "其中 $\\alpha+\\beta$ 为吸收系数。</p>",
  "<p>$$E = mc^2$$</p>",
  "<p>$$\\frac{\\partial L}{\\partial w} = \\sum_{i=1}^{n} x_i$$</p>",
  "<table><tr><th>工艺参数</th><th>取值</th></tr>",
  '<tr><td colspan="2">以下为基准组的设定</td></tr>',
  "<tr><td>激光功率</td><td>200 W</td></tr>",
  "<tr><td>扫描速度</td><td>800 mm/s</td></tr></table>",
  `<img src="${pngDataUrl}" alt="装置示意"><p>图 1 · 装置示意</p>`,
  "<p>末段收尾。</p>",
].join("");

const putResp = await fetch(`${BASE}/papers/sections/${target.id}`, {
  method: "PUT",
  headers,
  body: JSON.stringify({ content: rich, expected_revision: target.revision }),
});
check(
  "（准备）把含表格/图/公式的正文写进目标章",
  putResp.ok,
  `HTTP ${putResp.status}`,
);

/* ---------------- 1-2. 导出接口 + 响应头 ---------------- */
const exportResp = await fetch(`${BASE}/papers/${draftId}/export/word`, { headers });
const buffer = Buffer.from(await exportResp.arrayBuffer());
writeFileSync(DOCX_PATH, buffer);

const mathHeaders = {
  total: Number(exportResp.headers.get("x-math-total") ?? -1),
  omml: Number(exportResp.headers.get("x-math-omml") ?? -1),
  png: Number(exportResp.headers.get("x-math-png") ?? -1),
  text: Number(exportResp.headers.get("x-math-text") ?? -1),
};
check(
  "导出成功且返回 X-Math-* 响应头（公式报告）",
  exportResp.ok && mathHeaders.total >= 4,
  `HTTP ${exportResp.status} / ${(buffer.length / 1024).toFixed(0)} KB / 公式 total=${mathHeaders.total} omml=${mathHeaders.omml} png=${mathHeaders.png} text=${mathHeaders.text}`,
);
check(
  "产物是合法 docx（PK 头 + 体积合理）",
  buffer.subarray(0, 2).toString() === "PK" && buffer.length > 8000,
  `${buffer.length} 字节`,
);

/* ---------------- 3-11. 反解 docx 检查结构 ---------------- */
let info = {};
try {
  const raw = execFileSync(PYTHON, [join(WORK, "_check_docx_16c.py"), DOCX_PATH], {
    encoding: "utf8",
  });
  info = JSON.parse(raw.trim());
} catch (error) {
  console.log("  ⚠ 反解 docx 失败：", error.message);
}

const table = (info.tables ?? [])[0] ?? {};
check(
  "表格在 Word 里真的有框线（Table Grid），不是一堆散字",
  info.tables?.length === 1 && table.style === "Table Grid",
  `${info.tables?.length} 个表 / 样式「${table.style}」/ ${table.rows} 行 × ${table.cols} 列`,
);
check(
  "表头与 `colspan` 合并都对",
  (table.header ?? []).join("|") === "工艺参数|取值" && table.merged_second_row === true,
  `表头 ${JSON.stringify(table.header)} / 第二行合并=${table.merged_second_row}`,
);
check(
  "插图真的插进去了（inline_shapes 有 1 张，尺寸合理）",
  (info.images ?? []).length === 1 &&
    info.images[0].width_in > 0.5 &&
    info.images[0].width_in <= 6.5,
  JSON.stringify(info.images),
);
check(
  "图注「图 1 · 装置示意」在（不是被当正文丢掉）",
  (info.captions ?? []).some((t) => t.includes("装置示意")),
  JSON.stringify(info.captions),
);
check(
  "公式进了 `m:oMath`（Word 里可编辑）",
  info.omath >= 4 && info.omml !== 0,
  `oMath ${info.omath} 个`,
);
check(
  "两个独立公式拿到 (1)(2)，且**没有** oMathPara（那个会挤掉编号）",
  (info.numbers ?? []).join(",") === "(1),(2)" && info.omathpara === 0,
  `编号 ${JSON.stringify(info.numbers)} / oMathPara ${info.omathpara}`,
);
check(
  "正文里没有字面量 `<p>` / `<img`（富文本没被判成纯文本）",
  info.literal_tags === false,
  `literal_tags=${info.literal_tags} / 正文 ${info.chars} 字符`,
);
check(
  "加粗保留（`<strong>` → run.bold）",
  info.bold_runs >= 1,
  `加粗 run ${info.bold_runs} 个`,
);
check(
  "公式全在最可编辑的一档（本机有 Office，应当全是 OMML）",
  mathHeaders.text === 0 && mathHeaders.png === 0 && mathHeaders.omml === mathHeaders.total,
  `omml=${mathHeaders.omml} / png=${mathHeaders.png} / text=${mathHeaders.text}`,
);

/* ---------------- 12. UI 上点导出，看提示 ---------------- */
const child = spawn(
  EDGE,
  [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1600,1100",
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

// 注入登录态（前端用 localStorage 的 scia_access_token）
await cdp("Page.navigate", { url: PAGE });
await sleep(2200);
await evaluate(`(() => {
  localStorage.setItem("scia_access_token", ${JSON.stringify(token)});
  return "ok";
})()`);
await cdp("Page.navigate", { url: PAGE });
await sleep(3600);

/** 点「导出 Word」。按钮在稿件元信息头里。 */
const exportClicked = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".paper-head__actions .el-button, .paper-head__actions button")]
    .find((el) => (el.textContent ?? "").includes("导出 Word"));
  if (!btn) return JSON.stringify({ ok: false, reason: "没找到按钮" });
  btn.scrollIntoView({ block: "center" });
  const rect = btn.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
})()`);
if (exportClicked?.ok) {
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: exportClicked.x, y: exportClicked.y, button: "left", clickCount: 1 });
  }
}
/**
 * 轮询找提示，**不能等固定 4 秒**：`ElMessage` 默认 3 秒自动消失，
 * 等太久会读到空列表 —— 第一版就是这么假红的（功能是好的）。
 */
let toast = null;
for (let i = 0; i < 30; i += 1) {
  await sleep(250);
  toast = await evalJson(`(() => {
    const items = [...document.querySelectorAll(".el-message")].map((el) => (el.textContent ?? "").trim());
    return JSON.stringify({ items, last: items.length ? items[items.length - 1] : "" });
  })()`);
  if ((toast?.items ?? []).length > 0) break;
}
check(
  "UI 点「导出 Word」后给出提示（说明前端读到了公式报告）",
  exportClicked?.ok === true && (toast?.items ?? []).length > 0 && /下载/.test(String(toast?.last)),
  `提示「${toast?.last}」`,
);

/* ---------------- 还原 ---------------- */
await restoreAll();
const restored = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const restoredTarget = restored.find((s) => s.section_kind === sectionKind);
check(
  "演示库已还原（正文里没有本次写入的表格/公式）",
  !String(restoredTarget?.content ?? "").includes("<table"),
  `${(restoredTarget?.content ?? "").length} 字符`,
);

/* ---------------- 汇总 ---------------- */
const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length}`);
ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
