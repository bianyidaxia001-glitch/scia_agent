/**
 * 批量截图（按 `标签|路径` 逐页拍）。
 *
 * 只在**不套 layout** 的页面上用得到（登录 / 注册 / 403）——
 * 套 layout 的页面走 `_walkthrough.mjs --shot`，那里同时产出结构化探针结果，
 * 不必拍两遍。
 *
 * 用法：
 *   node _工作区/_shot.mjs <token> <输出目录> [--w 1440] [--h 900] "登录|/login" ...
 *
 * token 传空串 `""` 表示匿名（登录/注册页本身不需要登录态）。
 */
import { launch } from "./_browser.mjs";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const argv = process.argv.slice(2);
const wi = argv.indexOf("--w");
const hi = argv.indexOf("--h");
const WIDTH = wi > -1 ? Number(argv[wi + 1]) : 1440;
const HEIGHT = hi > -1 ? Number(argv[hi + 1]) : 900;
/* 去掉选项及其值，剩下的是位置参数：token / outDir / 页面 */
const positional = argv.filter((a, i) => {
  if (a === "--w" || a === "--h") return false;
  if (i > 0 && (argv[i - 1] === "--w" || argv[i - 1] === "--h")) return false;
  return true;
});

const [token, outDir, ...rest] = positional;
const pages = rest.length ? rest : ["01-工作台|/", "02-文献库|/library"];
mkdirSync(outDir, { recursive: true });

const b = await launch({ width: WIDTH, height: HEIGHT });
try {
  if (token) {
    await b.login(token);
  } else {
    await b.goto("http://127.0.0.1:8000/login", 1500);
  }
  for (const p of pages) {
    const [label, path] = p.split("|");
    await b.goto(`http://127.0.0.1:8000${path}`, 5000);
    await b.screenshot(join(outDir, `${label}.png`));
    console.log(`  ${label} 已截  ${WIDTH}×${HEIGHT}`);
  }
} finally {
  await b.close();
}
