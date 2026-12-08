/**
 * 大纲弹窗加了三项（模板 / 配色 / 配图）之后，弹窗在 1280×800 下会不会超出视口。
 *
 * 判据：`.el-dialog` 的 `getBoundingClientRect()` 四边都在视口内，且 footer 的
 * 「生成并下载」按钮可点到（`bottom <= innerHeight`）。
 * 这是「新增字段把弹窗撑爆」的典型位置 —— 整页溢出探针看不到弹窗内部的。
 */
import { launch, sleep } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const token = await tokenFor("member");

for (const size of [
  { w: 1440, h: 900 },
  { w: 1280, h: 800 },
]) {
  const b = await launch({ width: size.w, height: size.h });
  try {
    await b.login(token);
    await b.goto(`${BASE}/achievements`, 4200);
    await b.evaluate(`
      (() => {
        const t = [...document.querySelectorAll('button')].find((el) => /按大纲|大纲制作/.test(el.innerText));
        t && t.click();
      })()
    `);
    await sleep(1500);
    const r = await b.evaluate(`
      (() => {
        const dlg = [...document.querySelectorAll('.el-dialog')].find(d => d.offsetParent !== null);
        if (!dlg) return { err: 'no dialog' };
        const d = dlg.getBoundingClientRect();
        const btns = [...dlg.querySelectorAll('button')].map(b => {
          const rr = b.getBoundingClientRect();
          return { text: b.innerText.trim().slice(0, 8), bottom: Math.round(rr.bottom) };
        });
        return {
          innerHeight: window.innerHeight,
          top: Math.round(d.top), bottom: Math.round(d.bottom),
          left: Math.round(d.left), right: Math.round(d.right),
          scrollH: dlg.scrollHeight, clientH: dlg.clientHeight,
          // 内容是否可滚（而不是被裁掉）：body 的 overflowY 必须是 auto/scroll
          bodyOverflow: getComputedStyle(dlg.querySelector('.el-dialog__body')).overflowY,
          bodyScroll: dlg.querySelector('.el-dialog__body').scrollHeight,
          bodyClient: dlg.querySelector('.el-dialog__body').clientHeight,
          // 最后一项「配图」是否还在 DOM 里且可见（被裁掉就看不见了）
          figureLabel: [...dlg.querySelectorAll('.el-form-item__label')].map(e => e.innerText.trim()).includes('配图'),
          genBtn: btns.find(x => /生成并下载/.test(x.text)) || null,
        };
      })()
    `);
    const inView =
      r.bottom <= r.innerHeight && r.left >= 0 && r.right <= size.w && r.top >= 0;
    const btnInView = r.genBtn !== null && r.genBtn.bottom <= r.innerHeight;
    const bodyScrollable = ['auto', 'scroll'].includes(r.bodyOverflow);
    const figureReachable = r.figureLabel === true && bodyScrollable;
    console.log(
      `${inView && btnInView && figureReachable ? "PASS" : "FAIL"}  ${size.w}×${size.h} — ` +
        `弹窗 ${r.top}..${r.bottom}（视口 ${r.innerHeight}）/ 生成按钮 bottom=${r.genBtn?.bottom} / ` +
        `body overflow=${r.bodyOverflow}（${r.bodyScroll}>${r.bodyClient}）/ 配图字段在=${r.figureLabel}`,
    );
  } finally {
    await b.close();
  }
}
