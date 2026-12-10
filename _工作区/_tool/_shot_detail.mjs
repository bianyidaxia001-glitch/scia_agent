import { launch } from "./_browser.mjs";
const token = process.argv[2];
const out = process.argv[3] ?? "_工作区/UI皮肤探索/_体检/brief-detail-final.png";
const click = async (b, x, y) => {
  for (const t of ["mouseMoved", "mousePressed", "mouseReleased"])
    await b.cdp("Input.dispatchMouseEvent", { type: t, x, y, button: "left", clickCount: 1 });
};
const b = await launch({ width: 1600, height: 1000 });
try {
  await b.login(token);
  await b.goto("http://127.0.0.1:8000/briefs", 5500, { expect: "/briefs" });
  const p = await b.evaluate(`(() => {
    const tr = [...document.querySelectorAll(".el-table__body tbody tr")].find(r=>r.offsetParent!==null);
    tr.scrollIntoView({block:"center"});
    const r = tr.getBoundingClientRect();
    return JSON.stringify({x: Math.round(r.left+160), y: Math.round(r.top+r.height/2)});
  })()`, { awaitPromise: false });
  const q = JSON.parse(p); await click(b, q.x, q.y); await new Promise(r=>setTimeout(r,2400));
  await b.screenshot(out);
  console.log("saved", out);
} finally { await b.close(); }
