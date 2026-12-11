import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2], { skin: "paper" });
  await b.goto("http://127.0.0.1:8000/search", 4800);
  await b.screenshot("./_工作区/_shots/l3-3-single.png");
  await b.goto("http://127.0.0.1:8000/feedback", 5000);
  await b.screenshot("./_工作区/_shots/l3-3-multi.png");
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
