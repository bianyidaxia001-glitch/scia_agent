/**
 * B3-6 智能分类的真实浏览器验收。
 *
 * ## 判据（计划表原话）
 *
 * 「保存后侧栏出现，点击回填检索条件并执行」
 *
 * 拆成四条可测的：
 *
 * 1. 筛好条件 → 侧栏出现「智能分类」组 → 点 ＋ → 起名 → 保存；
 * 2. 侧栏**立刻**多一项（不刷新页面）。要刷新才出现的话，用户会以为没保存成功；
 * 3. 点它 → 搜索框、学科、星标等条件**被回填**，且列表**重新查了一次**
 *    （只看「输入框里的字变了」不够 —— 那可能只是改了 state 没触发 load）；
 * 4. 改掉条件后，那一项**不再高亮**（高亮按值比，不是记「上次点了哪个」）。
 *
 * 用法：node _verify-b3-6.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-b3-6.mjs <token>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用就跳过 */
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
const t = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (m, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method: m, params }));
  return new Promise((res) => {
    const h = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === i) {
        ws.removeEventListener("message", h);
        res(d.result);
      }
    };
    ws.addEventListener("message", h);
  });
};

async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (r?.exceptionDetails) return { err: r.exceptionDetails.exception?.description ?? "求值异常" };
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return { err: "无法解析", raw: String(raw).slice(0, 160) };
  }
}

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

// 记请求，确认「点分类真的查了一次」
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Network.enable");
const requests = [];
ws.addEventListener("message", (ev) => {
  const d = JSON.parse(ev.data);
  if (d.method === "Network.requestWillBeSent" && d.params.request.url.includes("/library/documents?")) {
    requests.push(d.params.request.url);
  }
});

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(4200);

/* ---------------- ① 先筛一个条件 ---------------- */
const KEYWORD = "激光";
await evalJson(`(() => {
  const input = document.querySelector(".face-bar__search input");
  input.focus();
  return "focused";
})()`);
await cdp("Input.insertText", { text: KEYWORD });
await sleep(200);
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(2000);

let d = await evalJson(`(() => {
  const groups = [...document.querySelectorAll(".axis-group")];
  const group = groups.find((g) => g.innerText.includes("智能分类"));
  return JSON.stringify({
    shown: Boolean(group),
    label: group ? group.querySelector(".axis-label")?.innerText.trim() : "",
    hasPlus: group ? Boolean(group.querySelector(".axis-label__action")) : false,
    hint: group ? group.querySelector(".axis-hint")?.innerText.trim() ?? "" : "",
    items: group
      ? [...group.querySelectorAll(".lib-projects__item")].map((e) => e.textContent.trim())
      : [],
  });
})()`);
check("筛上条件后出现「智能分类」组（没存过也有入口）", d.shown === true, d.label ?? "");
check("组标题带「＋」保存按钮", d.hasPlus === true);
// 库里可能已经有分类（演示数据）。判据是「这一组不能空着一行什么都不说」：
// 要么列出分类，要么给出引导语
check(
  "组里要么有分类、要么有引导语（不留空行）",
  /点 ＋/.test(d.hint ?? "") || (d.items ?? []).length > 0,
  d.hint ? d.hint.slice(0, 30) : `已有 ${(d.items ?? []).length} 个分类`,
);

/* ---------------- ② 点 ＋ → 起名 → 保存 ---------------- */
await evalJson(`(() => {
  const group = [...document.querySelectorAll(".axis-group")].find((g) => g.innerText.includes("智能分类"));
  group.querySelector(".axis-label__action")?.click();
  return "clicked";
})()`);
await sleep(800);

d = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "存为智能分类");
  if (!dlg) return JSON.stringify({ open: false });
  const input = dlg.querySelector("input");
  input.focus();
  return JSON.stringify({
    open: dlg.offsetParent !== null,
    lead: (dlg.innerText || "").replace(/\\s+/g, " ").slice(0, 90),
    focused: document.activeElement === input,
  });
})()`);
check("弹出「存为智能分类」对话框", d.open === true);
check("对话框里写明会保存哪些条件", /关键词/.test(d.lead ?? ""), (d.lead ?? "").slice(0, 60));

const NAME = `激光分类 ${Date.now().toString(36).slice(-4)}`;
await cdp("Input.insertText", { text: NAME });
await sleep(300);
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "存为智能分类");
  [...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === "保存")?.click();
  return "saved";
})()`);
await sleep(2200);

d = await evalJson(`(() => {
  const group = [...document.querySelectorAll(".axis-group")].find((g) => g.innerText.includes("智能分类"));
  const items = group ? [...group.querySelectorAll(".lib-projects__item")].map((e) => e.textContent.trim()) : [];
  return JSON.stringify({
    items,
    toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
  });
})()`);
check(
  "保存后侧栏**立刻**出现这一项（不用刷新）",
  (d.items ?? []).some((t) => t.includes(NAME)),
  (d.items ?? []).join(" / "),
);
check("给出成功提示", /已保存为/.test(d.toast ?? ""), (d.toast ?? "").slice(0, 40));

/* ---------------- ③ 清空条件 → 点分类 → 回填并执行 ---------------- */
await evalJson(`(() => {
  const input = document.querySelector(".face-bar__search input");
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  setter.call(input, "");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.focus();
  return "cleared";
})()`);
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(2000);

const before = await evalJson(`(() => JSON.stringify({
  q: document.querySelector(".face-bar__search input")?.value ?? "",
  total: document.querySelector(".axis-foot__count")?.innerText.trim() ?? "",
}))()`);
check("清空搜索框后条件确实空了", before.q === "", `q="${before.q}" 共 ${before.total}`);

const reqBefore = requests.length;
await evalJson(`(() => {
  const group = [...document.querySelectorAll(".axis-group")].find((g) => g.innerText.includes("智能分类"));
  const btn = [...group.querySelectorAll(".lib-projects__item")].find((e) => e.textContent.includes(${JSON.stringify(NAME)}));
  btn?.click();
  return btn ? "clicked" : "not-found";
})()`);
await sleep(2200);

d = await evalJson(`(() => {
  const group = [...document.querySelectorAll(".axis-group")].find((g) => g.innerText.includes("智能分类"));
  const btn = [...group.querySelectorAll(".lib-projects__item")].find((e) => e.textContent.includes(${JSON.stringify(NAME)}));
  return JSON.stringify({
    q: document.querySelector(".face-bar__search input")?.value ?? "",
    active: btn ? btn.classList.contains("is-active") : null,
    pressed: btn ? btn.getAttribute("aria-pressed") : null,
  });
})()`);
check("点分类后搜索框被回填", d.q === KEYWORD, `q="${d.q}"`);
check("被点的分类显示为选中态", d.active === true && d.pressed === "true");

const refetched = requests.slice(reqBefore).some((u) => u.includes(encodeURIComponent(KEYWORD)) || u.includes(KEYWORD));
check("点分类**真的重新查了一次**（不只是改了输入框）", refetched === true, requests.slice(reqBefore).slice(-1)[0]?.split("?")[1] ?? "(没发请求)");

/* ---------------- ④ 改掉条件 → 高亮掉 ---------------- */
await evalJson(`(() => {
  const input = document.querySelector(".face-bar__search input");
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  setter.call(input, "另一个词");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.focus();
  return "changed";
})()`);
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(2000);

d = await evalJson(`(() => {
  const group = [...document.querySelectorAll(".axis-group")].find((g) => g.innerText.includes("智能分类"));
  const btn = [...group.querySelectorAll(".lib-projects__item")].find((e) => e.textContent.includes(${JSON.stringify(NAME)}));
  return JSON.stringify({ active: btn ? btn.classList.contains("is-active") : null });
})()`);
check("改了条件后高亮自动掉（按值比，不记「上次点了哪个」）", d.active === false);

/* ---------------- ⑤ 后端确实存了（不信前端 state） ---------------- */
const persisted = await evalJson(`(async () => {
  const token = localStorage.getItem("scia_access_token");
  const resp = await fetch("http://127.0.0.1:8000/api/v1/library/saved-searches", {
    headers: { Authorization: "Bearer " + token },
  });
  const body = await resp.json();
  const hit = (body.items ?? []).find((i) => i.name === ${JSON.stringify(NAME)});
  return JSON.stringify({
    status: resp.status,
    found: Boolean(hit),
    query: hit?.query ?? null,
    hasPage: hit ? Object.prototype.hasOwnProperty.call(hit.query, "page") : null,
  });
})()`);
check("已落到后端", persisted.status === 200 && persisted.found === true, `HTTP ${persisted.status}`);
check("保存的条件里**没有 page**（页码不是筛选条件）", persisted.hasPage === false, JSON.stringify(persisted.query ?? {}));
check("条件里的关键词对得上", persisted.query?.q === KEYWORD, persisted.query?.q ?? "-");

/* ---------------- ⑥ 重名 409 有明确提示 ---------------- */
await evalJson(`(() => {
  const group = [...document.querySelectorAll(".axis-group")].find((g) => g.innerText.includes("智能分类"));
  group.querySelector(".axis-label__action")?.click();
  return "opened";
})()`);
await sleep(700);
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "存为智能分类");
  dlg.querySelector("input")?.focus();
  return "focused";
})()`);
await cdp("Input.insertText", { text: NAME });
await sleep(300);
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "存为智能分类");
  [...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === "保存")?.click();
  return "saved";
})()`);
await sleep(2000);
d = await evalJson(`(() => ({
  toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
  stillOpen: (() => {
    const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "存为智能分类");
    return dlg ? dlg.offsetParent !== null : false;
  })(),
}))()`);
check("重名被拦下并给出明确提示", /已经有一个叫/.test(d.toast ?? ""), (d.toast ?? "").slice(0, 40));
check("重名失败后对话框不关（让用户改名，不用重填）", d.stillOpen === true);

// 收尾：关掉对话框
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "存为智能分类");
  [...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === "取消")?.click();
  return "closed";
})()`);
await sleep(500);

/* ---------------- ⑦ 布局没被这一组压坏 ---------------- */
d = await evalJson(`(() => ({
  overflow: document.documentElement.scrollHeight - document.documentElement.clientHeight,
  railOverflow: (() => {
    const rail = document.querySelector(".axis-rail__inner");
    return rail ? rail.scrollHeight - rail.clientHeight : -1;
  })(),
}))()`);
check("整页仍 0 溢出", (d.overflow ?? 999) <= 1, `溢出 ${d.overflow}px`);
check("侧栏内部不溢出（轴没被撑破）", (d.railOverflow ?? 0) <= 1, `轴内溢出 ${d.railOverflow}px`);

const failed = results.filter((r) => !r.ok);
console.log("\n" + "-".repeat(56));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);
if (failed.length) for (const f of failed) console.log("  ✗", f.name);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
