import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.cdp("Page.addScriptToEvaluateOnNewDocument", {
    source: `localStorage.setItem("scia_skin", "paper");`,
  });
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/domain", 6000);
  const r = await b.evaluate(`(() => {
    const el = document.querySelector('.el-pagination__goto');
    if (!el) return { ok: false };
    // 列出所有命中这个元素的规则
    const hits = [];
    for (const sheet of document.styleSheets) {
      let rules;
      try { rules = sheet.cssRules; } catch { continue; }
      for (const rule of rules) {
        if (!rule.selectorText) continue;
        try {
          if (el.matches(rule.selectorText) && /font-size/.test(rule.cssText)) {
            hits.push({ sel: rule.selectorText, fs: rule.style.fontSize, href: (sheet.href || 'inline').split('/').pop() });
          }
        } catch { /* 无效选择器 */ }
      }
    }
    return {
      ok: true,
      computed: getComputedStyle(el).fontSize,
      parentCls: el.closest('.el-pagination')?.className,
      hits,
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
