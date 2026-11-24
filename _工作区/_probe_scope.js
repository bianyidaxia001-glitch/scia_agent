(() => {
  const heads = [...document.querySelectorAll('.el-table__header th')].map((th) =>
    th.textContent.trim(),
  );
  const idx = heads.indexOf('可见范围');
  const rows = [...document.querySelectorAll('.el-table__body-wrapper tbody tr')];
  const out = rows.map((tr) => {
    const cells = [...tr.querySelectorAll('td')];
    const title = (tr.querySelector('.doc-title__link') || {}).textContent || '';
    const cell = cells[idx] || null;
    const tag = cell ? cell.querySelector('.el-tag') : null;
    return {
      title: title.trim().slice(0, 26),
      scope: tag ? tag.textContent.trim() : '(无标签)',
      cls: tag ? tag.className.replace(/el-tag|is-|el-tag--/g, '').trim() : '',
    };
  });
  const count = {};
  out.forEach((r) => {
    count[r.scope] = (count[r.scope] || 0) + 1;
  });
  const pager = document.querySelector('.el-pagination__total');
  return JSON.stringify(
    {
      headerIdx: idx,
      totalText: pager ? pager.textContent.trim() : '',
      rowCount: out.length,
      count,
      rows: out.slice(0, 3),
    },
    null,
    1,
  );
})()
