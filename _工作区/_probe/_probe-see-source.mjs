/**
 * 「看原文」真实路径：详情页点按钮 → 文献库搜索框与结果。
 *
 * 不手拼 URL，走页面上的按钮 —— 手拼只能证明 URL 格式对，
 * 证明不了按钮绑的事件对（本项目断过多次的地方）。
 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const NOTE_ID = process.argv[3];
if (!TOKEN || !NOTE_ID) throw new Error("用法: _probe-see-source.mjs <token> <noteId>");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto(`http://127.0.0.1:8000/notes/${NOTE_ID}`, 3600);

  const before = await b.evaluate(`(() => ({
    title: document.querySelector('h1')?.textContent?.trim() ?? null,
    source: document.querySelector('.note-source__link')?.textContent?.trim() ?? null,
  }))()`);

  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => el.textContent.trim() === '看原文');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(4000);

  const after = await b.evaluate(`(() => {
    const input = document.querySelector('.face-bar input, input[type=text]');
    const rows = [...document.querySelectorAll('.el-table__row')];
    return {
      url: location.pathname + location.search,
      inputValue: input?.value ?? null,
      rows: rows.length,
      empty: !!document.querySelector('.el-table__empty-text'),
    };
  })()`);
  console.log(JSON.stringify({ before, after }, null, 2));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
