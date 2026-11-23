(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const snap = (tag) => {
    const row = document.querySelector(".kpi-row");
    const cards = [...document.querySelectorAll(".stat-card")];
    return {
      tag,
      rowW: row ? Math.round(row.getBoundingClientRect().width) : -1,
      cards: cards.map((c) => {
        const cs = getComputedStyle(c);
        const r = c.getBoundingClientRect();
        return {
          cls: c.className.toString().replace("stat-card ", ""),
          w: Math.round(r.width),
          bg: cs.backgroundColor,
          border: cs.borderTopColor,
          shadow: cs.boxShadow === "none" ? "none" : "on",
          op: cs.opacity,
          text: c.innerText.replace(/\s+/g, " ").slice(0, 16),
        };
      }),
    };
  };
  const early = snap("0s");
  await sleep(7000);
  const late = snap("7s");
  return JSON.stringify({ early, late }, null, 1);
})()
