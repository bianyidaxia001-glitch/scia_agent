/** 验证假设：verify:style-dom 在 blue 皮肤下必然红、在 paper 皮肤下应绿。 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.cdp("Page.addScriptToEvaluateOnNewDocument", {
    source: `localStorage.setItem("scia_access_token", ${JSON.stringify(TOKEN)});
             localStorage.setItem("scia_skin", "paper");`,
  });
  await b.goto("http://127.0.0.1:8000/library", 5400);
  const r = await b.evaluate(`(() => ({
    skin: document.documentElement.getAttribute('data-skin'),
    ink900: getComputedStyle(document.documentElement).getPropertyValue('--ink-900').trim(),
    seal: getComputedStyle(document.documentElement).getPropertyValue('--seal').trim(),
    bodyBg: getComputedStyle(document.body).backgroundColor,
  }))()`);
  console.log("paper 皮肤:", JSON.stringify(r));
  await b.close();
} catch (e) { await b.close(); throw e; }
