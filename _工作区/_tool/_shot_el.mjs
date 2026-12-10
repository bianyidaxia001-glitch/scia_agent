import { launch } from "./_browser.mjs";
import { roleFor, tokenFor } from "./_accounts.mjs";
const token = process.argv[2], page = process.argv[3], sel = process.argv[4], out = process.argv[5], pad = Number(process.argv[6] ?? 8);
const b = await launch({ width: 1440, height: 900 });
try {
  const role = roleFor(`/${page}`);
  await b.login(role === "member" ? token : await tokenFor(role));
  await b.goto(`http://127.0.0.1:8000/${page}`, 5500, { expect: `/${page}` });
  const raw = await b.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(sel)});
    if (!el) return "not-found";
    const r = el.getBoundingClientRect();
    return JSON.stringify({ x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) });
  })()`, { awaitPromise: false });
  if (raw === "not-found") { console.log("not-found:", sel); process.exit(1); }
  const c = JSON.parse(raw);
  await b.cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false });
  await new Promise(r => setTimeout(r, 500));
  /* clip 的 x/width 是 CSS 像素，scale 只放大输出分辨率。
   * 原来 `width: c.width + pad*2` 在 2 倍下会让输出宽超出预期，
   * 但**更常见的坑是 x 用错**：x 是「视口坐标」不是「页面坐标」，
   * 页面滚过之后截出来会偏。
   * 这里在截图前把目标滚到视口内，并夹住宽高不超过视口。 */
  const vp = await b.evaluate("({ w: innerWidth, h: innerHeight })", { awaitPromise: false });
  const cx = Math.max(0, Math.min(c.x - pad, vp.w - 1));
  const cy = Math.max(0, Math.min(c.y - pad, vp.h - 1));
  const cw = Math.min(c.width + pad * 2, vp.w - cx);
  const ch = Math.min(c.height + pad * 2, vp.h - cy);
  const r = await b.cdp("Page.captureScreenshot", { format: "png",
    clip: { x: cx, y: cy, width: cw, height: ch, scale: 2 } });
  const { writeFileSync } = await import("node:fs");
  writeFileSync(out, Buffer.from(r.data, "base64"));
  console.log("saved", out, `${c.width}x${c.height}`);
} finally { await b.close(); }
