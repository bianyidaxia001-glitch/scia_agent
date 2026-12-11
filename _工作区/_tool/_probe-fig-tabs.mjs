import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/figures", 5600);
  const r = await b.evaluate(`(() => {
    // 找任何"像页签"的东西：role=tab、含 tab 的类名、或水平排列的按钮组
    const tabs = [...document.querySelectorAll('[role="tab"], .el-tabs__item, [class*="tab"] button, [class*="seg"] button')]
      .map((el) => ({ tag: el.tagName, cls: (el.className||'').toString().slice(0,40), text: el.textContent.trim().slice(0,20) }))
      .filter((x) => x.text && x.text.length < 20);
    return { tabs: tabs.slice(0, 12), count: tabs.length };
  })()`);
  console.log("绘图页的分栏控件:", JSON.stringify(r, null, 2));
  // 看 ?tab=schematic 进来后有什么不同
  await b.goto("http://127.0.0.1:8000/figures?tab=schematic", 5600);
  const r2 = await b.evaluate(`(() => {
    const active = [...document.querySelectorAll('[role="tab"][aria-selected="true"], .is-active')]
      .map((el) => el.textContent.trim().slice(0, 16)).filter(Boolean);
    return { active, title: document.querySelector('.layout__main h1')?.textContent?.trim() };
  })()`);
  console.log("?tab=schematic:", JSON.stringify(r2));
  await b.close();
} catch (e) { await b.close(); throw e; }
