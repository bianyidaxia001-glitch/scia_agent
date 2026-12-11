/** 编号到底还在不在？看 counter 的实际值与任何 01/02 文本。 */
import { launch } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  for (const page of ["library", "reviews", "feedback", "domain"]) {
    await b.goto(`http://127.0.0.1:8000/${page}`, 4600);
    const r = await b.evaluate(`(() => {
      // 找所有带 ::before 编号的元素
      const all = [...document.querySelectorAll('.layout__main *')];
      const withNum = [];
      for (const el of all) {
        const c = getComputedStyle(el, '::before').content;
        if (c && c !== 'none' && c !== '""' && /^"?\\d+/.test(c)) {
          withNum.push({
            cls: (el.className || '').toString().slice(0, 40),
            content: c,
            text: (el.textContent || '').trim().slice(0, 16),
          });
        }
      }
      // 也找直接的 01/02 文本节点
      const nums = [...document.querySelectorAll('.layout__main *')]
        .filter((el) => el.children.length === 0 && /^0\\d$/.test((el.textContent || '').trim()))
        .map((el) => ({ cls: (el.className||'').toString().slice(0,30), t: el.textContent.trim() }));
      return { withNum: withNum.slice(0, 6), numCount: withNum.length, numTexts: nums.slice(0, 6) };
    })()`);
    console.log(page, '->', JSON.stringify(r));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
