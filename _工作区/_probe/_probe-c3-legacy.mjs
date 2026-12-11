/**
 * 老分类（没有 has_file / year_from）点开必须正常。
 *
 * ## 为什么单独验
 *
 * 若把 `has_file` 的缺失读成 `false`（假值），点开老分类会变成
 * 「只看仅摘要」—— 一条文献都看不到，且**没有任何报错**。
 * 用户会以为自己的文献没了。这是本轮唯一会「看起来像数据丢失」的错法。
 */
import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5200);
  // 点「待补全文的材料类」（升级前存的分类，query_json 里没有新字段）。
  // 不用「金融 · 星标」：那个条件的星标筛在演示库里是 0 条（成员 A 名下没有星标文献），
  // 0 条看不出「还原对不对」。
  const clicked = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.lib-projects__item')]
      .find((el) => el.textContent.trim() === '待补全文的材料类');
    if (!btn) return false;
    btn.click();
    return true;
  })()`);
  await sleep(2200);
  const r = await b.evaluate(`(() => {
    const read = (label) => {
      const wrap = document.querySelector('[aria-label="' + label + '"]')?.closest('.el-select');
      return wrap?.textContent?.replace(/\\s+/g, ' ').trim() ?? null;
    };
    return {
      foot: document.querySelector('.axis-foot__count')?.textContent?.replace(/\\s+/g, ' ').trim(),
      year: read('按起始年份筛选'),
      file: read('按有无原文筛选'),
      rows: document.querySelectorAll('.el-table__row').length,
    };
  })()`);
  console.log(JSON.stringify({ clicked, ...r }, null, 2));
  // 判定：全文必须是「全部」（不是「仅摘要」），年份必须是「不限」
  console.log("判定:", JSON.stringify({
    fileIsAll: r.file === "原文：全部",
    yearIsUnlimited: r.year === "年份：不限",
    hasRows: r.rows > 0,
  }));
  await b.close();
} catch (e) { await b.close(); throw e; }
