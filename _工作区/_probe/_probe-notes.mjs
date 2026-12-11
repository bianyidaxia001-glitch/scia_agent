/**
 * F1 笔记页探针：列表页 + 详情页。
 *
 * 验四件事（都是「接口 200、页面能看，但实际错」那类）：
 * 1. 列表按「最近更新」倒序，且改动过的排到最前；
 * 2. 轴的「按文献」筛选真的把列表收窄了（不是只变高亮）；
 * 3. 搜索能搜到**批注**里的词（用户记得的往往是自己写的那句）；
 * 4. 详情页按 id 直接打开能出内容（这是新增单条 GET 的唯一价值）。
 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const NOTE_ID = process.argv[3];
if (!TOKEN) throw new Error("用法: _probe-notes.mjs <token> [noteId]");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/notes", 4500);

  const list = await b.evaluate(`(() => {
    const cards = [...document.querySelectorAll('.note-card')];
    const titles = cards.map((c) => c.querySelector('.note-card__title')?.textContent?.trim());
    const times = cards.map((c) => c.querySelector('.note-card__time')?.textContent?.trim());
    const axisDocs = [...document.querySelectorAll('.axis-item')].map((el) => el.textContent.trim());
    const main = document.querySelector('.layout__main');
    return {
      cards: cards.length,
      titles,
      times,
      axisItems: axisDocs,
      // 页面主体不该出竖向滚动条（只有 .notes-body 内部滚）
      mainOverflow: main ? Math.max(0, main.scrollHeight - main.clientHeight) : null,
      bodyScrolls: (() => {
        const el = document.querySelector('.notes-body');
        return el ? el.scrollHeight > el.clientHeight + 2 : null;
      })(),
      hasEmpty: !!document.querySelector('.empty-state, [class*=empty]'),
    };
  })()`);
  console.log("列表页:", JSON.stringify(list, null, 2));

  // ---- 搜索批注里的词 ----
  await b.evaluate(`(() => {
    const input = document.querySelector('.axis-rail input');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(input, '粉末批次');
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  })()`);
  await sleep(700);
  const searched = await b.evaluate(`(() => {
    const cards = [...document.querySelectorAll('.note-card')];
    return {
      count: cards.length,
      titles: cards.map((c) => c.querySelector('.note-card__title')?.textContent?.trim()),
    };
  })()`);
  console.log("搜「粉末批次」（只在批注里）:", JSON.stringify(searched));

  // 清掉搜索
  await b.evaluate(`(() => {
    const input = document.querySelector('.axis-rail input');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(input, '');
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  })()`);
  await sleep(500);

  // ---- 按文献筛选 ----
  const docFiltered = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.axis-item')]
      .find((el) => el.textContent.includes('监管距离'));
    if (!btn) return { clicked: false };
    btn.click();
    return { clicked: true };
  })()`);
  await sleep(700);
  const afterFilter = await b.evaluate(`(() => {
    const cards = [...document.querySelectorAll('.note-card')];
    /**
     * 用 **click 前后卡片数** 判筛选是否真生效。
     * 只看 aria-pressed 不够 —— 高亮变了而列表没变，是本项目出现过的缺陷类型。
     */
    return {
      count: cards.length,
      sources: [...new Set(cards.map((c) => c.querySelector('.note-card__source')?.textContent?.trim()))],
      footCount: document.querySelector('.axis-foot__count')?.textContent?.trim(),
    };
  })()`);
  console.log("按文献筛选:", JSON.stringify({ ...docFiltered, ...afterFilter }, null, 2));

  // ---- 详情页直接打开 ----
  if (NOTE_ID) {
    await b.goto(`http://127.0.0.1:8000/notes/${NOTE_ID}`, 3500);
    const detail = await b.evaluate(`(() => {
      const blocks = [...document.querySelectorAll('.note-block')];
      return {
        title: document.querySelector('h1')?.textContent?.trim() ?? null,
        source: document.querySelector('.note-source__link')?.textContent?.trim() ?? null,
        blocks: blocks.map((el) => el.querySelector('.note-block__label')?.textContent?.trim()),
        textLen: document.querySelector('.note-block__text')?.textContent?.length ?? 0,
        comment: document.querySelector('.note-block__comment')?.textContent?.trim()?.slice(0, 30) ?? null,
        buttons: [...document.querySelectorAll('.page-head button, header button')]
          .map((el) => el.textContent.trim()),
        consoleErrors: window.__sciaErrors?.length ?? 0,
      };
    })()`);
    console.log("详情页:", JSON.stringify(detail, null, 2));
  }

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
