(() => {
  const pick = (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const cs = getComputedStyle(el);
    return {
      cls: el.className,
      clientH: el.clientHeight,
      scrollH: el.scrollHeight,
      overflow: el.scrollHeight - el.clientHeight,
      oy: cs.overflowY,
      pb: cs.paddingBottom,
      mask: (cs.maskImage || cs.webkitMaskImage || 'none').slice(0, 60),
      flex: cs.flex,
    };
  };
  return JSON.stringify({
    segList: pick('.seg__list'),
    kbResults: pick('.kb__results'),
    kbAside: pick('.kb__aside'),
    main: pick('.layout__main'),
  }, null, 1);
})()
