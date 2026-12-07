/**
 * 旧版 UI 预览服务器（一次性工具，不进交付包）。
 *
 * ## 为什么需要它
 *
 * 旧版是 v2「稿纸」之前的 UI（主色 `#2563eb` 蓝），只在 git 历史 `4815b39` 里。
 * 要判断「老板说的是不是这一版」，必须**真的把它跑起来截图** ——
 * 读 CSS 变量只能确认主色，看不出布局差异。
 *
 * 三件事：静态托管旧版 dist、把 `/api` 代理到 8000 的后端、
 * SPA 路由回退到 index.html（否则直接访问 /library 之类会 404）。
 *
 * 用法: node _uiold_server.mjs [port]
 */
import { createReadStream, existsSync, statSync } from "node:fs";
import { createServer, request as httpRequest } from "node:http";
import { extname, join, normalize } from "node:path";

const ROOT = join(import.meta.dirname, "_uiold", "frontend", "dist");
const PORT = Number(process.argv[2] ?? 5174);
const BACKEND = "http://127.0.0.1:8000";

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".woff2": "font/woff2",
  ".json": "application/json; charset=utf-8",
};

const server = createServer((req, res) => {
  const url = req.url ?? "/";

  // API 与健康检查转发给后端：旧版前端的 baseURL 是相对路径 /api/v1
  if (url.startsWith("/api") || url.startsWith("/healthz") || url.startsWith("/readyz")) {
    const target = new URL(url, BACKEND);
    const proxy = httpRequest(
      {
        hostname: target.hostname,
        port: target.port,
        path: target.pathname + target.search,
        method: req.method,
        headers: { ...req.headers, host: target.host },
      },
      (upstream) => {
        res.writeHead(upstream.statusCode ?? 502, upstream.headers);
        upstream.pipe(res);
      },
    );
    proxy.on("error", () => {
      res.writeHead(502, { "content-type": "text/plain; charset=utf-8" });
      res.end("后端未启动（127.0.0.1:8000）");
    });
    req.pipe(proxy);
    return;
  }

  // 静态文件；找不到就回退 index.html（SPA 的 history 路由）
  let path = normalize(join(ROOT, decodeURIComponent(url.split("?")[0])));
  if (!path.startsWith(ROOT)) {
    res.writeHead(403).end("forbidden");
    return;
  }
  if (!existsSync(path) || statSync(path).isDirectory()) {
    path = join(ROOT, "index.html");
  }
  if (!existsSync(path)) {
    res.writeHead(404).end("dist 不存在：先在 _uiold/frontend 里 build");
    return;
  }
  res.writeHead(200, { "content-type": MIME[extname(path)] ?? "application/octet-stream" });
  createReadStream(path).pipe(res);
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`旧版 UI: http://127.0.0.1:${PORT}  （dist=${ROOT}）`);
});
