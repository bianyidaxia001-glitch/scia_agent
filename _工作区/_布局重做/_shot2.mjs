/**
 * 批量截图（2026-12-02 重写）。
 *
 * 与旧 _shot.mjs 的差别只有一个：**user-data-dir 放在项目内并复用**。
 * 旧脚本每次在 %TEMP% 建一个新目录且从不删除，跑了两百多次之后
 * Temp 里堆了 439 个 profile，Edge 启动从 2s 变成 40s+，最终超时被 SIGTERM。
 * 现在固定一个目录，跑前清掉 Lock 文件，跑完保留（复用可加速启动）。
 *
 * 用法：node _shot2.mjs <token> <输出目录> <路径1> [路径2 ...]
 */
import { spawn } from "node:child_process";
import { mkdirSync, existsSync, rmSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const ROOT = "C:\\Users\\Huajixia-Li\\Desktop\\科研辅助agent";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-fixed";

const [token, outDir, ...pages] = process.argv.slice(2);
if (!token || !outDir || pages.length === 0) {
  console.error("用法：node _shot2.mjs <token> <输出目录> <路径...>");
  process.exit(1);
}
mkdirSync(outDir, { recursive: true });

// 清掉上次残留的单例锁，否则新实例会把参数转交给不存在的旧进程然后立刻退出
for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  const p = join(PROFILE, f);
  try {
    if (existsSync(p)) unlinkSync(p);
  } catch { /* 锁文件被占用就跳过，不影响本次 */ }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const p of pages) {
  const name = p === "root" ? "home" : p.replace(/\//g, "_");
  const url = p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`;
  const port = 9222;
  const child = spawn(
    EDGE,
    [
      "--headless=new",
      "--disable-gpu",
      "--hide-scrollbars",
      "--no-first-run",
      "--no-default-browser-check",
      "--disable-extensions",
      `--remote-debugging-port=${port}`,
      `--window-size=${process.env.SHOT_W || 1440},${process.env.SHOT_H || 900}`,
      `--user-data-dir=${PROFILE}`,
    ],
    { stdio: "ignore" },
  );

  // 等调试端口就绪（轮询，不盲等固定时长）
  let ready = false;
  for (let i = 0; i < 60; i++) {
    await sleep(300);
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (r.ok) {
        ready = true;
        break;
      }
    } catch { /* 还没起来 */ }
  }
  if (!ready) {
    console.log(`  ${name} 调试端口未就绪`);
    child.kill();
    continue;
  }

  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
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
  await cdp("Runtime.evaluate", { expression: `location.replace(${JSON.stringify(url)})` });
  await sleep(4000);

  const shot = await cdp("Page.captureScreenshot", { format: "png" });
  const { writeFileSync } = await import("node:fs");
  writeFileSync(join(outDir, `${name}.png`), Buffer.from(shot.data, "base64"));
  console.log(`  ${name}.png`);

  ws.close();
  child.kill();
  await sleep(400);
}
