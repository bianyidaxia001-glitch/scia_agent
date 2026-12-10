import { spawn } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
const EDGE="C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const PROFILE="C://Users//Huajixia-Li//AppData//Local//Temp//edge-verify-fixed";
const PORT=9389; const BASE="http://127.0.0.1:8000";
const [token]=process.argv.slice(2);
const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));
for(const f of ["SingletonLock","SingletonSocket","SingletonCookie","DevToolsActivePort"]){try{const p=join(PROFILE,f);if(existsSync(p))unlinkSync(p);}catch{}}
const child=spawn(EDGE,["--headless=new","--disable-gpu","--no-first-run","--no-default-browser-check","--disable-extensions",`--remote-debugging-port=${PORT}`,"--window-size=1440,900",`--user-data-dir=${PROFILE}`],{stdio:"ignore"});
for(let i=0;i<70;i++){await sleep(300);try{if((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok)break;}catch{}}
const t=await(await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const page=t.find(x=>x.type==="page")??t[0];
const ws=new WebSocket(page.webSocketDebuggerUrl);
await new Promise(r=>ws.addEventListener("open",r));
let id=1;
const cdp=(m,p={})=>{const i=id++;ws.send(JSON.stringify({id:i,method:m,params:p}));return new Promise(r=>{const hx=(e)=>{const d=JSON.parse(e.data);if(d.id===i){ws.removeEventListener("message",hx);r(d.result);}};ws.addEventListener("message",hx);});};
const ev=async(x)=>{const r=await cdp("Runtime.evaluate",{expression:x,returnByValue:true,awaitPromise:true});return r?.result?.value;};
await cdp("Page.navigate",{url:`${BASE}/login`});await sleep(1600);
await ev(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
for (const [name,path] of [["02-工作台","/"],["03-文献库","/library"],["05-实验对比","/experiments"]]) {
  await cdp("Page.navigate",{url:`${BASE}${path}`});await sleep(4800);
  const s=await cdp("Page.captureScreenshot",{format:"png"});
  writeFileSync(join(process.cwd(),`_v2-${name}.png`),Buffer.from(s.data,"base64"));
  console.log("  →", `_v2-${name}.png`);
}
ws.close();child.kill();
