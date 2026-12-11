/** 原型预览截图：四个工作台 + 三选一。 */
import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
const URL = "file:///C:/Users/Huajixia-Li/Desktop/%E7%A7%91%E7%A0%94%E8%BE%85%E5%8A%A9agent/_%E5%B7%A5%E4%BD%9C%E5%8C%BA/_preview/index.html";
try {
  await b.goto(URL, 1800);
  await b.screenshot("./_工作区/_shots/preview-home.png");

  // 材料 · 列表
  await b.evaluate(`document.querySelector('.nav__item[data-wb="material"]').click()`);
  await sleep(600);
  await b.screenshot("./_工作区/_shots/preview-material-list.png");

  // 材料 · 阅读
  await b.evaluate(`document.querySelector('.tab[data-view="read"]').click()`);
  await sleep(500);
  await b.screenshot("./_工作区/_shots/preview-material-read.png");

  // 材料 · 提问
  await b.evaluate(`document.querySelector('.tab[data-view="ask"]').click()`);
  await sleep(500);
  await b.screenshot("./_工作区/_shots/preview-material-ask.png");

  // 工作台底部的内嵌引导卡
  await b.evaluate(`document.querySelector('.nav__item[data-wb="home"]').click()`);
  await sleep(600);
  await b.screenshot("./_工作区/_shots/preview-home-guide.png");
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
