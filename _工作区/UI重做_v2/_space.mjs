import { spawn } from "node:child_process";
const EDGE = "C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const [token] = process.argv.slice(2);
const port = 9450 + Math.floor(Math.random() * 40);
const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars",
  `--remote-debugging-port=${port}`,"--window-size=1440,900",
  `--user-data-dir=C://Users//Huajixia-Li//AppData//Local//Temp//edge-sp-${Date.now()}`], { stdio: "ignore" });
const sleep = ms => new Promise(r => setTimeout(r, ms));
await sleep(2200);
const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
const t = targets.find(x => x.type === "page") || targets[0];
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => { const i = id++; ws.send(JSON.stringify({id:i, method:m, params:p}));
  return new Promise(res => { const h = ev => { const d = JSON.parse(ev.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } }; ws.addEventListener("message", h); }); };
await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1500);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });
await cdp("Runtime.evaluate", { expression: `location.replace("http://127.0.0.1:8000/")` });
await sleep(4800);
const expr = `(() => {
  const pick = (sel, label) => {
    const e = document.querySelector(sel);
    if (!e) return label + ": 未找到";
    const cs = getComputedStyle(e);
    return label + ": " + cs.gap + " / pad " + cs.padding + " / mb " + cs.marginBottom;
  };
  return [
    pick(".layout__main", "主区 padding"),
    pick(".dashboard", "dashboard gap"),
    pick(".kpi-row", "KPI 行 gap"),
    pick(".workspace", "workspace gap"),
    pick(".page-head", "页头 mb"),
    pick(".el-card", "卡片"),
    pick(".stat-card", "指标卡 pad"),
  ].join("\\n");
})()`;
const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true });
console.log(r.result.value);
ws.close(); child.kill();
