import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/verify", 5800);
  await b.screenshot("./_工作区/_shots/l2-verify-exp.png");
  await b.goto("http://127.0.0.1:8000/verify?view=figure", 5800);
  await b.screenshot("./_工作区/_shots/l2-verify-fig.png");
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
