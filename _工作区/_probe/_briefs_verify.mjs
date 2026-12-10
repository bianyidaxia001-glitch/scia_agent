/** /briefs 多档分辨率 + 加载态溢出核实。 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
let fail = 0;

for (const [w, h] of [[1440, 900], [1280, 800], [1366, 768], [1024, 800]]) {
  const b = await launch({ width: w, height: h });
  try {
    await b.login(await tokenFor("member"));
    await b.goto(`${BASE}/briefs`, 5200);
    const r = await b.evaluate(`(() => {
      const m = document.querySelector('.layout__main');
      const mr = m.getBoundingClientRect();
      const page = document.querySelector('.brief-page');
      const list = document.querySelector('.brief-page__list');
      const listBody = list?.querySelector('.el-scrollbar__wrap, .el-card__body');
      const kids = [...m.children].map(el => el.getBoundingClientRect().bottom);
      return {
        overflow: m.scrollHeight - m.clientHeight,
        lastOver: kids.length ? Math.round(Math.max(...kids) - mr.bottom) : null,
        pageH: page ? Math.round(page.getBoundingClientRect().height) : null,
        listH: list ? Math.round(list.getBoundingClientRect().height) : null,
        listScrolls: listBody ? listBody.scrollHeight > listBody.clientHeight : null,
        mainClient: m.clientHeight,
      };
    })()`);
    const ok = r.overflow <= 0 && (r.lastOver ?? 0) <= 0;
    console.log(
      `[${w}×${h}] 主区 ${r.mainClient} | 溢出 ${r.overflow} | 末元素超出 ${r.lastOver} | ` +
      `brief-page ${r.pageH} | 列表卡 ${r.listH} | 列表可滚 ${r.listScrolls}  ${ok ? "✓" : "✗"}`,
    );
    if (!ok) fail++;
  } finally {
    await b.close();
  }
}
console.log(fail === 0 ? "\n✓ /briefs 各档均无溢出" : `\n✗ ${fail} 档溢出`);
process.exit(fail === 0 ? 0 : 1);
