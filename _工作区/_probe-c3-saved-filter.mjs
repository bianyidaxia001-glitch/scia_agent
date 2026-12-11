/**
 * C3 探针：复合筛选 → 存成智能分类 → 重置 → 点回分类，条数必须一致。
 *
 * ## 为什么一定要「先重置再点回来」
 *
 * 不重置就点分类，条件本来就还在，条数自然一致 —— 那什么都没证明。
 * 真正会坏的是「筛选丢了」，而它的表现是**条数变多**（少的条件没还原）。
 *
 * ## 为什么读两个控件的显示值
 *
 * 只比条数不够：用户下次还要在这两个下拉上继续调。
 * 若条件还原了但控件显示「不限」，他会以为分类没生效，然后再点一次「查询」——
 * 于是又把条件筛掉了。所以控件显示值也要对。
 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
const NAME = process.argv[3] || "2024 及以后 · 有全文";
if (!TOKEN) throw new Error("用法: _probe-c3-saved-filter.mjs <token> [分类名]");

const b = await launch({ width: 1440, height: 900 });

/** 打开「筛选」浮层（C3：两个筛选器收在 popover 里）。 */
async function openFilterPopover() {
  const ok = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')]
      .find((el) => el.textContent.trim().startsWith('筛选'));
    if (!btn) return false;
    btn.click();
    return true;
  })()`);
  await sleep(700);
  return ok;
}

/** 从下拉里选一项（el-select：点触发器 → 点选项）。 */
async function pickOption(ariaLabel, optionText) {
  const opened = await b.evaluate(`(() => {
    const sel = document.querySelector('[aria-label=${JSON.stringify(ariaLabel)}]');
    if (!sel) return false;
    // el-select 的点击区在包裹层上
    sel.click();
    return true;
  })()`);
  await sleep(600);
  const picked = await b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.el-select-dropdown__item')]
      .filter((el) => el.offsetParent !== null);
    const hit = items.find((el) => el.textContent.trim() === ${JSON.stringify(optionText)});
    if (!hit) return { ok: false, seen: items.map((el) => el.textContent.trim()).slice(0, 8) };
    hit.click();
    return { ok: true };
  })()`);
  await sleep(700);
  return { opened, ...picked };
}

/** 读当前状态：条数 + 两个控件的显示值。 */
async function readState() {
  return b.evaluate(`(() => {
    const foot = document.querySelector('.axis-foot__count')?.textContent ?? '';
    const yearSel = document.querySelector('[aria-label="按起始年份筛选"]');
    const fileSel = document.querySelector('[aria-label="按有无原文筛选"]');
    /* 读 el-select 的显示值。
       **不要从 input.value 读** —— 那是个 readonly 的搜索框，值为空；
       真正的显示文本在包裹层的文本节点里（实测：
       .el-select__selected-item 是 is-hidden 的输入包裹层，没有文本）。
       第一版按 input.value 读，四个值全 null，差点误判成「条件没还原」。

       C3 起两个筛选器在 popover 里：浮层没打开时 DOM 里仍在（popover
       默认不销毁内容），所以照样能读；顺便读一下按钮角标 ——
       它才是用户不打开浮层时唯一的提示。 */
    const read = (el) => {
      const wrap = el?.closest('.el-select');
      const text = wrap?.textContent?.replace(/\s+/g, ' ').trim();
      return text ? text : null;
    };
    const badge = document.querySelector('.face-bar__badge')?.textContent?.trim() ?? null;
    return {
      foot: foot.replace(/\\s+/g, ' ').trim(),
      year: read(yearSel),
      file: read(fileSel),
      rows: document.querySelectorAll('.el-table__row').length,
      badge,
    };
  })()`);
}

try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5200);

  // ---- ① 造筛选：2024 及以后 + 有全文 ----
  await openFilterPopover();
  const yearPick = await pickOption("按起始年份筛选", "2024 及以后");
  const filePick = await pickOption("按有无原文筛选", "有全文");
  console.log("选项:", JSON.stringify({ yearPick, filePick }));

  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')].find((el) => el.textContent.trim() === '查询');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(2000);
  const filtered = await readState();
  console.log("筛后:", JSON.stringify(filtered));

  // ---- ② 存成智能分类（走侧栏 ＋） ----
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.axis-label__action')][0];
    btn?.click();
    return !!btn;
  })()`);
  await sleep(800);

  await b.evaluate(`(() => {
    const input = document.querySelector('.el-dialog input[type=text], .el-dialog input');
    if (!input) return false;
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(input, ${JSON.stringify(NAME)});
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  })()`);
  await sleep(400);
  await b.evaluate(`(() => {
    const btns = [...document.querySelectorAll('.el-dialog button')];
    const save = btns.find((el) => /^保存$|^存下$|^确定$/.test(el.textContent.trim()));
    save?.click();
    return !!save;
  })()`);
  await sleep(2000);

  const afterSave = await b.evaluate(`(() => ({
    inAxis: [...document.querySelectorAll('.lib-projects__name')].map((el) => el.textContent.trim()),
    toast: document.querySelector('.el-message')?.textContent?.trim() ?? null,
  }))()`);
  console.log("存后:", JSON.stringify(afterSave));

  // ---- ③ 重置两个控件，回到全部（用浮层里的「清除这两项」）----
  await openFilterPopover();
  await pickOption("按起始年份筛选", "不限");
  await pickOption("按有无原文筛选", "全部");
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')].find((el) => el.textContent.trim() === '查询');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(2000);
  const reset = await readState();
  console.log("重置后:", JSON.stringify(reset));

  // 关掉浮层（它盖在面上，点侧栏虽不受影响，但截图/后续点击更稳）
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')]
      .find((el) => el.textContent.trim().startsWith('筛选'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(500);

  // ---- ④ 点侧栏那条分类，条件与条数都要回来 ----
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.lib-projects__item')]
      .find((el) => el.textContent.trim() === ${JSON.stringify(NAME)});
    if (!btn) return false;
    btn.click();
    return true;
  })()`);
  await sleep(2200);
  const restored = await readState();
  const active = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.lib-projects__item')]
      .find((el) => el.textContent.trim() === ${JSON.stringify(NAME)});
    return btn ? btn.getAttribute('aria-pressed') : null;
  })()`);

  console.log("点回分类:", JSON.stringify({ ...restored, active }));

  const verdict = {
    countMatches: filtered.foot === restored.foot && filtered.foot !== reset.foot,
    yearRestored: restored.year === "2024 及以后",
    fileRestored: restored.file === "有全文",
    highlight: active === "true",
  };
  console.log("判定:", JSON.stringify(verdict));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
