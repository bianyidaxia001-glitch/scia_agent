// 批量截取带鉴权的页面。
// 用法：node _shot.mjs <token> <输出目录> <路径1> <路径2> ...
// 说明：用独立 user-data-dir 起 Edge，先访问注入页写入 token 再 replace 到目标页。
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync, existsSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const [token, outDir, ...pages] = process.argv.slice(2);
mkdirSync(outDir, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const p of pages) {
  // 参数用「logical name」而不是带前导斜杠的路径：Git Bash 会把 "/x" 转成 Windows 路径。
  const name = p === "root" ? "home" : p.replace(/\//g, "_");
  const url = p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`;
  const port = 9500 + Math.floor(Math.random() * 300);
  const child = spawn(
    EDGE,
    [
      "--headless=new",
      "--disable-gpu",
      "--hide-scrollbars",
      `--remote-debugging-port=${port}`,
      `--window-size=${process.env.SHOT_W || 1440},${process.env.SHOT_H || 900}`,
      `--user-data-dir=C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-s3-${Date.now()}-${name}`,
    ],
    { stdio: "ignore" },
  );
  await sleep(2200);

  let targets = [];
  try {
    targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  } catch {
    console.log("无法连接调试端口", name);
    child.kill();
    continue;
  }
  const page = targets.find((t) => t.type === "page") || targets[0];
  if (!page) {
    console.log("无 target", name);
    child.kill();
    continue;
  }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r));
  let id = 1;
  const cdp = (method, params = {}) => {
    const myId = id++;
    ws.send(JSON.stringify({ id: myId, method, params }));
    return new Promise((res) => {
      const h = (ev) => {
        const m = JSON.parse(ev.data);
        if (m.id === myId) {
          ws.removeEventListener("message", h);
          res(m.result);
        }
      };
      ws.addEventListener("message", h);
    });
  };

  await cdp("Page.enable");
  await cdp("Runtime.enable");
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
  await sleep(1800);
  await cdp("Runtime.evaluate", {
    expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
  });
  await cdp("Runtime.evaluate", { expression: `location.replace(${JSON.stringify(url)})` });
  await sleep(4200);

  const shot = await cdp("Page.captureScreenshot", { format: "png" });
  writeFileSync(join(outDir, `${name}.png`), Buffer.from(shot.data, "base64"));
  const path = await cdp("Runtime.evaluate", { expression: "location.pathname", returnByValue: true });
  console.log(`shot: ${name}  路径=${path.result?.value}`);
  ws.close();
  child.kill();
  await sleep(300);
}
