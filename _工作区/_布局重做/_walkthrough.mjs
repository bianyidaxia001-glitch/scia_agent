/**
 * 冷门功能走查：逐个点开，记录「能打开 / 有内容 / 有报错」。
 *
 * ## 为什么需要这个
 *
 * 审计日志显示 idea / agent / review / brief / domain / 大模型对比 这几处的
 * 调用次数全部 <10 —— 意味着它们**从未被真正验证过**。
 * 而这类功能最危险：演示时点开会露馅，但没人点，就一直不知道。
 *
 * ## 判据
 *
 * - `open`    页面容器出现了（不是白屏、不是 404）
 * - `error`   有没有 el-alert--error / 红色报错文字
 * - `empty`   有没有空态（EmptyState 的「暂无…」）
 * - `data`    有没有表格行 / 卡片 / 列表项 —— 有内容才算"能看"
 *
 * 用法：node _walkthrough.mjs <token>
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9360;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _walkthrough.mjs <token>");
  process.exit(1);
}

/** 冷门功能清单：路径 + 中文名 + 判据容器（找不到容器说明页面结构变了） */
const TARGETS = [
  { path: "ideas", name: "Idea 工作台", selector: ".idea-page" },
  { path: "graph", name: "知识图谱", selector: ".graph-view" },
  { path: "reviews", name: "RAG 检索与综述", selector: ".layout__main" },
  { path: "briefs", name: "文献简报", selector: ".layout__main" },
  { path: "domain", name: "领域知识", selector: ".domain-page" },
  { path: "llm-compare", name: "大模型对比", selector: ".llm-page" },
  { path: "agents", name: "多智能体", selector: ".agents-page" },
  { path: "achievements", name: "成果展示", selector: ".achievement-page" },
  { path: "figures", name: "科研绘图", selector: ".figure-page" },
  { path: "qa", name: "知识库问答", selector: ".qa-page" },
  { path: "vision", name: "配图理解", selector: ".vision-page" },
  { path: "experiments", name: "实验对比", selector: ".exp-view" },
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(
  EDGE,
  [
    "--headless=new", "--disable-gpu", "--hide-scrollbars",
    "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${PORT}`, "--window-size=1440,900",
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
  } catch { /* 等 */ }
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

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

const PROBE = (selector) => `
(() => {
  const main = document.querySelector(".layout__main");
  if (!main) return JSON.stringify({ err: "no main" });
  const root = document.querySelector(${JSON.stringify(selector)}) || main;

  // 报错：el-alert 的错误态，或含「失败 / 错误 / 加载失败」的红字
  // 只认 error：warning 常用于「如实标注降级」，那是产品选择不是缺陷
  const alerts = [...main.querySelectorAll(".el-alert--error")]
    .map((e) => (e.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 60));
  const errTexts = [...main.querySelectorAll("[class*=error], [class*=Error]")]
    .map((e) => (e.textContent || "").replace(/\\s+/g, " ").trim())
    .filter((s) => s.length > 0 && s.length < 80 && /失败|错误|异常/.test(s))
    .slice(0, 3);

  // 空态
  const emptyEl = main.querySelector("[class*=empty], [class*=Empty]");
  const empty = emptyEl ? (emptyEl.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 50) : "";

  // 有内容：表格行 / 卡片 / 列表项
  const rows = main.querySelectorAll(".el-table__row").length;
  const cards = main.querySelectorAll(".el-card, [class*=card]").length;
  const items = main.querySelectorAll("li, .el-timeline-item, .plan-card, .ach-card").length;
  // 画布类页面（绘图 / 图谱）的正文在 canvas 里，不算空
  const canvases = main.querySelectorAll("canvas").length;

  // 视口内是否有可读文字（白屏判据）
  const textLen = (root.textContent || "").replace(/\\s+/g, "").length;

  return JSON.stringify({
    open: true,
    textLen,
    rows, cards, items, canvases,
    alerts: alerts.slice(0, 3),
    errTexts,
    empty,
  });
})()`;

console.log("页面".padEnd(20) + "字量  表格行  卡片  列表  画布  状态");
console.log("-".repeat(72));

const problems = [];

for (const target of TARGETS) {
  await cdp("Page.navigate", { url: `http://127.0.0.1:8000/${target.path}` });
  await sleep(4000);
  const r = await cdp("Runtime.evaluate", {
    expression: PROBE(target.selector),
    returnByValue: true,
  });
  let d;
  try {
    d = JSON.parse(r.result.value);
  } catch {
    console.log(`${target.name.padEnd(20)} 解析失败`);
    problems.push(`${target.name}: 探测失败`);
    continue;
  }
  if (d.err) {
    console.log(`${target.name.padEnd(20)} ${d.err}`);
    problems.push(`${target.name}: ${d.err}`);
    continue;
  }

  // 判状态
  let status = "正常";
  if (d.textLen < 40) {
    status = "白屏";
    problems.push(`${target.name}: 页面几乎无文字（${d.textLen} 字）`);
  } else if (d.alerts.length > 0 || d.errTexts.length > 0) {
    status = `报错: ${(d.alerts[0] ?? d.errTexts[0] ?? "").slice(0, 30)}`;
    problems.push(`${target.name}: ${status}`);
  } else if (d.rows === 0 && d.cards === 0 && d.items === 0 && d.canvases === 0) {
    status = "无内容";
    problems.push(`${target.name}: 没有任何表格行/卡片/列表项`);
  }

  console.log(
    target.name.padEnd(20) +
      String(d.textLen).padStart(5) +
      String(d.rows).padStart(8) +
      String(d.cards).padStart(6) +
      String(d.items).padStart(6) +
      String(d.canvases).padStart(6) +
      "  " +
      status,
  );
}

console.log("-".repeat(72));
if (problems.length === 0) {
  console.log("全部正常");
} else {
  console.log("需要处理：");
  for (const p of problems) console.log("  · " + p);
}

ws.close();
child.kill();
