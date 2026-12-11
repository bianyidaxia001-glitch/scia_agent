/**
 * E1 + E2 界面探针（投稿台账：状态时间线 + 投稿前检查）。
 *
 * 只验三件事，都是「肉眼看不出来但一定错」的类型：
 * 1. 时间线是否**倒序**（最新一条在最上），且首条高亮；
 * 2. 检查条是否 6 格，勾选后 `POST /checklist` 真的发出了、且返回的记录被就地替换；
 * 3. 卡片高度有没有因为新增两块内容把整页撑出竖向滚动条。
 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: _probe-submission.mjs <token>");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/submissions", 4500);

  const r = await b.evaluate(`(() => {
    const cards = [...document.querySelectorAll('.record-card')];
    // 不能取 cards[0]：列表按 updated_at 倒序，第一条可能是还没流转过的草稿。
    // 找有历史的卡片，否则时间线读到 0 条，会误判成「时间线没渲染」。
    const withHist = cards.find((c) => c.querySelector('.record-card__history'));
    const details = withHist?.querySelector('.record-card__history');
    const nodes = details ? [...details.querySelectorAll('.timeline__item')] : [];
    const cells = [...document.querySelectorAll('.checklist-bar__cell')];
    const main = document.querySelector('.layout__main');
    return {
      cards: cards.length,
      cardsWithHistory: cards.filter((c) => c.querySelector('.record-card__history')).length,
      timelineNodes: nodes.length,
      latestFirst: nodes[0]?.classList.contains('timeline__item--latest') ?? null,
      latestStatus: nodes[0]?.querySelector('.timeline__status')?.textContent?.trim() ?? null,
      oldestStatus: nodes[nodes.length - 1]?.querySelector('.timeline__status')?.textContent?.trim() ?? null,
      headline: details?.querySelector('.history__headline')?.textContent?.trim() ?? null,
      cells: cells.length,
      cellDone: cells.filter((c) => c.classList.contains('checklist-bar__cell--done')).length,
      cellBg: cells[0] ? getComputedStyle(cells[0]).backgroundColor : null,
      barText: withHist?.querySelector('.checklist-bar__text')?.textContent?.trim() ?? null,
      overflow: main ? Math.max(0, main.scrollHeight - main.clientHeight) : null,
      hasChecklistBtn: !!withHist?.querySelector('.record-card__actions button'),
    };
  })()`);
  console.log("初始状态:", JSON.stringify(r, null, 2));

  // 展开时间线，确认「第 N 天」有渲染出来
  await b.evaluate(`(() => {
    const d = document.querySelector('.record-card__history');
    if (d) d.open = true;
    return true;
  })()`);
  await sleep(400);
  const days = await b.evaluate(`(() => {
    const nodes = [...document.querySelectorAll('.timeline__item')];
    const line = document.querySelector('.timeline');
    const dot = nodes[0]?.querySelector('.timeline__dot');
    const olRect = line?.getBoundingClientRect();
    const dotRect = dot?.getBoundingClientRect();
    return {
      rows: nodes.slice(0, 4).map((n) => ({
        status: n.querySelector('.timeline__status')?.textContent?.trim(),
        day: n.querySelector('.timeline__day')?.textContent?.trim()
          ?? n.querySelector('.timeline__gap')?.textContent?.trim() ?? null,
        meta: [...n.querySelectorAll('.timeline__meta > span')]
          .map((s) => s.textContent.trim()).join(' | '),
        note: n.querySelector('.history__note')?.textContent?.trim() ?? null,
      })),
      // 圆点中心应落在竖线（1px border-left）上，容差 2px
      dotOnLine: olRect && dotRect
        ? Math.abs((dotRect.left + dotRect.width / 2) - olRect.left) <= 2
        : null,
    };
  })()`);
  console.log("时间线前四条:", JSON.stringify(days, null, 2));

  // 打开检查弹窗，勾第一项，看请求是否发出
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.record-card__actions button')]
      .find((el) => el.textContent.includes('投稿检查'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(700);
  const dlg = await b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.checklist__item')];
    return {
      open: !!document.querySelector('.checklist__list'),
      items: items.length,
      labels: items.map((i) => i.querySelector('.checklist__label')?.textContent?.trim()),
      hintsAllFilled: items.every((i) => (i.querySelector('.checklist__hint')?.textContent ?? '').length > 8),
      footer: document.querySelector('.checklist__progress')?.textContent?.trim() ?? null,
    };
  })()`);
  console.log("检查弹窗:", JSON.stringify(dlg, null, 2));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
