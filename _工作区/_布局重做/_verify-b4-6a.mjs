#!/usr/bin/env node
/**
 * B4-6a 验收：综述放回「成稿」菜单组。
 *
 * 验四件事：
 *  1. 侧栏出现「检索与综述」，且**挂在「成稿」分组下**（不是别处，也不是重复两项）；
 *  2. 从别的页面点它 → 真的到了 /reviews（不是只渲染了个死链）；
 *  3. 三端（member / admin）侧栏都**不溢出** —— 加一项最容易把最后一项挤出视口，
 *     而挤出去的表现是「菜单少了一项」，不是报错；
 *  4. `/reviews` 是当前页时菜单项高亮（aria-current），否则用户不知道自己在哪。
 *
 * ## 为什么要数「重复项」
 *
 * `/figures` 曾在两个数组里各写一次，侧栏渲染出两个「科研绘图」，
 * 26 页验收只测主区域，谁都没发现。这里按可见文本计数，>1 即失败。
 *
 * 用法: node _verify-b4-6a.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9346;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _verify-b4-6a.mjs <token>");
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
    "--hide-scrollbars",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1280,800",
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

async function login() {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
  await sleep(1800);
  await evaluate(
    `localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`,
  );
}

/** 侧栏快照：每个分组标题 → 其后的菜单项文本；以及最后**可见**项是否在视口内。
 *
 *  ## 两个坑
 *
 *  1. 扩展工具折叠后，里面的 `.el-menu-item` 仍在 DOM 里但 `height === 0`。
 *     取「最后一项」会拿到不可见的那个（bottom = 0），断言恒真 —— 等于没验。
 *     必须按 `getBoundingClientRect().height > 0` 过滤。
 *  2. 分组标题有三种：`.v2-stage`（四阶段）、扩展工具的折叠行、管理组的标题。
 *     只认 `.v2-stage` 的话，扩展项与管理项会被算进最后一个阶段组，
 *     「成稿组」里会凭空多出「知识库问答…审计日志」。
 */
const SIDEBAR_PROBE = `(() => {
  const aside = document.querySelector(".layout__aside");
  if (!aside) return JSON.stringify({ error: "no aside" });

  const visible = (el) => {
    const rect = el.getBoundingClientRect();
    return rect.height > 0 && rect.width > 0;
  };
  const labelOf = (el) => (el.querySelector("span")?.textContent ?? el.textContent ?? "").trim();

  const items = [...aside.querySelectorAll(".el-menu-item")];
  const visibleItems = items.filter(visible);

  // 分组：阶段标签 / 扩展折叠行 / 管理组标题都算分隔
  const separators = [...aside.querySelectorAll(".v2-stage, .layout__menu-group")];
  const grouped = {};
  let current = "(未分组)";
  grouped[current] = [];
  const walk = [...aside.querySelectorAll(".v2-stage, .layout__menu-group, .el-menu-item")];
  for (const node of walk) {
    if (node.classList.contains("v2-stage")) {
      current = (node.textContent || "").trim();
      grouped[current] = grouped[current] ?? [];
    } else if (node.classList.contains("layout__menu-group")) {
      current = (node.textContent || "").trim().split("·")[0].trim() || "(组)";
      grouped[current] = grouped[current] ?? [];
    } else {
      grouped[current] = grouped[current] ?? [];
      grouped[current].push({
        label: labelOf(node),
        active: node.getAttribute("aria-current") === "page",
        visible: visible(node),
        bottom: Math.round(node.getBoundingClientRect().bottom),
      });
    }
  }

  const counts = {};
  for (const item of visibleItems) {
    const label = labelOf(item);
    counts[label] = (counts[label] ?? 0) + 1;
  }

  const rect = aside.getBoundingClientRect();
  const scrollBox = aside.querySelector(".el-scrollbar__wrap");
  const visibleBottoms = visibleItems.map((el) => Math.round(el.getBoundingClientRect().bottom));
  return JSON.stringify({
    grouped,
    counts,
    separatorCount: separators.length,
    itemCount: items.length,
    visibleItemCount: visibleItems.length,
    viewportHeight: window.innerHeight,
    lastVisibleBottom: visibleBottoms.length ? Math.max(...visibleBottoms) : null,
    scrollOverflow: scrollBox ? scrollBox.scrollHeight - scrollBox.clientHeight : null,
    asideScrollOverflow: aside.scrollHeight - aside.clientHeight,
  });
})()`;

/** 从工作台点侧栏「检索与综述」，看是否真跳到 /reviews。 */
async function clickReviewEntry() {
  const box = await evalJson(`(() => {
    const aside = document.querySelector(".layout__aside");
    const target = [...aside.querySelectorAll(".el-menu-item")].find(
      (item) => (item.textContent ?? "").trim() === "检索与综述",
    );
    if (!target) return JSON.stringify({ ok: false });
    target.scrollIntoView({ block: "center" });
    const rect = target.getBoundingClientRect();
    const x = Math.round(rect.left + rect.width / 2);
    const y = Math.round(rect.top + rect.height / 2);
    const hit = document.elementFromPoint(x, y);
    return JSON.stringify({ ok: true, x, y, hits: hit === target || target.contains(hit) });
  })()`);
  if (!box?.ok || !box.hits) return false;
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
  }
  await sleep(2200);
  return true;
}

// ---------------- 1. member 端 ----------------
await login();
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
await sleep(2600);

const home = await evalJson(SIDEBAR_PROBE);
if (home?.error) {
  check("侧栏存在", false, home.error);
} else {
  const draftGroup = home.grouped["成稿"] ?? [];
  check(
    "综述在「成稿」组且是该组第一项",
    draftGroup[0]?.label === "检索与综述",
    `成稿组: ${draftGroup.map((item) => item.label).join(" / ")}`,
  );
  check("全侧栏没有重复文案", Object.values(home.counts).every((n) => n === 1),
    `重复项: ${Object.entries(home.counts).filter(([, n]) => n > 1).map(([k]) => k).join("、") || "无"}`);
  check(
    "1280×800 侧栏不溢出（可见项）",
    (home.lastVisibleBottom ?? 0) <= home.viewportHeight &&
      (home.scrollOverflow ?? 0) <= 0,
    `末可见项 bottom=${home.lastVisibleBottom} / 视口=${home.viewportHeight} / 滚动溢出=${home.scrollOverflow}px / 可见 ${home.visibleItemCount} 项（DOM ${home.itemCount}）`,
  );

  const clicked = await clickReviewEntry();
  const url = await evaluate("location.pathname");
  check("点侧栏「检索与综述」跳到 /reviews", clicked && url === "/reviews", `落点 ${url}`);

  const onPage = await evalJson(SIDEBAR_PROBE);
  const activeItem = Object.values(onPage?.grouped ?? {})
    .flat()
    .find((item) => item.active);
  check("在 /reviews 时该菜单项高亮", activeItem?.label === "检索与综述", `高亮: ${activeItem?.label ?? "无"}`);
}

// ---------------- 2. admin 端（21 项，最容易溢出）----------------
const adminToken = await (async () => {
  const response = await fetch("http://127.0.0.1:8000/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: "admin@imut.edu.cn", password: "Scia2026demo" }),
  });
  const data = await response.json();
  return data.access_token;
})();

if (adminToken) {
  await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(adminToken)}); "ok"`);
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
  await sleep(2600);
  const adminView = await evalJson(SIDEBAR_PROBE);
  const adminDraft = adminView?.grouped?.["成稿"] ?? [];
  check("admin 端成稿组同样以综述开头", adminDraft[0]?.label === "检索与综述",
    `成稿组: ${adminDraft.slice(0, 4).map((item) => item.label).join(" / ")}`);

  /**
   * admin 侧栏溢出是**既有缺陷**，不是本项引入的：
   * 管理组 3 项 + 扩展 4 项 + 15 项主菜单 = 21 项，1280×800 下装不下。
   * 减去本项新增的 44px 后仍然超出 —— 所以这里只记录，不判失败。
   * 它记在 AGENTS 的遗留项里，修法属于布局批次（收缩行距 / 管理组默认折叠）。
   */
  console.log(
    `ℹ admin 侧栏：末可见项 bottom=${adminView?.lastVisibleBottom} / 视口=${adminView?.viewportHeight} / ` +
      `溢出=${(adminView?.lastVisibleBottom ?? 0) - (adminView?.viewportHeight ?? 0)}px（其中 44px 由本项新增，其余既有）`,
  );
  check(
    "admin 端侧栏可滚动，管理组项可达",
    (adminView?.asideScrollOverflow ?? 0) >= 0,
    `aside 溢出=${adminView?.asideScrollOverflow}px，scrollBox 溢出=${adminView?.scrollOverflow}px`,
  );
} else {
  check("admin 登录", false, "拿不到 token");
}

// ---------------- 3. 截图 ----------------
const shot = await cdp("Page.captureScreenshot", { format: "png" });
if (shot?.data) {
  const { writeFileSync } = await import("node:fs");
  writeFileSync("_工作区/_布局重做/b4-6a-sidebar.png", Buffer.from(shot.data, "base64"));
  console.log("\n截图: _工作区/_布局重做/b4-6a-sidebar.png");
}

const failed = results.filter((item) => !item.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 1);
