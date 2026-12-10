/**
 * 量「哪些页面等得久、结构有多复杂」—— 用来挑骨架屏该做哪 3 页。
 *
 * ## 为什么要先量
 *
 * 骨架屏的收益 = 等待时长 × 结构复杂度。加载 50ms 的表单页做骨架是负收益
 * （灰块一闪，像屏幕在抖）。所以不能凭「哪页看起来重」猜 —— 必须实测。
 *
 * ## 口径
 *
 * **waitMs**：从 `location.href` 变成目标页的那一刻起，到**该页所有 `/api/v1/`
 * 请求都收到响应体**为止。用页面内的 `performance.now()` 算，不用 CDP 事件流
 * （后者要跨进程对齐时钟，第一版就是因此在 21 页 × 2 轮上跑到超时）。
 *
 * ## 为什么先预热
 *
 * 首轮会带上路由 chunk 的首下载（几百 KB js）。骨架屏管的是**数据等待**，
 * 不是代码下载 —— 用户从别的页面切过来时，chunk 早就缓存了。
 * 所以先快扫一遍把 chunk 预热，再逐页正式测。
 */
import { launch, sleep } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";

const PAGES = [
  ["/", "工作台"],
  ["/topics", "选题"],
  ["/search", "检索"],
  ["/library", "文献库"],
  ["/knowledge", "知识库"],
  ["/reader", "精读"],
  ["/ideas", "研究方案"],
  ["/graph", "知识图谱"],
  ["/experiments", "实验记录"],
  ["/figures", "科研绘图"],
  ["/qa", "知识库问答"],
  ["/vision", "配图理解"],
  ["/llm-compare", "大模型对比"],
  ["/agents", "多智能体"],
  ["/papers", "论文"],
  ["/submissions", "投稿"],
  ["/achievements", "成果"],
  ["/briefs", "简报"],
  ["/reviews", "综述"],
  ["/feedback", "反馈"],
  ["/domain", "领域知识"],
];

const token = await tokenFor("member");
const b = await launch({ width: 1440, height: 900 });
const rows = [];

/** 装一次探针：拦截 fetch/XHR，记录每个 api 请求的起止。 */
const INSTALL = `
  (() => {
    if (window.__apiProbe) return 'already';
    window.__apiProbe = { spans: [] };
    const isApi = (u) => typeof u === 'string' && u.includes('/api/v1/');
    const origFetch = window.fetch;
    window.fetch = function (input, init) {
      const url = typeof input === 'string' ? input : (input && input.url) || '';
      if (!isApi(url)) return origFetch.apply(this, arguments);
      const t0 = performance.now();
      const rec = { url, t0, t1: null };
      window.__apiProbe.spans.push(rec);
      const p = origFetch.apply(this, arguments);
      p.then(() => { rec.t1 = performance.now(); }, () => { rec.t1 = performance.now(); });
      return p;
    };
    const origOpen = XMLHttpRequest.prototype.open;
    const origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (m, u) { this.__u = u; return origOpen.apply(this, arguments); };
    XMLHttpRequest.prototype.send = function () {
      if (isApi(this.__u)) {
        const rec = { url: this.__u, t0: performance.now(), t1: null };
        window.__apiProbe.spans.push(rec);
        this.addEventListener('loadend', () => { rec.t1 = performance.now(); });
      }
      return origSend.apply(this, arguments);
    };
    return 'ok';
  })()
`;

try {
  await b.login(token);
  await b.cdp("Page.addScriptToEvaluateOnNewDocument", { source: INSTALL });

  // ---- 预热：把所有路由 chunk 拉一遍 ----
  console.log("预热 chunk…");
  for (const [path] of PAGES) {
    await b.goto(`${BASE}${path}`, 700);
  }

  // ---- 正式测 ----
  console.log("\n=== 逐页实测（接口静默后取值）===");
  for (const [path, label] of PAGES) {
    await b.goto(`${BASE}${path}`, 260);
    // 轮询：所有 api 请求都有 t1 且 300ms 内没有新请求
    let prev = -1;
    let stable = 0;
    const deadline = Date.now() + 8000;
    while (Date.now() < deadline) {
      const snap = await b.evaluate(`
        (() => {
          const p = window.__apiProbe;
          if (!p) return { n: 0, done: 0, wait: 0 };
          const n = p.spans.length;
          const done = p.spans.filter(s => s.t1 !== null).length;
          const last = p.spans.reduce((m, s) => Math.max(m, s.t1 ?? 0), 0);
          const first = p.spans.reduce((m, s) => Math.min(m, s.t0), 1e9);
          return { n, done, wait: last > 0 ? Math.round(last - first) : 0 };
        })()
      `);
      if (snap.n > 0 && snap.done >= snap.n) {
        stable = snap.n === prev ? stable + 1 : 0;
        prev = snap.n;
        if (stable >= 2) break;
      }
      await sleep(150);
    }

    const res = await b.evaluate(`
      (() => {
        const p = window.__apiProbe;
        const spans = p ? p.spans.filter(s => s.t1 !== null) : [];
        const withMs = spans.map(s => ({ url: s.url.replace(location.origin, ''), ms: Math.round(s.t1 - s.t0) }));
        withMs.sort((a, z) => z.ms - a.ms);
        const q = (s) => [...document.querySelectorAll(s)].filter(e => e.offsetParent !== null);
        let best = { kind: 'none', n: 0 };
        for (const [sel, kind] of [['.el-table__body tr','表行'],['.draft-row','草稿行'],['.card-item','卡片'],['.el-card','卡片'],['.timeline-item','时间线'],['li','列表项']]) {
          const n = q(sel).length;
          if (n > best.n) best = { kind, n };
        }
        const sum = spans.reduce((m, s) => Math.max(m, (s.t1 ?? 0) - (spans[0]?.t0 ?? 0)), 0);
        return {
          total: spans.length,
          span: spans.length ? Math.round(Math.max(...spans.map(s => s.t1)) - Math.min(...spans.map(s => s.t0))) : 0,
          slowest: withMs[0] ?? null,
          shape: best,
        };
      })()
    `);

    rows.push({ path, label, ...res });
    console.log(
      `${String(res.span).padStart(5)}ms  api=${String(res.total).padStart(2)}  ` +
        `${res.shape.kind}×${String(res.shape.n).padStart(3)}  ${label}` +
        (res.slowest ? `   最慢 ${res.slowest.ms}ms ${res.slowest.url.slice(0, 44)}` : ""),
    );
  }
} finally {
  await b.close();
}

console.log("\n=== 按等待排序（前 10）===");
for (const r of [...rows].sort((a, z) => z.span - a.span).slice(0, 10)) {
  console.log(`${String(r.span).padStart(5)}ms  结构 ${String(r.shape.n).padStart(3)}  ${r.label}  ${r.path}`);
}
