/**
 * 「看原文」跳转回路：`/library?q=<标题>` 进来时搜索框要填上、列表要筛。
 *
 * ## 为什么这条一定要真点
 *
 * 跳转 URL 写对了不代表页面对 —— `/library` 原来只读 `route.query.ids`，
 * 不读 `q`，所以链接进来是「全部文献 + 空搜索框」。
 * 类型检查、单测、构建全部通过，只有真进一次才看得见。
 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const Q = process.argv[3] || "监管距离";
if (!TOKEN) throw new Error("用法: _probe-library-q.mjs <token> [关键词]");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  const url = `http://127.0.0.1:8000/library?q=${encodeURIComponent(Q)}`;
  await b.goto(url, 5000);

  const r = await b.evaluate(`(() => {
    const input = document.querySelector('.face-bar input, .axis-rail input, input[type=text]');
    const rows = [...document.querySelectorAll('.el-table__row')];
    const titles = rows.slice(0, 6).map((row) => {
      const cell = row.querySelector('td');
      return cell?.textContent?.trim()?.slice(0, 40) ?? '';
    });
    return {
      url: location.pathname + location.search,
      inputValue: input?.value ?? null,
      rows: rows.length,
      titles,
      empty: !!document.querySelector('.el-table__empty-text'),
      // 「只看这批」不该被顺带触发
      idsBanner: !!document.querySelector('[class*=ids-banner]'),
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
