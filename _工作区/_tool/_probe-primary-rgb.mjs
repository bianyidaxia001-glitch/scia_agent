import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2], { skin: "paper" });
  for (const [p, sel] of [["qa", ".qa-btn--primary"], ["reader", ".seg__btn--primary"]]) {
    await b.goto(`http://127.0.0.1:8000/${p}`, 5600);
    const r = await b.evaluate(`(() => {
      const el = document.querySelector('${sel}');
      if (!el) return { found: false };
      const cs = getComputedStyle(el);
      return { found: true, bg: cs.backgroundColor, color: cs.color, tag: el.tagName };
    })()`);
    console.log(p, "→", JSON.stringify(r));
  }
  // 顺带读 CSS 变量
  const v = await b.evaluate(`(() => {
    const cs = getComputedStyle(document.documentElement);
    return { primary: cs.getPropertyValue('--scia-primary').trim(), skin: document.documentElement.dataset.skin };
  })()`);
  console.log("变量:", JSON.stringify(v));
  await b.close();
} catch (e) { await b.close(); throw e; }
