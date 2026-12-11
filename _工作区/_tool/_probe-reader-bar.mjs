import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/material?view=read", 5600);
  const r = await b.evaluate(`(() => {
    const bar = document.querySelector('.page-shell__embedded-bar');
    return {
      hasBar: !!bar,
      barContent: bar ? bar.textContent.replace(/\\s+/g,' ').trim().slice(0,60) : null,
      hasModeSwitch: !!document.querySelector('.el-radio-group'),
      h1Count: document.querySelectorAll('.layout__main h1').length,
    };
  })()`);
  console.log("阅读视图:", JSON.stringify(r));
  await b.close();
} catch (e) { await b.close(); throw e; }
