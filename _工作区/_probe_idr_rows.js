(async () => {
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  await wait(2500);
  const rows = () => document.querySelectorAll('.el-table__body-wrapper tbody tr').length;
  const pager = () => {
    const t = document.querySelector('.el-pagination__total');
    const cur = document.querySelector('.el-pager li.is-active');
    return { total: t ? t.textContent.trim() : null, page: cur ? cur.textContent.trim() : null };
  };
  const first = { rows: rows(), ...pager() };
  // 翻到第 2 页
  const next = document.querySelector('.el-pagination .btn-next');
  let second = null;
  if (next && !next.disabled) {
    next.click();
    await wait(1800);
    second = { rows: rows(), ...pager() };
  }
  return JSON.stringify({ first, second, rowH: (() => { const tr = document.querySelector('.el-table__body-wrapper tbody tr'); return tr ? Math.round(tr.getBoundingClientRect().height) : null; })() }, null, 1);
})()
