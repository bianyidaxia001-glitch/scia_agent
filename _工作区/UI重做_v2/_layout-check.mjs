/**
 * 布局回归检查：两档视口下页面是否溢出。
 *
 * ## 判据（与 `docs/基线快照.md` §3 同口径）
 *
 * 1. 整页溢出：documentElement.scrollHeight > clientHeight + 2（+2 容忍亚像素）
 * 2. 主内容区溢出：`.layout__main` 的 scrollHeight > clientHeight + 2
 * 3. 横向溢出：scrollWidth > clientWidth + 2
 * 4. 末元素底边超出 main 的可视下沿（这一条能指出"是谁顶出去的"）
 *
 * ## 2026-12-07 S5 改造
 *
 * 这个脚本原来自己拼 `--user-data-dir=%TEMP%\edge-lay-{时间戳}-{页面}`，
 * 而且**跑完不删**，还带 `--hide-scrollbars`。两件事都踩过：
 *
 *   · profile 不删 → Temp 堆到 375 个目录 / 1 GB，Edge 报「无法创建数据目录」
 *     并反复弹窗（用户当场截图问过）。
 *   · `--hide-scrollbars` → 页内可滚的页面（阅读器 / 反馈）截图里看不到滚动条，
 *     看起来像"内容被硬裁"。我据此误判成缺陷，追了三轮才发现是启动参数。
 *
 * 现在统一走 `_browser.mjs`：每次 mkdtemp 唯一目录、close 时删掉、不加隐藏滚动条。
 *
 * 用法：node _工作区/UI重做_v2/_layout-check.mjs <token> [page1 page2 ...]
 *   首页写 `root`；其余写不带前导斜杠的路径名（Git Bash 会把 `/x` 转成 Windows 路径）。
 */
import { launch } from "../_browser.mjs";
import { roleFor, tokenFor } from "../_accounts.mjs";

const [token, ...pages] = process.argv.slice(2);

const CHECK = `
(() => {
  const de = document.documentElement;
  const main = document.querySelector(".layout__main");
  const out = {
    pageV: de.scrollHeight - de.clientHeight,
    pageH: de.scrollWidth - de.clientWidth,
    mainV: main ? main.scrollHeight - main.clientHeight : 0,
    mainH: main ? main.scrollWidth - main.clientWidth : 0,
    vh: de.clientHeight,
  };
  /* 找最靠下的可见元素，判断是谁把页面顶出去的。
     注意排除 position:fixed 的浮层（任务浮窗、提示条）—— 它们贴着视口底，
     本来就不该受 main 的高度约束，算进来会让每页都"溢出"。 */
  let maxBottom = 0, culprit = "";
  if (main) {
    for (const el of main.querySelectorAll("*")) {
      const r = el.getBoundingClientRect();
      if (r.height < 4 || r.width < 4) continue;
      const cs = getComputedStyle(el);
      if (cs.visibility === "hidden" || cs.display === "none") continue;
      if (cs.position === "fixed") continue;
      if (r.bottom > maxBottom) {
        maxBottom = r.bottom;
        culprit = (typeof el.className === "string" ? el.className : "").slice(0, 44) || el.tagName;
      }
    }
  }
  out.maxBottom = Math.round(maxBottom);
  out.culprit = culprit;
  return JSON.stringify(out);
})()
`;

const SIZES = [[1440, 900], [1280, 800]];

/* A 档：设计上**允许页内滚动**的页面（`docs/design-v2.md` §4.3、`AGENTS.md` §10.1）。
 *
 * 为什么要有这个名单：这三页的溢出是**约定**，不是缺陷。把它们一并判红，
 * 脚本就永远 exit 1 —— 门禁一旦长期红着，人就学会忽略它，等于没有门禁。
 * 这是「假红」的危害，与「假绿」一样致命。
 *
 * 名单只放**已写进文档、有溢出基线**的页面。新页面要进来，先去文档里加基线。 */
const ALLOW_SCROLL = new Set(["/reviews", "/feedback", "/topics"]);

/* 已知未解决：**溢出是真的，但这一轮不修**。守住「不能变得更差」。
 *
 * 为什么不直接放进 ALLOW_SCROLL：那不是"允许"，是"还没修"。混在一起，
 * 下一个看到 `[A档允许]` 的人会以为 `/briefs` 的溢出是设计如此。
 *
 * 为什么不让它一直红：长期红的门禁会被忽略，等于没有。这里改判「不超基线」，
 * 数字涨了就红 —— 这才是它真正该守的东西。
 *
 * 基线来源 `docs/走基线快照.md` 与 2026-12-07 S5 实测。移动基线必须**先说明原因**。 */
const KNOWN_BAD = new Map([
  ["/briefs", { 1440: 99, 1280: 278 }],
]);
const KNOWN_TOLERANCE = 8; // 列表条数偶尔变一条，行高 69 → 放过一条的抖动
const DEFAULT_PAGES = [
  "root", "topics", "search", "library", "knowledge", "reader", "ideas", "graph",
  "experiments", "figures", "qa", "vision", "llm-compare", "agents", "papers",
  "submissions", "achievements", "briefs", "reviews", "feedback", "domain",
  "admin/users", "admin/mentor", "admin/audit-logs",
];

const list = pages.length ? pages : DEFAULT_PAGES;
let bad = 0;
const rows = [];
for (const [w, h] of SIZES) {
  const b = await launch({ width: w, height: h });
  /* 每个视口一个全新浏览器实例，登录态从 member 重新开始 —— 变量必须在这里重置，
   * 否则第二个视口会以为「已经登着 admin」，实际新实例里是 member，
   * 导致 admin 三页被重定向到 /forbidden 而报「导航没落到」。 */
  let currentRole = "member";
  try {
    await b.login(token);

    for (const p of list) {
      const name = p === "root" ? "home" : p;
      const url = p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`;
      /* 按页面角色换账号：admin 三页用学生账号会被重定向到 /forbidden，
       * 那时量到的是 403 页（历史报告里的「全部通过」就是这么来的）。 */
      /* 任何「角色变了」都要重登，包括 admin → member。
       * 只写 `if (role !== "member")` 会让切回成员页时仍带着 admin token ——
       * 表现为导航停在上一页（2026-12-07 实测：/domain 停在 /admin/audit-logs）。 */
      const role = roleFor(p === "root" ? "/" : `/${p}`);
      if (role !== currentRole) {
        await b.login(role === "member" ? token : await tokenFor(role));
        currentRole = role;
      }
      /* expect：root 落在 `/`，其余落在自己的路径。对不上就抛，不猜。 */
      await b.goto(url, 4600, { expect: p === "root" ? "/" : `/${p}` });
      await b.evaluate(`(() => { const btn = document.querySelector(".onboard__close"); if (btn) btn.click(); return 1; })()`);

      let r;
      try {
        r = JSON.parse(await b.evaluate(CHECK, { awaitPromise: false }));
      } catch {
        r = { pageV: -1, pageH: -1, mainV: -1, mainH: -1, vh: 0 };
        console.log(`? ${w}x${h}  ${name.padEnd(16)} 取数失败`);
        bad++;
        continue;
      }
      const overV = r.pageV > 2 || r.mainV > 2;
      const overH = r.pageH > 2 || r.mainH > 2;
      const path = `/${p}`;
      const allowed = ALLOW_SCROLL.has(path);
      const kb = KNOWN_BAD.get(path);
      const known = kb !== undefined && r.mainV <= (kb[w] ?? 0) + KNOWN_TOLERANCE;
      let flag = "✓";
      let note = "";
      if (overV || overH) {
        if (allowed) {
          flag = "·"; // A 档：溢出是约定，不计入失败
          note = "  [A档允许]";
        } else if (known) {
          flag = "!"; // 已知未解决，未超基线
          note = `  [已知未解决，基线 ${kb[w]} +≤${KNOWN_TOLERANCE}]`;
        } else {
          flag = "✗";
          note = kb !== undefined ? `  [✗ 超过基线 ${kb[w]}]` : "";
          bad++;
        }
      }
      rows.push({ w, h, name, ...r, over: overV || overH, allowed });
      console.log(
        `${flag} ${w}x${h}  ${name.padEnd(16)} 页=${String(r.pageV).padStart(4)} 主区=${String(r.mainV).padStart(4)} ` +
        `横=${String(r.pageH).padStart(2)} 末底=${r.maxBottom}/${r.vh}  ${r.culprit || ""}` +
        note,
      );
    }
  } finally {
    await b.close();
  }
}

const allowedCount = rows.filter((r) => r.over && r.allowed).length;
const knownCount = rows.filter((r) => r.over && !r.allowed && KNOWN_BAD.has(`/${r.name}`)).length;
console.log(
  bad === 0
    ? `\n✓ 通过（${list.length} 页 × 2 档）：B 档 0 溢出` +
      (allowedCount ? `；A 档 ${allowedCount} 处页内滚动（约定）` : "") +
      (knownCount ? `；已知未解决 ${knownCount} 处未超基线（! 标记，见 KNOWN_BAD）` : "")
    : `\n✗ ${bad} 处溢出（A 档 ${allowedCount} 处已放行，已知 ${knownCount} 处）`,
);
process.exitCode = bad === 0 ? 0 : 1;
