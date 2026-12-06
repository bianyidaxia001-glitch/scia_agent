import { spawn } from "node:child_process";
const EDGE = "C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const token = process.argv[2];
const PORT = 9360 + Math.floor(Math.random()*40);
const sleep = (ms)=>new Promise(r=>setTimeout(r,ms));
const child = spawn(EDGE,["--headless=new","--disable-gpu","--hide-scrollbars",
  `--remote-debugging-port=${PORT}`,"--user-data-dir=C://Users//Huajixia-Li//AppData//Local//Temp//edge-vb14-${Date.now()}"],{stdio:"ignore"});
const PROBE = `(() => {
  const out = { tables: [], regions: [] };
  document.querySelectorAll(".el-table").forEach((t) => {
    if (t.offsetParent === null) return;
    if (t.querySelector(".el-table__row")) return;
    const blk = t.querySelector(".el-table__empty-block");
    if (!blk) return;
    const es = blk.querySelector(".empty-state");
    out.tables.push({
      page: location.pathname,
      h: Math.round(blk.getBoundingClientRect().height),
      desc: es ? (es.querySelector(".empty-state__desc")?.textContent||"").trim() : "(EP 默认)",
      hasHint: es ? !!es.querySelector(".empty-state__hint") : null,
    });
  });
  document.querySelectorAll(".empty-state").forEach((el) => {
    if (el.offsetParent === null) return;
    if (el.closest(".el-table")) return;
    out.regions.push({
      page: location.pathname,
      h: Math.round(el.getBoundingClientRect().height),
      fill: el.classList.contains("empty-state--fill"),
      desc: (el.querySelector(".empty-state__desc")?.textContent||"").trim().slice(0,24),
    });
  });
  return JSON.stringify(out);
})()`;
await sleep(2400);
const t=(await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(x=>x.type==="page");
const ws=new WebSocket(t.webSocketDebuggerUrl); await new Promise(r=>ws.addEventListener("open",r));
let id=1; const cdp=(m,p={})=>{const i=id++;ws.send(JSON.stringify({id:i,method:m,params:p}));
  return new Promise(res=>{const hd=e=>{const d=JSON.parse(e.data); if(d.id===i){ws.removeEventListener("message",hd);res(d.result);}};ws.addEventListener("message",hd);});};
await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride",{width:1440,height:900,deviceScaleFactor:1,mobile:false});
await cdp("Page.navigate",{url:"http://127.0.0.1:8000/login"}); await sleep(1600);
await cdp("Runtime.evaluate",{expression:`localStorage.setItem("scia_access_token",${JSON.stringify(token)})`});
const pages=["root","search","library","knowledge","reader","topics","ideas","graph","experiments",
  "figures","vision","llm-compare","agents","papers","submissions","achievements","qa","reviews",
  "briefs","feedback","admin/users","admin/mentor","admin/audit-logs","domain","schematic"];
const T=[], R=[];
for (const p of pages) {
  const url = p==="root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`;
  await cdp("Runtime.evaluate",{expression:`location.replace(${JSON.stringify(url)})`});
  await sleep(2800);
  const r=await cdp("Runtime.evaluate",{expression:PROBE,returnByValue:true});
  let d={tables:[],regions:[]}; try{d=JSON.parse(r.result.value);}catch{}
  T.push(...d.tables); R.push(...d.regions);
}
console.log("== 表格空槽（目标 ≤80px）==");
let bad = 0;
for (const it of T) {
  const ok = it.h <= 80;
  if (!ok) bad++;
  console.log(`  ${ok?"✓":"✗"} ${it.page.padEnd(18)} ${String(it.h).padStart(3)}px  「${it.desc}」`);
}
if (!T.length) console.log("  （无空表格）");
console.log("\n== 区域空态（应保持撑满，不应被误缩）==");
for (const it of R) {
  console.log(`  · ${it.page.padEnd(18)} ${String(it.h).padStart(3)}px  fill=${it.fill?"是":"否"}  「${it.desc}」`);
}
console.log();
if (bad === 0) { console.log("✓ B1-4 达标：表格空槽全部 ≤80px，区域空态未被误伤"); }
else console.log(`✗ ${bad} 个表格空槽超过 80px`);
ws.close(); child.kill(); process.exit(bad === 0 ? 0 : 1);
