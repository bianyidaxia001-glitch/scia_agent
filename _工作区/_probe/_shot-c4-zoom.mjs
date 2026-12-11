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
    // 截取两个区域：方向列表 + 表格前两行
    return true;
  })()`);
  await sleep(700);
  // 用 CDP 的 clip 截局部
  const s1 = await b.cdp("Page.captureScreenshot", {
    format: "png",
    clip: { x: 180, y: 305, width: 140, height: 70, scale: 3 },
  });
  const { writeFileSync } = await import("node:fs");
  writeFileSync("./_工作区/_shots/c4-zoom-target.png", Buffer.from(s1.data, "base64"));
  const s2 = await b.cdp("Page.captureScreenshot", {
    format: "png",
    clip: { x: 395, y: 160, width: 500, height: 70, scale: 2 },
  });
  writeFileSync("./_工作区/_shots/c4-zoom-rows.png", Buffer.from(s2.data, "base64"));
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
