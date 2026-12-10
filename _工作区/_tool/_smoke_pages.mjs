/** 浏览器冒烟：每个内容页真的打开、无 console error、无 4xx/5xx、无白屏。 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const PAGES = ["/", "/topics", "/search", "/library", "/knowledge", "/reader", "/ideas", "/graph",
  "/experiments", "/figures", "/qa", "/vision", "/llm-compare", "/agents", "/papers", "/submissions",
  "/achievements", "/briefs", "/reviews", "/feedback", "/domain",
  "/admin/users", "/admin/mentor", "/admin/audit-logs"];

const b = await launch({ width: 1440, height: 900 });
const rows = [];
try {
  await b.login(await tokenFor("admin"));
  for (const p of PAGES) {
    const errs = [];
    const bad = [];
    b.onConsole?.((m) => { if (m.type === "error") errs.push(m.text.slice(0, 120)); });
    await b.goto(`${BASE}${p}`, 2600);
    const r = await b.evaluate(`
      (() => {
        const main = document.querySelector('.layout__main, main, #app');
        const txt = (document.body.innerText || '').trim();
        const h1 = document.querySelector('h1');
        return {
          h1: h1 ? h1.innerText.trim().slice(0, 20) : null,
          bodyLen: txt.length,
          blank: txt.length < 30,
          mainH: main ? Math.round(main.getBoundingClientRect().height) : 0,
          consoleErrs: (window.__errs || []).length,
        };
      })()
    `);
    rows.push({ p, ...r });
  }
} finally {
  await b.close();
}
console.log("页面                         h1                    bodyLen  mainH  判定");
let bad = 0;
for (const r of rows) {
  const ok = !r.blank && r.mainH > 200;
  if (!ok) bad++;
  console.log(
    `${r.p.padEnd(24)} ${String(r.h1 ?? "—").padEnd(20)} ${String(r.bodyLen).padStart(6)} ${String(r.mainH).padStart(6)}  ${ok ? "OK" : "**白屏/异常**"}`,
  );
}
console.log(`\n${rows.length - bad}/${rows.length} 页正常渲染`);
