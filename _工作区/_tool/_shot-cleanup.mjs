import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  for (const [p, n] of [["/ideate","after-ideate"],["/feedback","after-feedback"],["/material","after-material"],["/library","after-library"]]) {
    await b.goto(`http://127.0.0.1:8000${p}`, 5600);
    await b.screenshot(`./_工作区/_shots/${n}.png`);
  }
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
