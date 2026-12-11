/** 逐个宽度量工具条溢出，找「从哪个宽度开始不够用」。 */
import { launch, sleep } from "./_tool/_browser.mjs";
const TOKEN = process.argv[2];
for (const w of [1024, 1180, 1280, 1366, 1440, 1600]) {
  const b = await launch({ width: w, height: 800 });
  try {
    await b.login(TOKEN);
    await b.goto("http://127.0.0.1:8000/library", 4600);
    const r = await b.evaluate(`(() => {
      const bar = document.querySelector('.face-bar');
      if (!bar) return null;
      return { over: bar.scrollWidth - bar.clientWidth, cw: bar.clientWidth };
    })()`);
    console.log(w, '->', JSON.stringify(r));
    await b.close();
  } catch (e) { await b.close(); throw e; }
}
