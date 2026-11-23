(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const out = [];
  for (const label of ["工作台", "文献库", "科研 IDR"]) {
    const el = [...document.querySelectorAll(".el-menu-item")].find(i => i.innerText.trim() === label);
    el?.click();
    await sleep(2600);
    const m = document.querySelector(".layout__main");
    out.push({
      page: label,
      ovX: m.scrollWidth - m.clientWidth,
      ovY: m.scrollHeight - m.clientHeight,
      tables: [...document.querySelectorAll(".el-table")].map(t => ({
        w: Math.round(t.getBoundingClientRect().width),
        scrollW: t.querySelector(".el-scrollbar__wrap")?.scrollWidth ?? -1,
      })),
    });
  }
  return JSON.stringify(out, null, 1);
})()
