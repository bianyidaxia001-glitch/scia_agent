/**
 * L3-2 收尾：逐页量「首屏有没有数字」。
 *
 * ## 为什么不靠读代码判断
 *
 * "这页有没有计数" 有三种藏法：页头 hint 里带数字、工具栏里带数字、
 * 左轴里带数字（轴—面页面）。静态 grep 只能看到 `{{ total }}` 这种写法，
 * 看不到被拼进字符串的 `共 3 篇`。
 *
 * 而 L3-2 的判据是**用户第一眼看到什么** —— 那就直接量渲染后的文本。
 *
 * ## 量什么
 *
 * ① `.page-shell__stats` 是否存在且非空 —— 已接 StatLine 的页
 * ② 页头整块（`.page-head` / `.axis-head` / `.tool-bar`）可见文本里的数字个数
 * ③ 左轴（`.axis-rail`）文本里的数字个数 —— 轴里已有读数就不该再加
 *
 * 输出一行一页。**不做断言** —— 这一轮是测量，判断留给人。
 *
 * ## ⚠️ 两个自己踩过的坑（都是测量假象，不是页面错）
 *
 * ① **等太短会读到上一页的读数。** 工作台切视图是 `:key` 重新挂载，
 *    700ms 时旧视图的 DOM 还在，于是把「写作·成果」误报成已接 StatLine。
 *    导航后等 1300ms 才稳。
 * ② **`?view=` 的 key 写错会静默回落到第一个视图。** 这里原来写的是
 *    `view=achievement`（真实 key 是 `output`），于是「写作·成果」这一行
 *    实际读的是**综述视图**，看着像"成果页也有读数"。地址现在一并打出来
 *    （`@/write?view=...`），一眼能看出跳没跳到。
 *
 * 两条都指向同一件事：**测量工具说谎比页面错更糟**，它会指挥人去改对的地方。
 *
 * 用法：node _工作区/_tool/_probe-stats.mjs <token>
 */
import { launch, sleep } from "./_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) {
  console.error("用法：node _工作区/_tool/_probe-stats.mjs <token>");
  process.exit(2);
}
const BASE = "http://127.0.0.1:8000";

const PAGES = [
  ["/", "工作台"],
  ["/material", "材料·列表"],
  ["/material?view=read", "材料·阅读"],
  ["/material?view=ask", "材料·提问"],
  ["/material?view=note", "材料·笔记"],
  ["/ideate", "构思·选题"],
  ["/ideate?view=plan", "构思·方案"],
  ["/ideate?view=discuss", "构思·讨论"],
  ["/verify", "验证·实验"],
  ["/verify?view=figure", "验证·绘图"],
  ["/write", "写作·综述"],
  ["/write?view=paper", "写作·论文"],
  ["/write?view=submit", "写作·投稿"],
  ["/write?view=output", "写作·成果"],
  ["/feedback", "消息"],
  ["/search", "检索（独立入口）"],
  ["/knowledge", "知识库"],
  ["/graph", "图谱"],
  ["/briefs", "简报"],
  ["/admin/users", "会员审核"],
  ["/admin/mentor", "导师工作台"],
  ["/admin/audit-logs", "审计日志"],
];

const b = await launch({ width: 1440, height: 900 });
await b.login(TOKEN, { skin: "paper" });

const rows = [];
for (const [url, name] of PAGES) {
  await b.goto(BASE + url, 1400);
  /* 1300ms 而不是 700：工作台切视图是 `:key` 重新挂载，旧视图的 DOM 会先留着。
     700ms 时读到过「上一页的读数」，把 `写作·成果` 误报成已接 StatLine ——
     而它其实没有。这类"测量工具自己错"比页面错更糟，它指挥人去改对的地方。
     （本项目头号缺陷类型的变体，2026-12-12 实测踩到。） */
  await sleep(1300);
  const r = await b.evaluate(`(() => {
    const dig = (el) => {
      if (!el) return null;
      const t = (el.innerText || "").replace(/\\s+/g, " ").trim();
      return { n: (t.match(/\\d+/g) || []).length, text: t.slice(0, 100) };
    };
    const head = document.querySelector(".page-head, .axis-head, .tool-bar");
    const rail = document.querySelector(".axis-rail");
    const stats = document.querySelector(".page-shell__stats");
    return {
      head: dig(head),
      rail: dig(rail),
      hasStats: Boolean(stats) && (stats.innerText || "").trim().length > 0,
      statsText: stats ? (stats.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 40) : "",
      href: location.pathname + location.search + "  #" + document.querySelectorAll("h1").length,
      h1: (document.querySelector("h1")?.innerText || "").trim(),
    };
  })()`);
  rows.push({ name, url, ...r });
  const flag = r.hasStats ? "STAT" : r.head && r.head.n > 0 ? "num" : "0";
  console.log(
    `${flag.padEnd(4)} ${name.padEnd(13)} head:${String(r.head ? r.head.n : "-").padEnd(2)}` +
      ` rail:${String(r.rail ? r.rail.n : "-").padEnd(2)} @${r.href} | ${(r.hasStats ? "[读数] " + r.statsText + " ‖ " : "") + (r.head?.text || r.h1 || "").slice(0, 52)}`,
  );
}

console.log("\n--- 无数字且未接 StatLine ---");
for (const r of rows) {
  if (!r.hasStats && (!r.head || r.head.n === 0)) console.log(`  ${r.name.padEnd(14)} ${r.url}`);
}

await b.close();
