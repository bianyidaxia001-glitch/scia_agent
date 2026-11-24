(async () => { await new Promise(r => setTimeout(r, 3500)); const out = 
(() => {
  const main = document.querySelector('.layout__main');
  const out = [];
  for (const el of main.querySelectorAll('*')) {
    const cs = getComputedStyle(el);
    if (cs.overflowY === 'visible') continue;
    const d = el.scrollHeight - el.clientHeight;
    if (d <= 1) continue;
    const chain = [];
    let p = el;
    for (let i = 0; i < 4 && p && p !== main; i++) {
      const c = (p.className || '').toString().trim().split(/\s+/).filter(Boolean).slice(0, 2).join('.');
      chain.unshift(c || p.tagName.toLowerCase());
      p = p.parentElement;
    }
    out.push({ chain: chain.join(' > '), d: Math.round(d), h: el.clientHeight, sh: el.scrollHeight });
  }
  out.sort((a, b) => b.d - a.d);
  return JSON.stringify(out.slice(0, 5), null, 1);
})()
; return out; })()
