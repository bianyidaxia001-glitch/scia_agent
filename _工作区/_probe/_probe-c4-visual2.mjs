import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);
  await b.evaluate(`(() => {
    const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
    const target = [...document.querySelectorAll('.lib-projects__item')]
      .find((el) => el.textContent.trim().startsWith('材料 · 增材制造'));
    const dt = new DataTransfer();
    const fire = (el, type) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
    fire(rows[1], 'dragstart');
    fire(target, 'dragover');
    return true;
  })()`);
  // 分三个时间点读，看状态是否稳定
  for (const ms of [300, 1200, 2500]) {
    await sleep(ms === 300 ? 300 : ms - 300);
    const s = await b.evaluate(`(() => {
      const target = [...document.querySelectorAll('.lib-projects__item')]
        .find((el) => el.textContent.trim().startsWith('材料 · 增材制造'));
      const row = document.querySelector('.el-table__body tr.el-table__row');
      return {
        page: document.querySelector('.library-page')?.className,
        targetCls: target?.className,
        rowOpacity: getComputedStyle(row).opacity,
        marker: getComputedStyle(target, '::before').width,
      };
    })()`);
    console.log(ms + 'ms:', JSON.stringify(s));
  }
  // 再读 CSS 规则是否真的存在
  const rules = await b.evaluate(`(() => {
    const found = [];
    for (const sheet of document.styleSheets) {
      let list;
      try { list = sheet.cssRules; } catch { continue; }
      for (const rule of list) {
        if (rule.selectorText && /is-drop-target|is-dragging-rows/.test(rule.selectorText)) {
          found.push(rule.selectorText);
        }
      }
    }
    return found;
  })()`);
  console.log("CSS 规则:", JSON.stringify(rules));
  await b.close();
} catch (e) { await b.close(); throw e; }
