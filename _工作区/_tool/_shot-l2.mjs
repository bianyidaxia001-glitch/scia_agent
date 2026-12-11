import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/material", 5800);
  await b.screenshot("./_工作区/_shots/l2-material-list.png");
  await b.goto("http://127.0.0.1:8000/material?view=ask", 5800);
  await b.screenshot("./_工作区/_shots/l2-material-ask.png");
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
