/**
 * L1-1 真机验收：侧栏 6 项 + 全部页面弹层 + 旧路径重定向与高亮。
 *
 * ## 为什么要真跑
 *
 * 静态测试只能证明「数据表对不对」。这一批改的是**渲染与导航**，
 * 三类问题只有真点才暴露：
 *   ① 侧栏渲染两遍（模板残留旧循环）
 *   ② 点「材料」进去侧栏不亮（高亮映射写错）
 *   ③ 重定向后地址栏被改、但面包屑还是旧名
 */
import { launch, sleep } from "./_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: node _probe-l1-nav.mjs <token>");

const b = await launch({ width: 1440, height: 900 });

/** 读侧栏渲染结果。 */
const READ_NAV = `(() => {
  const items = [...document.querySelectorAll('.layout__menu .el-menu-item')];
  return {
    count: items.length,
    labels: items.map((el) => el.textContent.trim()),
    active: items.filter((el) => el.classList.contains('is-active')).map((el) => el.textContent.trim()),
    scrollOverflow: (() => {
      const menu = document.querySelector('.layout__menu');
      return menu ? menu.scrollHeight - menu.clientHeight : null;
    })(),
    hasStageLabel: !!document.querySelector('.v2-stage'),
    hasToggle: !!document.querySelector('.layout__menu-group--toggle'),
    dot: !!document.querySelector('.layout__menu-dot'),
  };
})()`;

try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/", 5200);

  // ---- ① 侧栏结构 ----
  const nav = await b.evaluate(READ_NAV);
  console.log("① 侧栏:", JSON.stringify(nav, null, 2));

  // ---- ② 点「材料」→ 重定向 + 高亮 ----
  const clicked = await b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.layout__menu .el-menu-item')];
    const material = items.find((el) => el.textContent.trim() === '材料');
    if (!material) return { ok: false };
    material.click();
    return { ok: true };
  })()`);
  await sleep(3200);
  const afterClick = await b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.layout__menu .el-menu-item')];
    return {
      path: location.pathname,
      active: items.filter((el) => el.classList.contains('is-active')).map((el) => el.textContent.trim()),
      crumb: document.querySelector('.layout__header-left')?.textContent?.trim()?.slice(0, 20) ?? null,
    };
  })()`);
  console.log("② 点材料:", JSON.stringify({ clicked: clicked.ok, ...afterClick }));

  // ---- ③ 旧路径直达时的高亮 ----
  for (const path of ["/notes", "/papers", "/agents", "/llm-compare"]) {
    await b.goto(`http://127.0.0.1:8000${path}`, 3600);
    const r = await b.evaluate(`(() => {
      const items = [...document.querySelectorAll('.layout__menu .el-menu-item')];
      return {
        path: location.pathname,
        active: items.filter((el) => el.classList.contains('is-active')).map((el) => el.textContent.trim()),
      };
    })()`);
    console.log(`③ ${path}:`, JSON.stringify(r));
  }

  // ---- ④ 全部页面弹层 ----
  await b.goto("http://127.0.0.1:8000/", 4200);
  await b.evaluate(`(() => {
    const trigger = document.querySelector('.layout__user-trigger');
    trigger?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    return !!trigger;
  })()`);
  await sleep(900);
  const menuItems = await b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.el-dropdown-menu__item')].map((el) => el.textContent.trim());
    return items;
  })()`);
  console.log("④ 用户菜单项:", JSON.stringify(menuItems));

  const opened = await b.evaluate(`(() => {
    const item = [...document.querySelectorAll('.el-dropdown-menu__item')]
      .find((el) => el.textContent.trim() === '全部页面');
    if (!item) return { ok: false };
    item.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    return { ok: true };
  })()`);
  await sleep(1100);
  const dialog = await b.evaluate(`(() => {
    const dlg = document.querySelector('.el-dialog');
    if (!dlg) return { open: false };
    const groups = [...dlg.querySelectorAll('.allpages__group')].map((g) => ({
      label: g.querySelector('.allpages__group-label')?.textContent?.trim(),
      count: g.querySelectorAll('.allpages__item').length,
    }));
    const search = dlg.querySelector('.allpages__search');
    return {
      open: true,
      title: dlg.querySelector('.el-dialog__title')?.textContent?.trim(),
      groups,
      total: groups.reduce((s, g) => s + g.count, 0),
      searchFocused: document.activeElement === search,
      foot: dlg.querySelector('.allpages__foot')?.textContent?.trim(),
    };
  })()`);
  console.log("④ 弹层:", JSON.stringify({ opened: opened.ok, ...dialog }, null, 2));

  // ---- ⑤ 弹层搜索 + 跳转 ----
  await b.evaluate(`(() => {
    const input = document.querySelector('.allpages__search');
    if (!input) return false;
    input.value = '简';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  })()`);
  await sleep(700);
  const searched = await b.evaluate(`(() => {
    const dlg = document.querySelector('.el-dialog');
    const groups = [...dlg.querySelectorAll('.allpages__group')].map((g) => ({
      label: g.querySelector('.allpages__group-label')?.textContent?.trim(),
      items: [...g.querySelectorAll('.allpages__item')].map((e) => e.textContent.trim()),
    }));
    return groups;
  })()`);
  console.log("⑤ 搜「简」:", JSON.stringify(searched));

  await b.screenshot("./_工作区/_shots/l1-nav.png");
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
