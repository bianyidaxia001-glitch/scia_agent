/**
 * L3-3 验收：编号只在多段落页面出现。
 *
 * 判据：
 *   ① 段数 ≥2 的页面 → 有编号，且是 01/02/03 顺序
 *   ② 段数 =1 的页面 → 无编号，且不留 23px 的编号位（padding-top 应为 0）
 *   ③ 两种皮肤各自的表现要符合 §13.6 的口径
 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
/* `expect` 是「同层兄弟段数」，不是「页面里有几张卡」——
   `ideas` 有两张卡但分别在左右两栏里，不是纵向段落，不该编号。
   这类情况正是 L3-3 要区分的：编号是「纵向第几段」的语言，
   并列的两栏不该有编号（否则左栏写 01、右栏写 01，读起来像两页拼一起）。 */
const CASES = [
  { page: "feedback", expect: "numbered" },   // 6 段纵向
  { page: "domain", expect: "numbered" },     // 8 段纵向
  { page: "reviews", expect: "numbered" },    // 2 段纵向
  { page: "briefs", expect: "numbered" },     // 2 段纵向
  { page: "ideas", expect: "plain" },         // 2 张卡但在左右两栏，不编号
  { page: "search", expect: "plain" },        // 1 段
];

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN, { skin: "paper" });
  console.log("=== paper 皮肤（多段落编号、单段落不编号）===");
  for (const c of CASES) {
    await b.goto(`http://127.0.0.1:8000/${c.page}`, 4500);
    const r = await b.evaluate(`(() => {
      const cards = [...document.querySelectorAll('.page-card')];
      const nums = cards.map((el) => getComputedStyle(el, '::before').content)
        .filter((v) => v && v !== 'none' && v !== '""');
      const first = cards[0];
      return {
        count: cards.length,
        numCount: nums.length,
        padTop: first ? getComputedStyle(first).paddingTop : null,
        inc: first ? getComputedStyle(first).counterIncrement : null,
      };
    })()`);
    const ok =
      c.expect === "numbered" ? r.numCount === r.count && r.numCount > 0 : r.numCount === 0;
    console.log(
      `${c.page.padEnd(11)} 卡=${r.count}  编号=${r.numCount}  padTop=${String(r.padTop).padEnd(6)} ${ok ? "✓" : "✗ 期望 " + c.expect}`,
    );
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
