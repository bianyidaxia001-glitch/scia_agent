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
  await sleep(800);
  // 放大表格前 3 行区域
  const s = await b.cdp("Page.captureScreenshot", {
    format: "png",
    clip: { x: 390, y: 200, width: 700, height: 180, scale: 2 },
  });
  const { writeFileSync } = await import("node:fs");
  writeFileSync("./_工作区/_shots/c4-zoom-rows.png", Buffer.from(s.data, "base64"));
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
