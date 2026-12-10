/** 裁剪并放大分页器区域，用于确认是否真的被裁切。 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";
import { writeFileSync } from "node:fs";

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(await tokenFor("admin"));
  await b.goto("http://127.0.0.1:8000/domain", 4500);
  const box = await b.evaluate(`(async () => {
    const row = document.querySelector('.pager-row');
    row.scrollIntoView({ block: 'center' });
    await new Promise(r => setTimeout(r, 600));
    const card = row.closest('.page-card');
    const cr = card.getBoundingClientRect();
    const rr = row.getBoundingClientRect();
    return { x: Math.round(cr.left), y: Math.round(rr.top - 30),
             width: Math.round(cr.width), height: Math.round(rr.height + 60),
             scale: 2 };
  })()`);
  console.log("裁剪区域:", JSON.stringify(box));
  const shot = await b.cdp("Page.captureScreenshot", { format: "png", clip: { ...box, scale: 2 } });
  writeFileSync("_工作区/_pager_zoom.png", Buffer.from(shot.data, "base64"));
  console.log("已存 _工作区/_pager_zoom.png");
} finally { await b.close(); }
