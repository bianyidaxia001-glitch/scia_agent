(() => {
  // _shot_tab.py 在跑本脚本之前会注入 `*{animation:none!important}` 用于稳定截图，
  // 不删掉它则任何动画都测不到（getAnimations() 恒为空、computed animationName 恒为 none）。
  let removed = 0;
  [...document.querySelectorAll('style')].forEach((s) => {
    if ((s.textContent || '').includes('animation:none!important')) {
      s.remove();
      removed += 1;
    }
  });

  const box = document.querySelector('.kpi-row.stagger');
  if (!box) return JSON.stringify({ error: 'no .kpi-row.stagger', removed });
  const kids = [...box.children].slice(0, 3);
  if (kids.length < 2) return JSON.stringify({ error: 'children < 2', n: kids.length });

  // 重放：摘掉 .stagger → 强制 reflow（让样式真的算成「无动画」）→ 加回
  box.classList.remove('stagger');
  void box.offsetWidth;
  box.classList.add('stagger');
  void box.offsetWidth;

  const anims = kids.flatMap((k) => k.getAnimations());
  const meta = anims.map((a, i) => ({
    kid: i,
    name: a.animationName || '(transition)',
    dur: a.effect ? a.effect.getTiming().duration : null,
    delay: a.effect ? a.effect.getTiming().delay : null,
    fill: a.effect ? a.effect.getTiming().fill : null,
  }));

  const frames = [];
  for (let t = 0; t <= 320; t += 20) {
    anims.forEach((a) => {
      a.pause();
      a.currentTime = t;
    });
    frames.push({
      t,
      vals: kids.map((k) => {
        const cs = getComputedStyle(k);
        const m = cs.transform.match(/matrix\(([^)]+)\)/);
        return {
          op: Math.round(Number(cs.opacity) * 100) / 100,
          ty: m ? Math.round(Number(m[1].split(',')[5]) * 10) / 10 : 0,
        };
      }),
    });
  }
  anims.forEach((a) => a.play());

  const minOp = Math.min(...frames.flatMap((f) => f.vals.map((v) => v.op)));
  const maxTy = Math.max(...frames.flatMap((f) => f.vals.map((v) => v.ty)));
  const invisible = frames.filter((f) => f.vals.some((v) => v.op < 0.95)).map((f) => f.t);

  return JSON.stringify(
    {
      removedStyleTags: removed,
      animCount: anims.length,
      meta,
      minOpacity: minOp,
      maxTranslateY: maxTy,
      invisibleFrames: invisible,
      curve: frames.filter((f) => f.t % 20 === 0).map((f) => ({
        t: f.t,
        k1: `${f.vals[0].op}/${f.vals[0].ty}`,
        k2: `${f.vals[1].op}/${f.vals[1].ty}`,
        k3: `${f.vals[2].op}/${f.vals[2].ty}`,
      })),
    },
    null,
    1,
  );
})()
