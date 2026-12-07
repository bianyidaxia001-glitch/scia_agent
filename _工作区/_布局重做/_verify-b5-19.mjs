#!/usr/bin/env node
/**
 * B5-19 验收：执行步骤清单（方案 → 步骤 → 勾选留时间）。
 *
 * ## 验什么
 *
 * 这条链的价值全在「真能照着做」上，所以判据都落在**数据与 DOM**：
 *
 *  1. 右栏有两个页签，默认落在「执行步骤」；
 *  2. 无步骤时给出可照做的下一步（不是一句「暂无」）；
 *  3. 「从方案生成」弹窗里能看到方案的参数摘要（而不是只有目标名）；
 *  4. 生成后 5 条步骤落库，正文带上文献区间（扫描速度 800—1300 mm/s）；
 *  5. 勾选后出现「完成于 MM-DD HH:mm」，进度变 1/5；
 *  6. **刷新后仍在** —— 只在前端内存里改也算「看起来通了」；
 *  7. 取消勾选后完成时间清空（不是留着旧时间）；
 *  8. 手加一条 / 删一条能落库；
 *  9. 已有步骤时再生成会先确认，且取消后步骤不变；
 * 10. 两档分辨率都不出整页滚动。
 *
 * ## 为什么用 member-a 登录
 *
 * 演示库里的实验记录与方案都属于 `member-a`。写路径严格要求 owner
 * （admin 只能读），所以拿 admin 跑会得到 404 —— 那不是缺陷，是设计（已单测）。
 *
 * 用法: node _verify-b5-19.mjs <token> [--shot]
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9381;
const SHOT = process.argv.includes("--shot");
const BASE = "http://127.0.0.1:8000";

const [token] = process.argv.slice(2).filter((a) => !a.startsWith("--"));
if (!token) {
  console.error("用法: node _verify-b5-19.mjs <token> [--shot]");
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
  await sleep(420);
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
  writeFileSync(join(process.cwd(), `_b5-19-${name}.png`), Buffer.from(data.data, "base64"));
}

/** 读步骤清单的 DOM 快照。 */
const READ_STEPS = `(() => {
  const items = [...document.querySelectorAll(".step")].map((el) => ({
    text: (el.querySelector(".step__text")?.textContent ?? "").trim(),
    done: el.classList.contains("step--done"),
    when: (el.querySelector(".step__when")?.textContent ?? "").trim(),
    note: (el.querySelector(".step__note")?.textContent ?? "").trim(),
  }));
  const bar = (document.querySelector(".steps__count")?.textContent ?? "").replace(/\\s+/g, " ").trim();
  const badge = (document.querySelector(".panel__tab-badge")?.textContent ?? "").trim();
  const next = (document.querySelector(".steps__next")?.textContent ?? "").trim();
  return JSON.stringify({ items, bar, badge, next });
})()`;

const readSteps = () => evalJson(READ_STEPS);

// ---------------- 打开实验页 ----------------
await cdp("Page.navigate", { url: `${BASE}/login` });
await sleep(1600);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);

// 先把测试记录清干净（上一次跑可能留下步骤）
const cleanupId = "dc9f50fc-bc60-48c1-af13-966edc211056";
await evaluate(`(async () => {
  await fetch("${BASE}/api/v1/experiment-records/${cleanupId}/steps", {
    method: "PATCH",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
    body: JSON.stringify({ steps: [] }),
  });
  return "cleaned";
})()`);

await cdp("Page.navigate", { url: `${BASE}/experiments` });
await sleep(4600);
await shot("01-首屏");

// ---------------- 1. 页签 ----------------
const tabs = await evalJson(`(() => {
  const list = [...document.querySelectorAll(".panel__tab")].map((el) => ({
    text: (el.textContent ?? "").replace(/\\s+/g, " ").trim(),
    on: el.classList.contains("panel__tab--on"),
  }));
  return JSON.stringify({ list });
})()`);
check(
  "右栏有「执行步骤 / 文献对比」两个页签，默认在步骤",
  tabs?.list?.length === 2 && tabs.list[0].on && tabs.list[0].text.startsWith("执行步骤"),
  tabs?.list?.map((t) => `${t.text}${t.on ? "(选中)" : ""}`).join(" | "),
);

// ---------------- 2. 空态 ----------------
let steps = await readSteps();
check("无步骤时给出可照做的下一步", (steps?.bar ?? "").includes("还没有步骤") && (await evaluate(`document.querySelectorAll(".steps__empty").length`)) === 1, steps?.bar);

// 选中那条「200W-800mm/s 工艺窗口验证实验」记录（它属于 member-a 且状态 planning）
const picked = await clickByText(".rec__title", "200W-800mm/s 工艺窗口验证实验");
await sleep(700);
check("能选中目标实验记录", picked, "200W-800mm/s 工艺窗口验证实验");

// ---------------- 3. 方案弹窗 ----------------
await clickByText("button", "从方案生成");
await sleep(1200);
const picker = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".picker__item")].map((el) => ({
    title: (el.querySelector(".picker__title")?.textContent ?? "").trim(),
    sub: (el.querySelector(".picker__sub")?.textContent ?? "").trim(),
    params: (el.querySelector(".picker__params")?.textContent ?? "").replace(/\\s+/g, " ").trim(),
    on: el.classList.contains("picker__item--on"),
  }));
  return JSON.stringify({ open: Boolean(document.querySelector(".picker")), items });
})()`);
check(
  "「从方案生成」弹出方案列表且带参数摘要",
  picker?.open && (picker?.items?.length ?? 0) >= 1 && (picker.items[0].params ?? "").length > 6,
  `${picker?.items?.length} 条｜${picker?.items?.[0]?.title}｜${picker?.items?.[0]?.params?.slice(0, 40)}`,
);
await shot("02-选方案");

// 选「抗拉强度」那条（参数最多，最能证明「摊开的是方案里的东西」）
const pickedPlan = await clickByText(".picker__title", "抗拉强度", true);
await sleep(400);
const confirmBtn = await evalJson(`(() => {
  const btns = [...document.querySelectorAll(".el-dialog__footer button")];
  const btn = btns[btns.length - 1];
  return JSON.stringify({ text: (btn?.textContent ?? "").trim(), disabled: btn?.disabled ?? true });
})()`);
check("选中方案后「生成 5 条步骤」可用", pickedPlan && confirmBtn?.disabled === false, confirmBtn?.text);

await clickByText(".el-dialog__footer button", "生成 5 条步骤");
await sleep(2600);
steps = await readSteps();
check("生成后正好 5 条步骤", (steps?.items?.length ?? 0) === 5, `${steps?.items?.length} 条`);
check(
  "步骤正文带文献参数区间（不是空话）",
  (steps?.items?.[1]?.text ?? "").includes("扫描速度 800—1300 mm/s") &&
    (steps?.items?.[1]?.text ?? "").includes("激光功率 200 W"),
  steps?.items?.[1]?.text?.slice(0, 60),
);
check("参数来源写进 note（不当成工艺窗口）", (steps?.items?.[1]?.note ?? "").includes("不是工艺窗口"), steps?.items?.[1]?.note);
check("进度角标 0/5", (steps?.badge ?? "") === "0/5", steps?.badge);
await shot("03-五步");

// ---------------- 4. 勾选留时间 ----------------
await evaluate(`(() => {
  const box = document.querySelector(".step .el-checkbox__original, .step input[type=checkbox]");
  box?.click();
  return "clicked";
})()`);
await sleep(1500);
steps = await readSteps();
const firstWhen = steps?.items?.[0]?.when ?? "";
check("勾选后第一步标为完成", steps?.items?.[0]?.done === true, steps?.items?.[0]?.text?.slice(0, 20));
check(
  "出现「完成于 MM-DD HH:mm」",
  /^完成于 \d{2}-\d{2} \d{2}:\d{2}$/.test(firstWhen),
  firstWhen,
);
check("角标变 1/5", (steps?.badge ?? "") === "1/5", steps?.badge);
check("「下一步」指向第 2 条", (steps?.next ?? "").includes("第 2 条"), steps?.next);
await shot("04-勾选");

// ---------------- 5. 刷新后仍在（落库证据） ----------------
await cdp("Page.navigate", { url: `${BASE}/experiments` });
await sleep(4600);
await clickByText(".rec__title", "200W-800mm/s 工艺窗口验证实验");
await sleep(800);
steps = await readSteps();
check(
  "刷新后步骤与完成时间都还在（真落库）",
  (steps?.items?.length ?? 0) === 5 &&
    steps?.items?.[0]?.done === true &&
    steps?.items?.[0]?.when === firstWhen,
  `${steps?.items?.length} 条，第 1 条：${steps?.items?.[0]?.when}`,
);
await shot("05-刷新后");

// ---------------- 6. 取消勾选清时间 ----------------
await evaluate(`(() => {
  const box = document.querySelector(".step .el-checkbox__original, .step input[type=checkbox]");
  box?.click();
  return "clicked";
})()`);
await sleep(1500);
steps = await readSteps();
check(
  "取消勾选后完成时间被清空（不是留旧时间）",
  steps?.items?.[0]?.done === false && (steps?.items?.[0]?.when ?? "") === "",
  `done=${steps?.items?.[0]?.done} when="${steps?.items?.[0]?.when}"`,
);

// ---------------- 7. 手加 / 删 ----------------
await evaluate(`(() => {
  const input = document.querySelector(".steps__add input");
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  setter.call(input, "清点回收粉末并记录批次");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  return "typed";
})()`);
await sleep(300);
await evaluate(`(() => {
  const btns = [...document.querySelectorAll(".steps__add button")];
  btns[btns.length - 1]?.click();
  return "clicked";
})()`);
await sleep(1500);
steps = await readSteps();
check(
  "手动加的步骤落在末尾",
  (steps?.items?.length ?? 0) === 6 &&
    (steps?.items?.[5]?.text ?? "").includes("清点回收粉末"),
  `${steps?.items?.length} 条｜末条：${steps?.items?.[5]?.text}`,
);

const removed = await evaluate(`(() => {
  const rows = [...document.querySelectorAll(".step")];
  const last = rows[rows.length - 1];
  last.querySelector(".step__del")?.click();
  return "clicked";
})()`);
await sleep(1500);
steps = await readSteps();
check("删除按钮能删掉那一条", removed === "clicked" && (steps?.items?.length ?? 0) === 5, `${steps?.items?.length} 条`);

// ---------------- 8. 重选方案要确认 ----------------
await clickByText("button", "从方案生成");
await sleep(1000);
await clickByText(".picker__title", "抗拉强度", true);
await sleep(300);
await clickByText(".el-dialog__footer button", "生成 5 条步骤");
await sleep(900);
const box = await evalJson(`(() => {
  const el = document.querySelector(".el-message-box");
  return JSON.stringify({ open: Boolean(el), text: (el?.querySelector(".el-message-box__message")?.textContent ?? "").replace(/\\s+/g, " ").trim() });
})()`);
check("已有步骤时先确认，且说清会替换几条", box?.open === true && (box?.text ?? "").includes("5 条"), box?.text);

await clickByText(".el-message-box button", "取消");
await sleep(900);
steps = await readSteps();
/* ⚠️ el-dialog 关闭后 **DOM 不销毁**（没有 destroy-on-close），
   数 `.picker__item` 会得到「还在」的假结论 —— 与 B4-16b 踩的是同一个坑。
   判据必须是可见性：看它所在的 overlay 是不是 display:none。 */
const afterCancel = await evalJson(`(() => {
  const nodes = [...document.querySelectorAll(".picker__item")];
  if (nodes.length === 0) return JSON.stringify({ visible: false, items: 0 });
  const first = nodes[0];
  const overlay = first.closest(".el-overlay");
  const rect = first.getBoundingClientRect();
  const hiddenByOverlay = overlay ? getComputedStyle(overlay).display === "none" : false;
  return JSON.stringify({
    visible: !hiddenByOverlay && rect.width > 0 && rect.height > 0,
    items: nodes.length,
  });
})()`);
check("取消替换后步骤原样保留", (steps?.items?.length ?? 0) === 5, `${steps?.items?.length} 条`);
check(
  "取消后方案弹窗一起关掉（不把用户留在遮罩里）",
  afterCancel?.visible === false,
  `DOM 仍有 ${afterCancel?.items} 项但不可见`,
);

// ---------------- 9. 切到对比页签 ----------------
await clickByText(".panel__tab", "文献对比");
await sleep(700);
const comparePane = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".panel__head--tabs button")].find((el) => (el.textContent ?? "").includes("开始对比") || (el.textContent ?? "").includes("重新对比"));
  return JSON.stringify({ hasBtn: Boolean(btn), stepsVisible: Boolean(document.querySelector(".steps")) });
})()`);
check(
  "切到「文献对比」后动作按钮换成「开始对比」，步骤面板收起",
  comparePane?.hasBtn === true && comparePane?.stepsVisible === false,
  "",
);
await shot("06-对比页签");

// ---------------- 10. 两档不溢出 ----------------
const overflow1440 = await evalJson(`(() => {
  const main = document.querySelector(".layout__main");
  return JSON.stringify({ over: main.scrollHeight - main.clientHeight });
})()`);
await cdp("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false });
await sleep(900);
const overflow1280 = await evalJson(`(() => {
  const main = document.querySelector(".layout__main");
  return JSON.stringify({ over: main.scrollHeight - main.clientHeight });
})()`);
await shot("07-1280");
check(
  "1440×900 与 1280×800 都不出整页滚动",
  (overflow1440?.over ?? 99) <= 2 && (overflow1280?.over ?? 99) <= 2,
  `1440 溢出 ${overflow1440?.over}px / 1280 溢出 ${overflow1280?.over}px`,
);

// ---------------- 收尾：把测试记录还原成无步骤 ----------------
await evaluate(`(async () => {
  await fetch("${BASE}/api/v1/experiment-records/${cleanupId}/steps", {
    method: "PATCH",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + localStorage.getItem("scia_access_token") },
    body: JSON.stringify({ steps: [] }),
  });
  return "restored";
})()`);

const failed = results.filter((r) => !r.ok);
console.log(`\n===== ${results.length - failed.length}/${results.length} 通过 =====`);
for (const item of failed) console.log(`  ✗ ${item.name}  ${item.detail}`);

ws.close();
child.kill();
process.exit(failed.length > 0 ? 1 : 0);
