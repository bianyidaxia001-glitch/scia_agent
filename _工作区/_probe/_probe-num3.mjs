import { launch } from "../_tool/_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/feedback", 5000);
  const r = await b.evaluate(`(() => {
    const card = document.querySelector('.page-card');
    // 逐级查祖先有没有 .layout
    const chain = [];
    let p = card;
    while (p && p !== document.documentElement) {
      chain.push({ tag: p.tagName, cls: (p.className||'').toString().slice(0,40) });
      p = p.parentElement;
    }
    // 用匹配测试
    const tests = {
      'layout .el-card.page-card': card.matches('.layout .el-card.page-card'),
      'body .el-card.page-card': card.matches('body .el-card.page-card'),
      '.el-card.page-card': card.matches('.el-card.page-card'),
    };
    // 找所有含 page-card 的 font-size 11 + position absolute 的规则
    const hits = [];
    for (const sheet of document.styleSheets) {
      let rules; try { rules = sheet.cssRules; } catch { continue; }
      for (const rule of rules) {
        if (!rule.selectorText) continue;
        if (!/page-card/.test(rule.selectorText)) continue;
        if (!/counter-increment/.test(rule.cssText)) continue;
        hits.push({ sel: rule.selectorText.slice(0, 90), ci: rule.style.counterIncrement, href: (sheet.href||'inline').split('/').pop() });
      }
    }
    return { chain: chain.slice(0, 8), tests, hits };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
