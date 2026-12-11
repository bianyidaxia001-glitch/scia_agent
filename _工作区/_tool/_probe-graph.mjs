import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/graph", 5800);
  const r = await b.evaluate(`(() => {
    const empty = document.querySelector('.empty-state');
    const btns = [...document.querySelectorAll('button, .el-button')].map(e => ({
      t: (e.textContent||'').trim().slice(0,16),
      primary: /el-button--primary/.test(e.className) || /--primary/.test(e.className),
    })).filter(x => x.t);
    return {
      emptyText: empty ? empty.textContent.replace(/\\s+/g,' ').trim().slice(0,80) : null,
      buttons: btns.slice(0, 10),
      primaryCount: btns.filter(x => x.primary).length,
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
