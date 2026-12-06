/**
 * B3-12 验收：引文扩展候选入库（`POST /library/citation-expand/import`）。
 *
 * ## 判据（计划表原文）
 *
 * 「导入 5 条候选 → 落库 5 篇，元数据完整」
 *
 * ## 用真实 DOI，不打桩
 *
 * 这里的价值恰恰在于「服务端能不能真的从源上取回元数据」—— 打桩就只测了
 * 我自己写的那层转发逻辑。代价是依赖外网：Crossref 挂掉时这个脚本会红，
 * 那时它是**如实反映**（真实用户也导不进来），不是误报。
 *
 * ## 五条判据之外多验的
 *
 * | 项 | 不验会怎样 |
 * |---|---|
 * | 同一批再导一次 → 全是重复 | 用户点两次就多出 5 条一样的记录 |
 * | 混一条坏 DOI → 其余照常进 | 「单条失败不中断」是接口的核心承诺 |
 * | `source: arxiv` → failed（unsupported） | 静默跳过会让用户以为点漏了 |
 * | 请求里塞 `title`/`doi` → 被忽略 | 元数据一旦可由前端决定，脏数据就有入口 |
 * | 界面：能导的能勾、缺标识符的禁用且写原因 | 勾了才知道失败，比不能勾更烦 |
 *
 * 用法：node _verify-b3-12.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const LIB = `${BASE}/library/documents`;
const IMPORT = `${BASE}/library/citation-expand/import`;
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-b3-12.mjs <token>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const H = (extra = {}) => ({ Authorization: `Bearer ${token}`, ...extra });

/** 五篇真实存在、Crossref 有完整元数据的文献（材料/增材制造方向，与演示库同领域）。 */
// 这 5 个 DOI 都**不在演示库里**（演示库已收录的那批会被判重，测不到「落库 5 篇」）
const FIVE = [
  "10.1016/j.actamat.2010.02.004",
  "10.1080/21663831.2017.1299808",
  "10.1007/s11465-013-0248-8",
  "10.1016/j.matdes.2013.12.002",
  "10.1016/j.jmrt.2021.03.044",
];

// 混合批与伪造批要用的**库外** DOI（跑在 5 条批之后，不能与 FIVE 重叠）
const MIXED_GOOD = ["10.1016/j.jmapro.2019.01.017", "10.1016/j.msea.2017.09.063"];
const FORGED_DOI = "10.1016/j.pmatsci.2017.04.003";

async function importCandidates(candidates) {
  const resp = await fetch(IMPORT, {
    method: "POST",
    headers: H({ "Content-Type": "application/json" }),
    body: JSON.stringify({ candidates, visibility: "private" }),
  });
  const text = await resp.text();
  let body = null;
  try {
    body = JSON.parse(text);
  } catch {
    body = { raw: text };
  }
  return { status: resp.status, body };
}

async function searchDocs(q) {
  const url = new URL(LIB);
  url.searchParams.set("q", q);
  url.searchParams.set("page_size", "20");
  const resp = await fetch(url, { headers: H() });
  return resp.json();
}

/* ---------------- ① 界面：勾选 / 禁用 / 导入 ---------------- */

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
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(4200);

/** 搜出那篇有 DOI 的种子文献（10.1016/j.addma.2019.101030）。 */
// 检索是整串子串匹配（不是分词），所以用标题里连续出现的一段
const SEED_QUERY = "shielding gas flow";
await evalJson(`(() => {
  const input = document.querySelector(".face-bar__search input");
  input.focus(); input.select();
  return "ok";
})()`);
await cdp("Input.insertText", { text: SEED_QUERY });
await sleep(200);
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", {
  type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13,
});
await sleep(2400);

const picked = await evalJson(`(() => {
  const row = document.querySelector(".face-body .el-table__body .el-table__row");
  if (!row) return JSON.stringify({ ok: false });
  const box = row.querySelector("td .el-checkbox");
  if (!box) return JSON.stringify({ ok: false, reason: "no checkbox" });
  box.click();
  return JSON.stringify({ ok: true, title: row.querySelector(".doc-title__link")?.innerText.trim() ?? "" });
})()`);
check("勾选种子文献（有 DOI 的那篇）", picked.ok === true, picked.title?.slice(0, 30) ?? "");

// 打开「更多 → 引文扩展」
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".face-bar button")].find((b) => b.innerText.trim() === "更多");
  if (btn) btn.click();
  return "opened";
})()`);
await sleep(700);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-dropdown-menu__item")]
    .find((el) => el.innerText.trim().startsWith("引文扩展"));
  if (item) item.click();
  return "clicked";
})()`);
await sleep(6000); // 真实网络：Crossref 一次往返

const dialog = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")]
    .find((el) => el.querySelector(".el-dialog__title")?.innerText.includes("引文扩展"));
  if (!dlg) return JSON.stringify({ open: false });
  const rows = [...dlg.querySelectorAll(".el-table__body .el-table__row")].map((r) => {
    const box = r.querySelector("td .el-checkbox");
    return {
      title: r.querySelector(".el-table__cell:nth-child(2)")?.innerText.trim().slice(0, 40) ?? "",
      disabled: box ? box.classList.contains("is-disabled") : null,
      why: r.querySelector(".cite-src__why")?.innerText.trim() ?? "",
    };
  });
  return JSON.stringify({
    open: true,
    rows,
    hint: dlg.querySelector(".cite-bar__hint")?.innerText.trim() ?? "",
    foot: dlg.querySelector(".cite-foot__hint")?.innerText.trim() ?? "",
    importDisabled: (() => {
      const btn = [...dlg.querySelectorAll("button")].find((b) => b.innerText.includes("导入勾选的"));
      return btn ? btn.disabled : null;
    })(),
  });
})()`);

check("引文扩展对话框打开", dialog.open === true);
check("扩展出了候选（真实网络）", (dialog.rows ?? []).length > 0, `${(dialog.rows ?? []).length} 行`);
check(
  "有可导入的候选（复选框可用）",
  (dialog.rows ?? []).some((r) => r.disabled === false),
  (dialog.rows ?? []).map((r) => (r.disabled ? "禁" : "可")).join(""),
);
check(
  "不可导入的行写清了原因（缺标识符 / 已在库）",
  (dialog.rows ?? []).every((r) => r.disabled === false || (r.why ?? "") !== ""),
  (dialog.rows ?? []).filter((r) => r.disabled).map((r) => r.why).join("/") || "（没有禁用的行）",
);
check("底部计数提示存在", /已勾选/.test(dialog.foot ?? ""), dialog.foot ?? "");
check("没勾选时「导入」按钮禁用", dialog.importDisabled === true);

// 勾第一个可导入的候选
const pickOne = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")]
    .find((el) => el.querySelector(".el-dialog__title")?.innerText.includes("引文扩展"));
  const rows = [...dlg.querySelectorAll(".el-table__body .el-table__row")];
  const row = rows.find((r) => {
    const box = r.querySelector("td .el-checkbox");
    return box && !box.classList.contains("is-disabled");
  });
  if (!row) return JSON.stringify({ ok: false });
  row.querySelector("td .el-checkbox").click();
  return JSON.stringify({
    ok: true,
    title: row.querySelector(".el-table__cell:nth-child(2)")?.innerText.trim() ?? "",
  });
})()`);
await sleep(600);
check("勾上一个可导入的候选", pickOne.ok === true, pickOne.title?.slice(0, 30) ?? "");

const beforeImport = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")]
    .find((el) => el.querySelector(".el-dialog__title")?.innerText.includes("引文扩展"));
  const btn = [...dlg.querySelectorAll("button")].find((b) => b.innerText.includes("导入勾选的"));
  return JSON.stringify({ label: btn?.innerText.trim() ?? "", disabled: btn?.disabled ?? null, foot: dlg.querySelector(".cite-foot__hint")?.innerText.trim() ?? "" });
})()`);
check(
  "按钮文案随勾选数变化",
  /导入勾选的 1 篇/.test(beforeImport.label ?? ""),
  beforeImport.label ?? "",
);
check("勾选后按钮可用", beforeImport.disabled === false);

// 真点导入
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")]
    .find((el) => el.querySelector(".el-dialog__title")?.innerText.includes("引文扩展"));
  [...dlg.querySelectorAll("button")].find((b) => b.innerText.includes("导入勾选的"))?.click();
  return "clicked";
})()`);
// **轮询抓 toast**：成功提示只存在 3 秒，而导入要等一次 Crossref 往返（1~4 秒）。
// 「睡 4 秒再读」必然错过 —— 第一版就是这么漏的。每 300ms 读一次，抓到就记下来。
let toastSeen = "";
for (let i = 0; i < 40; i++) {
  await sleep(300);
  const now = await evalJson(`(() => {
    const msgs = [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim());
    return JSON.stringify({ text: msgs.join(" | ") });
  })()`);
  if ((now.text ?? "") !== "") {
    toastSeen = now.text;
    break;
  }
}

const afterImport = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")]
    .find((el) => el.querySelector(".el-dialog__title")?.innerText.includes("引文扩展"));
  const rows = [...dlg.querySelectorAll(".el-table__body .el-table__row")].map((r) => ({
    disabled: r.querySelector("td .el-checkbox")?.classList.contains("is-disabled") ?? null,
    why: r.querySelector(".cite-src__why")?.innerText.trim() ?? "",
  }));
  return JSON.stringify({
    toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
    rows,
    stillOpen: dlg.offsetParent !== null,
  });
})()`);
check(
  "导入后给出成功提示",
  /已导入 \d+ 篇/.test(toastSeen),
  toastSeen || "(轮询 12 秒都没出现提示)",
);
check("导入后对话框仍开着（失败明细要能看到）", afterImport.stillOpen === true);
await sleep(6000); // 等它自己重新扩展（服务端会重算 in_library）

// 回到服务端确认真的落库（不信 toast）
// 界面上的标题被列宽截断过，所以取前 12 字作检索词（子串匹配，够用）
const importedTitle = pickOne.title ?? "";
const keyword = importedTitle.replace(/\s+/g, " ").trim().slice(0, 14);
const found = await searchDocs(keyword);
check(
  "导入的文献真的在库里（按标题搜得到）",
  (found.total ?? 0) >= 1,
  `「${keyword}」命中 ${found.total} 条`,
);
const importedDoc = (found.items ?? []).find((item) => (item.title ?? "").includes(keyword.slice(0, 12)));
check(
  "该文献的来源记成「引文扩展」",
  importedDoc?.source_type === "citation",
  importedDoc?.source_type ?? "(未找到)",
);
// 期刊（venue）由源决定：Crossref 里确实有一部分会议/预印本条目没有 container-title，
// 那不是导入丢了字段。所以这条判「标题 + 作者 + 年份」必有 —— 那一批 5 条另有一条
// 更严的断言（连期刊一起验），因为那 5 条都是标准期刊论文。
check(
  "元数据完整（标题 / 作者 / 年份都不空）",
  Boolean(importedDoc) &&
    Boolean(importedDoc.title) &&
    (importedDoc.authors ?? []).length > 0 &&
    importedDoc.year !== null,
  `${(importedDoc?.authors ?? []).length} 位作者 / ${importedDoc?.year} / ${importedDoc?.venue ?? "（源未提供期刊）"}`,
);

ws.close();
child.kill();

/* ---------------- ② HTTP：5 条 → 5 篇 ---------------- */

const batch = await importCandidates(
  FIVE.map((doi) => ({ source: "crossref", external_id: doi })),
);
check("导入 5 条候选返回 200", batch.status === 200, `HTTP ${batch.status}`);
check("落库 5 篇（判据本体）", (batch.body.created ?? []).length === 5, `${(batch.body.created ?? []).length} 篇`);
check("没有失败项", (batch.body.failed ?? []).length === 0, JSON.stringify(batch.body.failed ?? []).slice(0, 120));
const incomplete = (batch.body.created ?? []).filter(
  (doc) => !doc.title || !(doc.authors ?? []).length || doc.year === null || !doc.venue,
);
check(
  "5 篇元数据都完整（标题/作者/年份/期刊）",
  incomplete.length === 0,
  incomplete.map((d) => d.title?.slice(0, 20)).join("/") || "全部完整",
);
check(
  "5 篇都带 DOI",
  (batch.body.created ?? []).every((doc) => Boolean(doc.doi)),
  (batch.body.created ?? []).map((d) => d.doi).filter(Boolean).length + "/5",
);

/* ---------------- ③ HTTP：再导一次 → 全是重复 ---------------- */

const again = await importCandidates(
  FIVE.map((doi) => ({ source: "crossref", external_id: doi })),
);
check("同一批再导一次：0 新增", (again.body.created ?? []).length === 0, `${(again.body.created ?? []).length} 篇`);
check("5 条都被识别成重复", (again.body.duplicates ?? []).length === 5, `${(again.body.duplicates ?? []).length} 条`);
check("提示说清「都已在你库里」", /都已在你库/.test(again.body.message ?? ""), again.body.message ?? "");

/* ---------------- ④ HTTP：混一条坏 DOI ---------------- */

const mixed = await importCandidates([
  { source: "crossref", external_id: MIXED_GOOD[0] },
  { source: "crossref", external_id: "10.9999/definitely-not-a-real-doi" },
  { source: "crossref", external_id: MIXED_GOOD[1] },
]);
// 判据是「坏的那条没有中断整批」：另外两条必须都被处理过（新建 或 判成重复），
// 而不是「都新建」——重复是正确行为，不该让它把这条断言弄红
const mixedHandled = (mixed.body.created ?? []).length + (mixed.body.duplicates ?? []).length;
check(
  "坏 DOI 不阻塞其余（另外 2 条都被处理）",
  mixedHandled === 2 && (mixed.body.failed ?? []).length === 1,
  `处理 ${mixedHandled} / 失败 ${(mixed.body.failed ?? []).length}`,
);
check(
  "失败项点名是哪一条、原因是什么",
  (mixed.body.failed ?? [])[0]?.external_id === "10.9999/definitely-not-a-real-doi" &&
    (mixed.body.failed ?? [])[0]?.kind === "not_found",
  JSON.stringify(mixed.body.failed?.[0] ?? {}).slice(0, 140),
);
check(
  "提示里写清「N 条取不到元数据」",
  /取不到元数据/.test(mixed.body.message ?? ""),
  mixed.body.message ?? "",
);

/* ---------------- ⑤ HTTP：不支持的源 ---------------- */

const unsupported = await importCandidates([{ source: "arxiv", external_id: "2401.00001" }]);
check(
  "不支持的源 → failed(unsupported)，不是 500",
  unsupported.status === 200 && (unsupported.body.failed ?? [])[0]?.kind === "unsupported",
  `HTTP ${unsupported.status} / ${JSON.stringify(unsupported.body.failed?.[0] ?? {}).slice(0, 100)}`,
);

/* ---------------- ⑥ HTTP：伪造元数据被忽略 ---------------- */

const forged = await importCandidates([
  {
    source: "crossref",
    external_id: FORGED_DOI,
    title: "伪造的标题：这条不该出现在库里",
    doi: "10.9999/forged-doi",
    year: 1900,
  },
]);
const forgedDoc = (forged.body.created ?? [])[0];
check(
  "伪造的 title 被忽略（落库的是服务端取回的）",
  Boolean(forgedDoc) && !(forgedDoc.title ?? "").includes("伪造"),
  (forgedDoc?.title ?? "(无)").slice(0, 40),
);
check(
  "伪造的 doi 被忽略",
  Boolean(forgedDoc) && forgedDoc.doi !== "10.9999/forged-doi",
  forgedDoc?.doi ?? "(无)",
);
check("伪造的 year 被忽略", forgedDoc?.year !== 1900, String(forgedDoc?.year ?? "(无)"));

/* ---------------- ⑦ HTTP：空候选 ---------------- */

const empty = await importCandidates([]);
check("空候选返回 422", empty.status === 422, `HTTP ${empty.status}`);

/* ---------------- 汇总 ---------------- */

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
