/** 数各页实际渲染的 page-card 数量，以及是否显示了编号。 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
const PAGES = ["library","search","reviews","ideas","papers","experiments","achievements",
               "briefs","topics","submissions","figures","qa","agents","knowledge","domain",
               "graph","vision","reader","notes","feedback"];

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  console.log("页面".padEnd(15) + "区块数".padEnd(9) + "首块编号");
  console.log("-".repeat(40));
  for (const page of PAGES) {
    await b.goto(`http://127.0.0.1:8000/${page}`, 4200);
    const r = await b.evaluate(`(() => {
      const cards = [...document.querySelectorAll('.el-card.page-card')];
      const first = cards[0];
      // ::before 的 content 用 getComputedStyle 读
      const num = first ? getComputedStyle(first, '::before').content : null;
      return { count: cards.length, num: num === 'none' ? null : num };
    })()`);
    console.log(page.padEnd(15) + String(r.count).padEnd(9) + String(r.num));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
