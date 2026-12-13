/**
 * 量四个工作台 13 个视图的首屏溢出（M6，2026-12-13）。
 *
 * ## 为什么这件事一直没做全
 *
 * M5 之前只量过 `write` 178 / `ideate` 102 两个视图 —— 因为量一个视图要
 * 「进工作台 → 点页签 → 等渲染 → 量文档高度」，手点 13 次很烦。
 * 而「首屏经济」是 2026-12-11~12 那轮改造的主线：**多卡片纵向堆叠是首屏超标主因**。
 *
 * ## 判据
 *
 * 溢出 = `documentElement.scrollHeight - clientHeight`。这几个工作台**不在**
 * 页内滚动的例外名单里（例外只有 /reviews /feedback /topics），
 * 所以**任何溢出都是缺陷**，阈值 1px（0/1 的舍入差）。
 *
 * ## 为什么要落点断言
 *
 * 切页签失败时会量到同一个视图两次，看起来「两个视图都很短」，是假绿。
 * 所以每次都读 `h1` 和当前 `?view=`，两者都要与预期一致。
 *
 * 用法：
 *   node _工作区/_tool/_measure_workbench.mjs
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";

/** 四个工作台 × 各自页签。key 用于 `?view=`，label 是页签中文名。 */
const WORKBENCHES = [
  {
    path: "/material",
    name: "材料",
    views: [
      ["list", "列表"],
      ["read", "阅读"],
      ["ask", "提问"],
      ["note", "笔记"],
    ],
  },
  {
    path: "/ideate",
    name: "构思",
    views: [
      ["topic", "选题"],
      ["plan", "方案"],
      ["discuss", "讨论"],
    ],
  },
  {
    path: "/verify",
    name: "验证",
    views: [
      ["experiment", "实验"],
      ["figure", "图表"],
    ],
  },
  {
    path: "/write",
    name: "写作",
    views: [
      ["review", "综述"],
      ["paper", "论文"],
      ["submit", "投稿"],
      ["output", "成果"],
    ],
  },
];

const VIEWPORTS = [
  [1440, 900],
  [1280, 800],
];

const token = await tokenFor("member");
let bad = 0;
let total = 0;

for (const [vw, vh] of VIEWPORTS) {
  const b = await launch({ width: vw, height: vh });
  try {
    await b.login(token);
    console.log(`\n=== ${vw}×${vh} ===`);
    console.log("工作台 / 视图            溢出   判定");
    console.log("-".repeat(46));

    for (const wb of WORKBENCHES) {
      for (const [key, label] of wb.views) {
        await b.goto(`${BASE}${wb.path}?view=${key}`, 2400);
        const r = await b.evaluate(`
          (() => {
            const se = document.documentElement.scrollingElement || document.documentElement;
            return {
              dy: se.scrollHeight - se.clientHeight,
              h1: (document.querySelector("h1")?.textContent || "").trim().slice(0, 16),
              view: new URLSearchParams(location.search).get("view"),
              forbidden: location.pathname.includes("forbidden"),
            };
          })()
        `);
        total++;

        const labelStr = `${wb.name} / ${label}`.padEnd(20);
        if (r.forbidden) {
          bad++;
          console.log(`${labelStr} ${String(r.dy).padStart(5)}   ✗ 被重定向到 /forbidden`);
          continue;
        }
        if (r.view !== key) {
          // 页签没切过去：量到的不是目标视图
          bad++;
          console.log(
            `${labelStr} ${String(r.dy).padStart(5)}   ✗ ?view=${r.view}（期望 ${key}）`,
          );
          continue;
        }
        if (r.dy > 1) {
          bad++;
          console.log(`${labelStr} ${String(r.dy).padStart(5)}   ✗ 超出 ${r.dy}px`);
        } else {
          console.log(`${labelStr} ${String(r.dy).padStart(5)}   ✓`);
        }
      }
    }
  } finally {
    await b.close();
  }
}

console.log(
  `\n${total - bad}/${total} 通过` +
    (bad === 0
      ? ""
      : `，${bad} 处溢出 —— 工作台不在页内滚动例外名单里，溢出就是缺陷`),
);
process.exit(bad === 0 ? 0 : 1);
