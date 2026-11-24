(() => {
  // 1) 动态插入探针：只受全局样式影响，用来判断「全局有没有为这个 class 设等宽」
  const probeClass = (cls) => {
    const d = document.createElement('span');
    d.className = cls;
    d.textContent = '123';
    d.style.position = 'absolute';
    d.style.left = '-9999px';
    document.body.appendChild(d);
    const v = getComputedStyle(d).fontVariantNumeric;
    d.remove();
    return v;
  };
  // 2) 真实元素探针：算上 scoped 样式，反映用户实际看到的效果
  const real = (sel) => {
    const el = document.querySelector(sel);
    return el ? { cls: el.className, fvn: getComputedStyle(el).fontVariantNumeric } : null;
  };

  return JSON.stringify(
    {
      globalHits: {
        "stat-card__value": probeClass('stat-card__value'),
        "el-table .cell": probeClass('cell'),
        "el-pagination": probeClass('el-pagination'),
        "figure-group__count": probeClass('figure-group__count'),
        "pc__count": probeClass('pc__count'),
        "mp-foot__count": probeClass('mp-foot__count'),
        "feed__time": probeClass('feed__time'),
        "inbox__time": probeClass('inbox__time'),
        "qa-session__time": probeClass('qa-session__time'),
        "mini-table__time": probeClass('mini-table__time'),
        "trace-item__meta": probeClass('trace-item__meta'),
        "body 正文": probeClass('doc-sub'),
      },
      realNodes: {
        statValue: real('.stat-card__value'),
        feedTime: real('[class*="__time"]'),
      },
    },
    null,
    1,
  );
})()
