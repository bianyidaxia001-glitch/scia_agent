import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/", 4600);
  await b.evaluate(`document.querySelector('.layout__user-trigger')?.dispatchEvent(new MouseEvent('click',{bubbles:true}))`);
  await sleep(900);
  await b.evaluate(`[...document.querySelectorAll('.el-dropdown-menu__item')].find(e=>e.textContent.trim()==='全部页面')?.click()`);
  await sleep(1100);
  const r = await b.evaluate(`(() => {
    const dlg = document.querySelector('.el-dialog');
    if (!dlg) return { open: false };
    const groups = [...dlg.querySelectorAll('.allpages__group')].map((g) => ({
      label: g.querySelector('.allpages__group-label')?.textContent?.trim(),
      items: [...g.querySelectorAll('.allpages__item')].map((e) => e.textContent.trim()),
    }));
    return { open: true, groups, foot: dlg.querySelector('.allpages__foot')?.textContent?.trim() };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
