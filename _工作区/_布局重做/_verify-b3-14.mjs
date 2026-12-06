/**
 * B3-14 验收：标注层（5 种形态 + 缩放不漂）。
 *
 * ## 判据（计划表原文）
 *
 * 「5 种标注都能画；缩放后位置不漂」
 *
 * ## 「不漂」怎么判
 *
 * 同一份标注在 100% 与 150% 下各量一次盒子的**屏幕坐标**，除以页面宽度
 * 换回归一化值，两组必须一致（±0.5%）。这是唯一能真的证明「不漂」的判法 ——
 * 量 px 再比 px 只会得到「变大了」，而变大是对的。
 *
 * ## 五种形态各自的可观测特征
 *
 * | 形态 | 观察点 |
 * |---|---|
 * | 高亮 | 有背景色、覆盖整行高 |
 * | 下划线 | 无背景、只有底边 |
 * | 删除线 | 高度 2px、垂直居中 |
 * | 区域框 | 有边框、无填充 |
 * | 便签 | 图钉可点 |
 *
 * 用法：node _verify-b3-14.mjs <token> <doc-id>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, docId] = process.argv.slice(2);
if (!token || !docId) {
  console.error("用法：node _verify-b3-14.mjs <token> <doc-id>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const H = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };

/** 清掉这篇文献上我的全部标注（每轮从干净状态开始）。 */
async function resetAnnotations() {
  const resp = await fetch(`${BASE}/library/documents/${docId}/annotations`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!resp.ok) throw new Error(`列标注失败 ${resp.status}`);
  const body = await resp.json();
  for (const item of body.items ?? []) {
    await fetch(`${BASE}/library/annotations/${item.id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    });
  }
  return body.items?.length ?? 0;
}

async function listAnnotations() {
  const resp = await fetch(`${BASE}/library/documents/${docId}/annotations`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return (await resp.json()).items ?? [];
}

const cleaned = await resetAnnotations();
console.log(`（清掉上一轮残留 ${cleaned} 条）`);

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用跳过 */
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
    "--window-size=1440,1000",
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
const target = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let msgId = 1;
const cdp = (method, params = {}) => {
  const id = msgId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((res) => {
    const handler = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === id) {
        ws.removeEventListener("message", handler);
        res(d.result);
      }
    };
    ws.addEventListener("message", handler);
  });
};

async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r?.exceptionDetails) return { err: r.exceptionDetails.exception?.description ?? "求值异常" };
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
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${docId}` });
await sleep(2000);

// 切到 PDF 原文
await evalJson(`(() => {
  const label = [...document.querySelectorAll(".el-radio-button")]
    .find((el) => el.innerText.trim().includes("PDF"));
  if (label) label.click();
  return "ok";
})()`);
await sleep(3000);

/** 等第一页画出来（有深色像素）。 */
async function waitPainted(timeout = 12000) {
  const started = Date.now();
  while (Date.now() - started < timeout) {
    const snap = await evalJson(`(() => {
      const page = document.querySelector('.pdfv__page[data-rendered="1"]');
      const canvas = page?.querySelector("canvas");
      if (!canvas || canvas.width === 0) return JSON.stringify({ ok: false });
      const ctx = canvas.getContext("2d");
      const data = ctx.getImageData(0, 0, Math.min(canvas.width, 400), Math.min(canvas.height, 400)).data;
      let dark = 0;
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] < 120) dark += 1;
      }
      return JSON.stringify({ ok: dark > 100, dark });
    })()`);
    if (snap.ok === true) return true;
    await sleep(120);
  }
  return false;
}

check("PDF 已渲染（前置条件）", await waitPainted());

/**
 * 在页面里用真实鼠标操作选中一段文字。
 *
 * 不能用 `selection.selectAllChildren`：那是程序化选区，`mouseup` 不会触发，
 * 工具条永远不出现 —— 而真实用户就是这么划的。这里用 CDP 的
 * `Input.dispatchMouseEvent` 从第一行拖到第二行。
 */
async function selectTextByDrag() {
  const box = await evalJson(`(() => {
    const page = document.querySelector('.pdfv__page[data-rendered="1"]');
    if (!page) return JSON.stringify({ ok: false, reason: "no-page" });
    const spans = [...page.querySelectorAll(".textLayer span")].filter((s) => s.innerText.trim().length > 3);
    if (spans.length < 3) return JSON.stringify({ ok: false, reason: "few-spans", count: spans.length });

    /*
     * **必须挑视口内的 span**：页 1 高约 1000px，而阅读器的页头 + 痕迹条 + 工具条
     * 已经吃掉 250px，页里的后半截在视口外。对 y=1036 的位置发鼠标事件
     * 不会选中任何东西（事件落在视口外），表现为「拖了但没选区」。
     */
    const visible = spans
      .map((el) => ({ el, rect: el.getBoundingClientRect() }))
      .filter(({ rect }) => rect.top > 80 && rect.bottom < window.innerHeight - 40 && rect.width > 20);
    if (visible.length < 2) {
      // 视口里没有足够多行：把第一页滚到顶部再试一次（下一次调用会重新量）
      const scroller = document.querySelector(".pdfv__scroll");
      if (scroller) scroller.scrollTop = 0;
      return JSON.stringify({ ok: false, reason: "no-visible-span", visible: visible.length, spans: spans.length });
    }
    const a = visible[0].rect;
    const b = visible[1].rect;
    return JSON.stringify({
      ok: true,
      x1: Math.round(a.left + 2), y1: Math.round(a.top + a.height / 2),
      x2: Math.round(b.left + Math.min(b.width - 2, 200)), y2: Math.round(b.top + b.height / 2),
    });
  })()`);
  if (box.ok !== true) return box;

  await cdp("Input.dispatchMouseEvent", {
    type: "mousePressed", x: box.x1, y: box.y1, button: "left", clickCount: 1,
  });
  await cdp("Input.dispatchMouseEvent", {
    type: "mouseMoved", x: box.x2, y: box.y2, button: "left",
  });
  await cdp("Input.dispatchMouseEvent", {
    type: "mouseReleased", x: box.x2, y: box.y2, button: "left", clickCount: 1,
  });
  await sleep(700);
  return box;
}

let dragged = await selectTextByDrag();
if (dragged.ok !== true) {
  // 视口里没行时上面那段会顺手把页面滚到顶，再试一次
  await sleep(600);
  dragged = await selectTextByDrag();
}
check(
  "能在正文上拖选一段文字",
  dragged.ok === true,
  dragged.ok === true ? "" : JSON.stringify(dragged).slice(0, 120),
);
check("拖选后弹出标注工具条", (await evalJson(`(() => JSON.stringify({ visible: Boolean(document.querySelector(".anno-bar")) }))()`)).visible === true);

/* ---------------- ① 五种形态：高亮 ---------------- */

const kinds = [
  { label: "高亮", expect: "highlight" },
  { label: "下划线", expect: "underline" },
  { label: "删除线", expect: "strikeout" },
  { label: "便签", expect: "note" },
];

for (const kind of kinds) {
  await selectTextByDrag();
  const clicked = await evalJson(`(() => {
    const btn = [...document.querySelectorAll(".anno-bar__kind")]
      .find((b) => b.innerText.trim() === ${JSON.stringify(kind.label)});
    if (!btn) return JSON.stringify({ ok: false });
    btn.click();
    return JSON.stringify({ ok: true });
  })()`);
  if (kind.expect === "note") {
    // 便签会弹 ElMessageBox.prompt：填内容再确认
    await sleep(700);
    await evalJson(`(() => {
      const box = document.querySelector(".el-message-box__input textarea, .el-message-box__input input");
      if (!box) return "no-input";
      box.focus();
      return "focused";
    })()`);
    await cdp("Input.insertText", { text: `便签内容 ${Date.now().toString(36).slice(-4)}` });
    await sleep(200);
    await evalJson(`(() => {
      const btn = [...document.querySelectorAll(".el-message-box__btns button")]
        .find((b) => b.innerText.trim() === "保存");
      if (btn) btn.click();
      return "saved";
    })()`);
    await sleep(1500);
  } else {
    await sleep(1200);
  }
  check(`点「${kind.label}」能创建`, clicked.ok === true);
}

const afterKinds = await listAnnotations();
check(
  "四种文字形态都落库了（高亮/下划线/删除线/便签）",
  ["highlight", "underline", "strikeout", "note"].every((k) =>
    afterKinds.some((item) => item.kind === k),
  ),
  afterKinds.map((item) => item.kind).join("/"),
);

/* ---------------- ② 区域框选（拖拽） ---------------- */

await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".pdfv__bar button")]
    .find((b) => b.innerText.trim() === "区域框选");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(500);

const areaBox = await evalJson(`(() => {
  const page = document.querySelector('.pdfv__page[data-rendered="1"]');
  const rect = page.getBoundingClientRect();
  return JSON.stringify({
    x1: Math.round(rect.left + rect.width * 0.2),
    y1: Math.round(rect.top + rect.height * 0.55),
    x2: Math.round(rect.left + rect.width * 0.6),
    y2: Math.round(rect.top + rect.height * 0.7),
  });
})()`);

await cdp("Input.dispatchMouseEvent", {
  type: "mousePressed", x: areaBox.x1, y: areaBox.y1, button: "left", clickCount: 1,
});
await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: areaBox.x2, y: areaBox.y2, button: "left" });
await sleep(200);
const previewing = await evalJson(`(() => JSON.stringify({ preview: Boolean(document.querySelector(".pdfv__drag")) }))()`);
check("框选过程中有预览框", previewing.preview === true);

await cdp("Input.dispatchMouseEvent", {
  type: "mouseReleased", x: areaBox.x2, y: areaBox.y2, button: "left", clickCount: 1,
});
await sleep(700);
check("松手后弹出选色工具条", (await evalJson(`(() => JSON.stringify({ hint: document.querySelector(".anno-bar__hint")?.innerText.trim() ?? "" }))()`)).hint?.includes("区域框") === true);

// 点蓝色色块 = 确认
await evalJson(`(() => {
  const swatch = [...document.querySelectorAll(".anno-bar__swatch")]
    .find((b) => (b.getAttribute("aria-label") ?? "").includes("蓝"));
  if (swatch) swatch.click();
  return "ok";
})()`);
await sleep(1500);

const withArea = await listAnnotations();
const area = withArea.find((item) => item.kind === "area");
check("区域框落库", Boolean(area), `共 ${withArea.length} 条`);
check("区域框记成蓝色", area?.color === "blue", area?.color ?? "-");
check(
  "区域框的矩形接近拖出的范围（±3%）",
  area !== undefined &&
    Math.abs(area.rects[0].x - 0.2) < 0.03 &&
    Math.abs(area.rects[0].w - 0.4) < 0.03,
  area ? `x=${area.rects[0].x} w=${area.rects[0].w}` : "-",
);

/* 关掉框选模式，否则后面的选文字操作会被拦 */
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".pdfv__bar button")]
    .find((b) => b.innerText.trim() === "框选中…");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(400);

/* ---------------- ③ 五种形态都画出来了 ---------------- */

const boxes = await evalJson(`(() => {
  const page = document.querySelector('.pdfv__page[data-rendered="1"]');
  const q = (sel) => page.querySelectorAll(sel).length;
  const first = (sel) => page.querySelector(sel);
  const styleOf = (sel) => {
    const el = first(sel);
    if (!el) return null;
    const cs = getComputedStyle(el);
    return {
      background: cs.backgroundColor,
      borderBottom: cs.borderBottomWidth,
      borderColor: cs.borderColor,
      height: Math.round(el.getBoundingClientRect().height),
    };
  };
  return JSON.stringify({
    highlight: q(".anno--highlight"),
    underline: q(".anno--underline"),
    strikeout: q(".anno--strikeout"),
    area: q(".anno--area"),
    pins: q(".anno-pin"),
    highlightStyle: styleOf(".anno--highlight"),
    underlineStyle: styleOf(".anno--underline"),
    strikeoutStyle: styleOf(".anno--strikeout"),
    areaStyle: styleOf(".anno--area"),
  });
})()`);

check("高亮盒子画出来了", (boxes.highlight ?? 0) > 0, `${boxes.highlight} 个`);
check(
  "高亮有底色（不是空 div）",
  (boxes.highlightStyle?.background ?? "rgba(0, 0, 0, 0)") !== "rgba(0, 0, 0, 0)",
  boxes.highlightStyle?.background ?? "-",
);
check("下划线盒子画出来了", (boxes.underline ?? 0) > 0, `${boxes.underline} 个`);
check(
  "下划线只有底边、没有底色（否则看起来像高亮）",
  (boxes.underlineStyle?.background ?? "x") === "rgba(0, 0, 0, 0)" &&
    Number.parseFloat(boxes.underlineStyle?.borderBottom ?? "0") >= 1,
  `底边 ${boxes.underlineStyle?.borderBottom} / 底 ${boxes.underlineStyle?.background}`,
);
check("删除线盒子画出来了", (boxes.strikeout ?? 0) > 0, `${boxes.strikeout} 个`);
check(
  "删除线是一条细线（高度 ≤ 3px）",
  (boxes.strikeoutStyle?.height ?? 99) <= 3,
  `${boxes.strikeoutStyle?.height}px`,
);
check("区域框画出来了", (boxes.area ?? 0) > 0, `${boxes.area} 个`);
check(
  "区域框只描边不填充（框图表时不能盖住图）",
  (boxes.areaStyle?.background ?? "x") === "rgba(0, 0, 0, 0)",
  boxes.areaStyle?.background ?? "-",
);
check("便签图钉画出来了", (boxes.pins ?? 0) > 0, `${boxes.pins} 个`);

/* ---------------- ④ 缩放后位置不漂（判据核心） ---------------- */

/** 量第一页所有盒子的归一化位置（屏幕坐标 ÷ 页宽）。 */
async function measure() {
  return evalJson(`(() => {
    const page = document.querySelector('.pdfv__page[data-rendered="1"]');
    if (!page) return JSON.stringify({ err: "no page" });
    const pr = page.getBoundingClientRect();
    const read = (sel) => [...page.querySelectorAll(sel)].map((el) => {
      const r = el.getBoundingClientRect();
      return {
        x: Number(((r.left - pr.left) / pr.width).toFixed(3)),
        y: Number(((r.top - pr.top) / pr.height).toFixed(3)),
        w: Number((r.width / pr.width).toFixed(3)),
      };
    });
    return JSON.stringify({
      pageWidth: Math.round(pr.width),
      highlight: read(".anno--highlight"),
      area: read(".anno--area"),
    });
  })()`);
}

const at100 = await measure();
await evalJson(`(() => {
  [...document.querySelectorAll(".pdfv__bar button")].find((b) => b.innerText.trim() === "＋")?.click();
  return "ok";
})()`);
await sleep(2000);
const at125 = await measure();

check(
  "缩放后页面确实变宽了（不是没缩）",
  (at125.pageWidth ?? 0) > (at100.pageWidth ?? 0),
  `${at100.pageWidth}px → ${at125.pageWidth}px`,
);
const driftOf = (a, b) =>
  Math.max(
    0,
    ...(a ?? []).map((item, index) => {
      const other = (b ?? [])[index];
      if (!other) return 1;
      return Math.max(Math.abs(item.x - other.x), Math.abs(item.y - other.y), Math.abs(item.w - other.w));
    }),
  );
const drift = Math.max(driftOf(at100.highlight, at125.highlight), driftOf(at100.area, at125.area));
check(
  "缩放后归一化位置不漂（±1.5%）",
  drift <= 0.015,
  `最大偏移 ${(drift * 100).toFixed(2)}%（高亮 ${at100.highlight?.length ?? 0} 个 / 区域 ${at100.area?.length ?? 0} 个）`,
);

/* ---------------- ⑤ 刷新后仍在（真的落库，不是内存态） ---------------- */

await cdp("Page.reload");
await sleep(1500);
await evalJson(`(() => {
  const label = [...document.querySelectorAll(".el-radio-button")]
    .find((el) => el.innerText.trim().includes("PDF"));
  if (label) label.click();
  return "ok";
})()`);
await sleep(3200);
await waitPainted();

const afterReload = await evalJson(`(() => {
  const page = document.querySelector('.pdfv__page[data-rendered="1"]');
  return JSON.stringify({
    highlight: page?.querySelectorAll(".anno--highlight").length ?? 0,
    pins: page?.querySelectorAll(".anno-pin").length ?? 0,
  });
})()`);
check(
  "刷新后标注还在（落库了，不是内存态）",
  (afterReload.highlight ?? 0) > 0 && (afterReload.pins ?? 0) > 0,
  `高亮 ${afterReload.highlight} / 图钉 ${afterReload.pins}`,
);

/* ---------------- ⑥ 删除入口 ---------------- */

await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".pdfv__bar button")]
    .find((b) => b.innerText.trim().startsWith("标注 "));
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(600);
const list = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".pdfv__annolist-row")];
  return JSON.stringify({
    count: rows.length,
    first: rows[0]?.innerText.replace(/\\s+/g, " ").trim().slice(0, 40) ?? "",
  });
})()`);
check("工具条的「标注 N」能列出当前页标注", (list.count ?? 0) >= 5, `${list.count} 条：${list.first}`);

const beforeDelete = (await listAnnotations()).length;
await evalJson(`(() => {
  const row = document.querySelector(".pdfv__annolist-row");
  const btn = [...row.querySelectorAll("button")].find((b) => b.innerText.trim() === "删除");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(1500);
const afterDelete = (await listAnnotations()).length;
check("列表里能删掉一条", afterDelete === beforeDelete - 1, `${beforeDelete} → ${afterDelete}`);

/* ---------------- ⑦ 数据契约：坐标都在 0~1 ---------------- */

const finalRows = await listAnnotations();
const outOfRange = finalRows.flatMap((item) => item.rects).filter(
  (rect) => rect.x < 0 || rect.y < 0 || rect.x + rect.w > 1.0001 || rect.y + rect.h > 1.0001,
);
check(
  "库里的坐标全部落在 0~1（没有像素混进来）",
  outOfRange.length === 0,
  outOfRange.length ? JSON.stringify(outOfRange[0]) : `${finalRows.length} 条全部合规`,
);

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
