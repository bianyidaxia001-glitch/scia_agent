import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2], { resetOnboard: false });
  await b.goto("http://127.0.0.1:8000/", 2200);
  await b.evaluate(`localStorage.removeItem('scia_onboard_dismissed_v1')`);
  await b.goto("http://127.0.0.1:8000/", 5200);
  await b.screenshot("./_工作区/_shots/l1-hint-collapsed.png");
  await b.evaluate(`document.querySelector('.onboard__more')?.click()`);
  await sleep(800);
  await b.screenshot("./_工作区/_shots/l1-hint-expanded.png");
  console.log("ok");
  await b.evaluate(`localStorage.removeItem('scia_onboard_dismissed_v1')`);
  await b.close();
} catch (e) { await b.close(); throw e; }
