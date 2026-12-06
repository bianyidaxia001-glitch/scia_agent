/**
 * B3-3 右键菜单的真实浏览器验收。
 *
 * ## 判据（计划表原话）
 *
 * 「5 个动作可用；键盘 Esc 关闭」
 *
 * 计划表还点名了一个坑：「右键菜单会被 `overflow:hidden` 裁掉，用 teleport 到 body；
 * teleport 后 scoped 样式失效，要全局类」。这一项要**同时验这两条**：
 *
 * 1. 菜单在表格最后一行右键时**完整可见**（不被 `.face-body` 裁掉）——
 *    用 `getBoundingClientRect` 量，再用 `elementFromPoint` 确认最下面那一项
 *    真的在视口里（不是被别的元素盖住）；
 * 2. 菜单的样式**没有失效**：背景不是透明、边框宽度不是 0 ——
 *    如果 scoped 真的失效，这两项会回到浏览器默认值（transparent / 0px）。
 *
 * ## 五个动作怎么验
 *
 * 前四个能通过「点了之后出现什么」确认：精读打开跳路由、加入引用池出对话框、
 * 复制引文出成功提示、加标签出对话框。删除是破坏性的，**只验按钮可用不真点**，
 * 并额外验「别人的文献里它是禁用的」（用 role=menuitem 的 disabled 属性）。
 *
 * 用法：node _verify-b3-3.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-b3-3.mjs <token>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用就跳过 */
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
    "--window-size=1440,900",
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
  } catch {
    /* 还没起 */
  }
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

async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (r?.exceptionDetails) {
    return { err: r.exceptionDetails.exception?.description ?? "求值异常" };
  }
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return { err: "无法解析", raw: String(raw).slice(0, 160) };
  }
}

await cdp("Page.enable");
await cdp("Runtime.enable");

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

async function gotoLibrary() {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
  await sleep(4000);
}
await gotoLibrary();

/**
 * 在**最后一行**上触发右键。
 *
 * 必须用最后一行：`overflow: hidden` 只裁超出容器的那部分，
 * 第 1 行的菜单永远在容器内 —— 在那上面测「没被裁」是测不出来的。
 */
async function rightClickLastRow() {
  return evalJson(`(() => {
    const rows = [...document.querySelectorAll(".face-body .el-table__row")];
    const row = rows[rows.length - 1];
    if (!row) return JSON.stringify({ ok: false, reason: "no rows" });
    const rect = row.getBoundingClientRect();
    // 把光标放在行内的「期刊 / 年份」位置：靠右但不贴边，
    // 贴右边会触发翻转，翻转本身是另一项判据
    const x = Math.round(rect.left + 220);
    const y = Math.round(rect.top + rect.height / 2);
    row.dispatchEvent(new MouseEvent("contextmenu", {
      bubbles: true, cancelable: true, clientX: x, clientY: y, button: 2,
    }));
    return JSON.stringify({ ok: true, x, y, rowTop: Math.round(rect.top), rowBottom: Math.round(rect.bottom) });
  })()`);
}

/* ---------------- ① 菜单出现且完整可见 ---------------- */
const click = await rightClickLastRow();
check("最后一行能右键", click.ok === true, click.reason ?? "");

let d = await evalJson(`(() => {
  const menu = document.querySelector(".ctx-menu");
  if (!menu) return JSON.stringify({ open: false });
  const rect = menu.getBoundingClientRect();
  const items = [...menu.querySelectorAll(".ctx-menu__item")];
  const last = items[items.length - 1];
  const lastRect = last ? last.getBoundingClientRect() : null;
  // 最下面那一项的**中心点**上，elementFromPoint 拿到的应该是它自己
  // —— 如果被别的元素盖住（或落到了容器外），这里会返回别的节点
  const probe = lastRect
    ? document.elementFromPoint(
        Math.round(lastRect.left + lastRect.width / 2),
        Math.round(lastRect.top + lastRect.height / 2),
      )
    : null;
  const style = getComputedStyle(menu);
  return JSON.stringify({
    open: true,
    count: items.length,
    labels: items.map((e) => e.textContent.trim()),
    inViewport: rect.top >= 0 && rect.left >= 0 && rect.bottom <= window.innerHeight + 0.5,
    top: Math.round(rect.top),
    bottom: Math.round(rect.bottom),
    viewportH: window.innerHeight,
    lastItemHit: probe === last,
    lastItemTag: probe ? probe.tagName + "." + probe.className : "null",
    bg: style.backgroundColor,
    borderWidth: style.borderTopWidth,
    position: style.position,
  });
})()`);

check("右键弹出菜单", d.open === true);
check("五个动作都在", d.count === 5, (d.labels || []).join(" / "));
check(
  "菜单在视口内（没被 overflow 裁掉）",
  d.inViewport === true,
  `菜单 ${d.top}~${d.bottom}px / 视口 ${d.viewportH}px`,
);
check("最后一项点得到（没被别的元素盖住）", d.lastItemHit === true, d.lastItemTag);
check(
  "scoped 样式生效（背景不透明、有边框）",
  d.bg !== "rgba(0, 0, 0, 0)" && d.borderWidth !== "0px",
  `bg=${d.bg} border=${d.borderWidth}`,
);
check("菜单是 fixed 定位（teleport 到 body 后不被祖先影响）", d.position === "fixed", d.position);

/* ---------------- ② Esc 关闭 ---------------- */
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await sleep(500);
d = await evalJson(`(() => JSON.stringify({ open: Boolean(document.querySelector(".ctx-menu")) }))()`);
check("Esc 关闭菜单", d.open === false);

/* ---------------- ③ 键盘上下键能移动高亮 ---------------- */
await rightClickLastRow();
await sleep(400);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
await sleep(250);
d = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".ctx-menu__item")];
  return JSON.stringify({ activeIndex: items.findIndex((e) => e.classList.contains("is-active")) });
})()`);
check("↓ 键移动高亮（键盘能用）", d.activeIndex === 1, `高亮第 ${d.activeIndex + 1} 项`);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await sleep(300);

/* ---------------- ④ 复制引文 ---------------- */
await rightClickLastRow();
await sleep(400);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".ctx-menu__item")].find((e) => e.textContent.trim() === "复制引文");
  item?.click();
  return "clicked";
})()`);
await sleep(2500);
d = await evalJson(`(() => ({
  toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
  menuOpen: Boolean(document.querySelector(".ctx-menu")),
}))()`);
check("复制引文给出成功提示", /已复制/.test(d.toast ?? ""), d.toast ?? "(无提示)");
check("点完菜单自动关闭", d.menuOpen === false);

/* ---------------- ⑤ 加入引用池 ---------------- */
await rightClickLastRow();
await sleep(400);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".ctx-menu__item")].find((e) => e.textContent.trim() === "加入引用池");
  item?.click();
  return "clicked";
})()`);
await sleep(2500);
d = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "加入引用池");
  if (!dlg) return JSON.stringify({ open: false });
  return JSON.stringify({
    open: dlg.offsetParent !== null,
    hasSelect: Boolean(dlg.querySelector(".el-select")),
    lead: (dlg.innerText || "").replace(/\\s+/g, " ").slice(0, 80),
  });
})()`);
check("「加入引用池」弹出选论文对话框", d.open === true);
check("对话框里有论文选择器", d.hasSelect === true);
check("说明了「会加到哪篇参考文献」", /参考文献/.test(d.lead ?? ""), (d.lead ?? "").slice(0, 60));

// **真的加一次**：只验「对话框打开了」验不到接线（本项目头号缺陷类型）。
// 加入是幂等的（同一文献重复加入池大小不变），所以这一步对演示数据无害。
const citeReady = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "加入引用池");
  const btn = [...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === "加入");
  if (!btn) return JSON.stringify({ ok: false, reason: "no button" });
  if (btn.disabled) return JSON.stringify({ ok: false, reason: "button disabled（没有可选论文）" });
  btn.click();
  return JSON.stringify({ ok: true });
})()`);
if (citeReady.ok === true) {
  await sleep(2500);
  d = await evalJson(`(() => ({
    toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
    dialogOpen: (() => {
      const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "加入引用池");
      return dlg ? dlg.offsetParent !== null : false;
    })(),
  }))()`);
  check("加入引用池真的成功（提示含条数）", /已加入引用池（现 \d+ 条）/.test(d.toast ?? ""), d.toast ?? "(无提示)");
  check("成功后对话框自动关闭", d.dialogOpen === false);
} else {
  check("加入引用池按钮可用", false, citeReady.reason ?? "");
  await evalJson(`(() => {
    const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "加入引用池");
    [...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === "取消")?.click();
    return "closed";
  })()`);
  await sleep(600);
}

/* ---------------- ⑥ 加标签 ---------------- */
await rightClickLastRow();
await sleep(400);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".ctx-menu__item")].find((e) => e.textContent.trim() === "加标签");
  item?.click();
  return "clicked";
})()`);
await sleep(900);
d = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "标签");
  if (!dlg) return JSON.stringify({ open: false });
  // 标签块是自建 TagInput 的 .tag-input__chip（不是 .el-tag）——
  // 选错选择器会让这条断言永远「0 个」却照样通过
  const tags = [...dlg.querySelectorAll(".tag-input__chip")].map((e) =>
    e.textContent.replace("×", "").trim(),
  );
  return JSON.stringify({ open: dlg.offsetParent !== null, tagCount: tags.length, tags });
})()`);
check("「加标签」弹出标签对话框", d.open === true);
check(
  "带出了该文献已有的标签（可增可删）",
  (d.tagCount ?? 0) >= 1,
  `${d.tagCount ?? 0} 个：${(d.tags ?? []).join("/")}`,
);

// **真的存一次**：只验「对话框能打开」等于没验接线（本项目头号缺陷类型）
const TAG = `b33-${Date.now().toString(36).slice(-4)}`;

// 标签输入换成自建的 TagInput（原来用 el-select 的 allow-create，
// 而它的「回车添加」在没有任何静态选项时不生效 —— 键盘只有 ↓+回车 才行）
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "标签");
  const input = dlg.querySelector(".tag-input__field");
  if (!input) return JSON.stringify({ ok: false });
  input.focus();
  return JSON.stringify({ ok: document.activeElement === input });
})()`).then((r) => check("标签输入框可聚焦（自建 TagInput）", r.ok === true));

await cdp("Input.insertText", { text: TAG });
await sleep(300);
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(500);

d = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "标签");
  return JSON.stringify({ tags: [...dlg.querySelectorAll(".tag-input__chip")].map((e) => e.textContent.trim().replace("×", "").trim()) });
})()`);
check("回车就能加标签（不再需要先按 ↓）", (d.tags ?? []).includes(TAG), (d.tags ?? []).join("/"));

// 点「保存」——标签对话框是**显式保存**（不是面板那种失焦即存），
// 所以「加了标签」与「存进库」之间还差这一步，必须真的点
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "标签");
  const btn = [...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === "保存");
  if (!btn) return "no-button";
  btn.click();
  return "saved";
})()`);
await sleep(2200);
d = await evalJson(`(() => ({
  toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
  dialogOpen: (() => {
    const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.querySelector(".el-dialog__title")?.textContent.trim() === "标签");
    return dlg ? dlg.offsetParent !== null : false;
  })(),
}))()`);
check("保存标签给出成功提示", /已保存|已清空标签/.test(d.toast ?? ""), d.toast ?? "(无提示)");
check("保存后对话框关闭", d.dialogOpen === false);

// 回到服务端确认落库 —— **不信前端 toast**：toast 只说明请求没抛错，
// 而「PATCH 的字段名写错被后端静默忽略」这类问题只有再查一次才暴露
const persisted = await evalJson(`(async () => {
  const token = localStorage.getItem("scia_access_token");
  const resp = await fetch("http://127.0.0.1:8000/api/v1/library/documents?page=1&page_size=100&tag=" + encodeURIComponent(${JSON.stringify(TAG)}), {
    headers: { Authorization: "Bearer " + token },
  });
  const body = await resp.json();
  return JSON.stringify({ status: resp.status, total: body.total ?? -1 });
})()`);
check(
  "新标签落库（按标签能筛出这一条）",
  persisted.status === 200 && (persisted.total ?? 0) >= 1,
  `HTTP ${persisted.status} 命中 ${persisted.total} 条`,
);

/* ---------------- ⑦ 精读打开（跳路由） ---------------- */
await rightClickLastRow();
await sleep(400);
const beforePath = await evalJson(`(() => JSON.stringify({ path: location.pathname }))()`);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".ctx-menu__item")].find((e) => e.textContent.trim() === "精读打开");
  item?.click();
  return "clicked";
})()`);
await sleep(2500);
d = await evalJson(`(() => JSON.stringify({ path: location.pathname, search: location.search }))()`);
check(
  "「精读打开」跳到阅读器并带上 document",
  d.path === "/reader" && /document=/.test(d.search ?? ""),
  `${beforePath.path} → ${d.path}${(d.search ?? "").slice(0, 40)}`,
);

/* ---------------- ⑧ 贴右下角时翻转，仍在视口内 ---------------- */
await gotoLibrary();
const corner = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".face-body .el-table__row")];
  const row = rows[rows.length - 1];
  if (!row) return JSON.stringify({ ok: false });
  // 故意贴到视口右下角：必须靠翻转才能完整显示
  row.dispatchEvent(new MouseEvent("contextmenu", {
    bubbles: true, cancelable: true,
    clientX: window.innerWidth - 4, clientY: window.innerHeight - 4, button: 2,
  }));
  return JSON.stringify({ ok: true });
})()`);
await sleep(600);
d = await evalJson(`(() => {
  const menu = document.querySelector(".ctx-menu");
  if (!menu) return JSON.stringify({ open: false });
  const rect = menu.getBoundingClientRect();
  return JSON.stringify({
    open: true,
    insideRight: rect.right <= window.innerWidth + 0.5,
    insideBottom: rect.bottom <= window.innerHeight + 0.5,
    left: Math.round(rect.left),
    top: Math.round(rect.top),
  });
})()`);
check("右下角右键：菜单翻转到视口内", d.open === true && d.insideRight === true && d.insideBottom === true, `left=${d.left} top=${d.top}`);

/* ---------------- ⑨ 点菜单外关闭 ---------------- */
await evalJson(`(() => {
  document.querySelector(".axis-rail")?.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
  return "outside";
})()`);
await sleep(500);
d = await evalJson(`(() => JSON.stringify({ open: Boolean(document.querySelector(".ctx-menu")) }))()`);
check("点菜单外关闭", d.open === false);

/* ---------------- ⑩ 行内「⋯」与右键动作完全对齐 ---------------- */
//
// 这条是「做了但接不上」的机械防线：右键菜单容易做成唯一入口，
// 而不会右键的用户（触控板轻点、触屏、纯键盘）就永远拿不到「复制引文」。
// 断言写成**逐个比对动作名**，而不是「有 3 个以上」——
// 后者在少一个动作时仍然通过。
await evalJson(`(() => {
  document.querySelector(".row-more")?.click();
  return "opened";
})()`);
await sleep(900);
d = await evalJson(`(() => {
  // 只取**当前可见**的那个下拉（每行都渲染了菜单，直接 query 会拿到全部 6 组）
  const visible = [...document.querySelectorAll(".el-dropdown-menu")].find(
    (el) => el.getBoundingClientRect().height > 0 && el.offsetParent !== null,
  );
  const items = visible
    ? [...visible.querySelectorAll(".el-dropdown-menu__item")].map((e) => e.textContent.trim())
    : [];
  return JSON.stringify({ items });
})()`);

const CONTEXT_ACTIONS = ["精读打开", "加入引用池", "复制引文", "加标签", "删除"];
const missingInDropdown = CONTEXT_ACTIONS.filter((label) => !(d.items ?? []).includes(label));
check(
  "行内「⋯」包含右键的全部 5 个动作（右键不是唯一入口）",
  missingInDropdown.length === 0,
  missingInDropdown.length ? `缺 ${missingInDropdown.join("/")}` : `实际 ${(d.items ?? []).join("/")}`,
);

/* ---------------- ⑪ 别人的文献：删除必须禁用 ---------------- */
//
// 列表里混着团队可见 / 公开的他人文献。那种文献**不能改也不能删**，
// 菜单项必须置灰 —— 让它可点、点了报 403，用户只会以为系统坏了。
// 这条依赖验收前把某条 public 文献的 owner 改成别人（见执行前的准备步骤）。
const readOnly = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".face-body .el-table__row")];
  // 「组内共管 / 仅作者可见」是别人文献的可见范围文案（resolveDocumentScope）
  const row = rows.find((r) => /组内共管|仅作者可见/.test(r.innerText));
  if (!row) return JSON.stringify({ found: false });
  const rect = row.getBoundingClientRect();
  row.dispatchEvent(new MouseEvent("contextmenu", {
    bubbles: true, cancelable: true,
    clientX: Math.round(rect.left + 220), clientY: Math.round(rect.top + rect.height / 2), button: 2,
  }));
  return JSON.stringify({ found: true, scope: row.innerText.match(/组内共管|仅作者可见/)[0] });
})()`);
if (readOnly.found === true) {
  await sleep(600);
  d = await evalJson(`(() => {
    const items = [...document.querySelectorAll(".ctx-menu__item")];
    const del = items.find((e) => e.textContent.trim() === "删除");
    const copy = items.find((e) => e.textContent.trim() === "复制引文");
    return JSON.stringify({
      delDisabled: del ? del.disabled === true : null,
      delClass: del ? del.className : "",
      delTitle: del ? del.title : "",
      // 只读不等于全禁：复制引文、精读打开对别人的文献同样该可用
      copyDisabled: copy ? copy.disabled : null,
    });
  })()`);
  check("别人的文献：删除项禁用", d.delDisabled === true && /is-disabled/.test(d.delClass ?? ""), d.delTitle ?? "");
  check("别人的文献：复制引文仍可用（只读≠全禁）", d.copyDisabled === false);
  await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
  await sleep(300);
} else {
  check("找到一条别人共享的文献（只读态可验）", false, "库里没有 team/public 且非本人的文献");
}

/* ---------------- 汇总 ---------------- */
const failed = results.filter((r) => !r.ok);
console.log("\n" + "-".repeat(56));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);
if (failed.length) for (const f of failed) console.log("  ✗", f.name);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
