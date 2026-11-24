(() => {
  // 等宽数字的严格判据：同一元素里 "1" 与 "0" 的渲染宽度必须完全相同。
  // 比例数字下 "1" 会明显窄于 "0"（本项目字体约差 2.5px @14px）。
  const widthOf = (el, text) => {
    const old = el.textContent;
    el.textContent = text;
    const r = document.createRange();
    r.selectNodeContents(el);
    const w = r.getBoundingClientRect().width;
    el.textContent = old;
    return Math.round(w * 100) / 100;
  };

  const check = (label, sel) => {
    const el = document.querySelector(sel);
    if (!el) return { label, found: false };
    const w1 = widthOf(el, '1');
    const w0 = widthOf(el, '0');
    return {
      label,
      found: true,
      sample: (el.textContent || '').trim().slice(0, 14),
      w1,
      w0,
      diff: Math.round((w0 - w1) * 100) / 100,
      equal: Math.abs(w0 - w1) < 0.2,
    };
  };

  const firstRow = document.querySelectorAll('.el-table__body-wrapper tbody tr')[0];
  const cells = firstRow ? [...firstRow.querySelectorAll('td')] : [];
  const yearCell = cells[2] ? cells[2].querySelector('.cell') : null;

  return JSON.stringify(
    {
      checks: [
        check('年份列单元格(2026)', '.el-table__body-wrapper tbody tr td:nth-child(3) .cell'),
        check('方向计数 lib-projects__count', '.lib-projects__count'),
        check('分页页码', '.el-pager li'),
        check('分页总数文案', '.el-pagination__total'),
        check('正文对照：作者行 doc-sub', '.doc-sub'),
      ],
      yearCellInner: yearCell ? { fvn: getComputedStyle(yearCell).fontVariantNumeric } : null,
      fonts: {
        body: getComputedStyle(document.body).fontFamily,
      },
    },
    null,
    1,
  );
})()
