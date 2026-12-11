/** 「批量上传」移进「更多」后，点开必须真的打开批量队列。 */
import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1180, height: 820 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5000);

  // ① 工具条上不该再有独立的「批量上传」按钮
  const standalone = await b.evaluate(`(() => {
    const btns = [...document.querySelectorAll('.face-bar button')]
      .map((el) => el.textContent.trim());
    return { buttons: btns, hasStandalone: btns.includes('批量上传') };
  })()`);
  console.log("工具条按钮:", JSON.stringify(standalone));

  // ② 点「更多」→ 菜单里应有「批量上传 PDF」
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')]
      .find((el) => el.textContent.trim() === '更多');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(800);
  const menu = await b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.el-dropdown-menu__item')]
      .filter((el) => el.offsetParent !== null)
      .map((el) => el.textContent.trim());
    return items;
  })()`);
  console.log("更多菜单:", JSON.stringify(menu));

  // ③ 点它 → 批量队列对话框应出现
  const clicked = await b.evaluate(`(() => {
    const item = [...document.querySelectorAll('.el-dropdown-menu__item')]
      .find((el) => el.textContent.trim() === '批量上传 PDF');
    if (!item) return false;
    item.click();
    return true;
  })()`);
  await sleep(1600);
  const dialog = await b.evaluate(`(() => {
    const dlg = [...document.querySelectorAll('.el-dialog')].find((el) => el.offsetParent !== null);
    return { open: !!dlg, title: dlg?.querySelector('.el-dialog__title')?.textContent?.trim() ?? null };
  })()`);
  console.log("点开:", JSON.stringify({ clicked, ...dialog }));
  await b.close();
} catch (e) { await b.close(); throw e; }
