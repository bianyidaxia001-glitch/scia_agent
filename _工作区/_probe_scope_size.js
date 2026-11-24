(() => {
  const heads = [...document.querySelectorAll('.el-table__header th')].map((th) =>
    th.textContent.trim(),
  );
  const idx = heads.indexOf('可见范围');
  const rows = [...document.querySelectorAll('.el-table__body-wrapper tbody tr')];
  const out = rows.map((tr) => {
    const cell = tr.querySelectorAll('td')[idx] || null;
    const tag = cell ? cell.querySelector('.el-tag') : null;
    const cr = cell ? cell.getBoundingClientRect() : null;
    const tr2 = tag ? tag.getBoundingClientRect() : null;
    const inner = tag ? tag.querySelector('.el-tag__content') : null;
    return {
      scope: tag ? tag.textContent.trim() : '(无)',
      cellW: cr ? Math.round(cr.width) : -1,
      tagW: tr2 ? Math.round(tr2.width) : -1,
      tagH: tr2 ? Math.round(tr2.height) : -1,
      // 文字被挤压时会 scrollWidth > clientWidth
      overflow: inner ? inner.scrollWidth - inner.clientWidth : -1,
      lineHeight: inner ? getComputedStyle(inner).lineHeight : '',
    };
  });
  const rowH = rows.length ? Math.round(rows[0].getBoundingClientRect().height) : -1;
  return JSON.stringify({ idx, rowH, out }, null, 1);
})()
