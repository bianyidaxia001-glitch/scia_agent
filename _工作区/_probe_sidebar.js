(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const measure = (tag) => {
    const out = [];
    for (const sel of [".layout__nav", ".layout__menu", ".el-menu", ".layout__side", "aside"]) {
      const el = document.querySelector(sel);
      if (!el) continue;
      const cs = getComputedStyle(el);
      out.push({
        sel,
        client: el.clientHeight,
        scroll: el.scrollHeight,
        over: el.scrollHeight - el.clientHeight,
        overflowY: cs.overflowY,
      });
    }
    const items = document.querySelectorAll(".el-menu-item").length;
    const groups = document.querySelectorAll(".layout__menu-group").length;
    return { tag, items, groups, boxes: out, vh: innerHeight };
  };

  const collapsed = measure("折叠");
  // 点开「扩展工具」
  const toggle = document.querySelector(".layout__menu-group--toggle");
  if (toggle) { toggle.click(); await sleep(700); }
  const expanded = measure("展开");
  // 恢复
  if (toggle) { toggle.click(); await sleep(500); }
  return JSON.stringify({ collapsed, expanded, store: localStorage.getItem("scia_menu_extra_open") }, null, 1);
})()
