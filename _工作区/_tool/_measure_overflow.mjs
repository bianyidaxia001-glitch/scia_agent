/**
 * 量「允许页内滚动」的那几页到底溢出多少（M6，2026-12-13）。
 *
 * ## 为什么需要它
 *
 * `_layout_regress.mjs` 判的是「整页不出滚动条」，而 `/reviews` `/feedback` `/topics`
 * 在例外名单里 —— 它们**允许**页内滚动，所以那个脚本对它们永远报通过。
 *
 * 但「允许滚动」不等于「滚多少都行」。基线是明确记过的：
 * 综述 317 / 反馈 694 / 选题 —— 再涨就是又往首屏塞东西了。
 * 这份脚本把那个数**量出来**，涨了就能看见。
 *
 * ## 判据
 *
 * 溢出量 = `documentElement.scrollHeight - clientHeight`。
 * 注意量的是**文档级**滚动，不是某个卡片内部 —— 卡片内部滚动是设计的一部分
 * （`is-scrollable` 那些），不该算进「首屏太长」。
 *
 * 用法：
 *   node _工作区/_tool/_measure_overflow.mjs
 *   node _工作区/_tool/_measure_overflow.mjs --baseline   # 与记录的基线对比
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";

/**
 * 例外名单 + 记录的溢出基线（px）。
 *
 * 基线来源：2026-12-12 清理前的实测（`docs/交接说明_20261212.md` §已知遗留 B）。
 * 阈值 = 基线 + 10%，超过就报「又往首屏塞东西了」。
 */
const PAGES = [
  { path: "/reviews", baseline: 317, label: "综述" },
  { path: "/feedback", baseline: 694, label: "反馈" },
];

const ALLOW_GROWTH = 1.1;
const CHECK_BASELINE = process.argv.includes("--baseline");

// 三档都量：基线 694 不知道是哪档量的，只量一档会得出「已经好了」的错误结论
const VIEWPORTS = [
  [1440, 900],
  [1280, 800],
  [1024, 768],
];

const token = await tokenFor("member");

let over = 0;
for (const [vw, vh] of VIEWPORTS) {
const b = await launch({ width: vw, height: vh });
try {
  await b.login(token);
  console.log(`\n=== ${vw}×${vh} ===`);
  console.log("页面          溢出    基线    判定");
  console.log("-".repeat(50));

  for (const { path, baseline, label } of PAGES) {
    await b.goto(`${BASE}${path}`, 2600);
    const r = await b.evaluate(`
      (() => {
        const se = document.documentElement.scrollingElement || document.documentElement;
        return {
          dy: se.scrollHeight - se.clientHeight,
          ch: se.clientHeight,
          // 落点断言：量到 403 页会得到「溢出 0」，那是**假绿**
          // （_accounts.mjs 的 docstring 记过这个坑：3 页量的根本不是那个页面）
          h1: (document.querySelector("h1")?.textContent || "").trim().slice(0, 20),
          forbidden: location.pathname.includes("forbidden"),
        };
      })()
    `);
    if (r.forbidden) {
      console.log(`${label.padEnd(8)} ✗ 被重定向到 /forbidden —— 量到的不是目标页`);
      over++;
      continue;
    }

    let verdict = "✓";
    if (!CHECK_BASELINE) {
      verdict = "";
    } else if (r.dy > baseline * ALLOW_GROWTH) {
      verdict = `✗ 涨了 ${r.dy - baseline}px`;
      over++;
    } else if (r.dy < baseline * 0.9) {
      // 变小也是信息：可能内容被砍了，要确认是有意的
      verdict = `↓ 少了 ${baseline - r.dy}px`;
    }

    console.log(
      `${label.padEnd(8)} ${String(r.dy).padStart(7)} ${String(baseline).padStart(7)}    ${verdict}  ${r.h1}`,
    );
  }
} finally {
  await b.close();
}
}

if (CHECK_BASELINE) {
  if (over > 0) {
    console.log(
      `\n${over} 页超出基线 10%。这几页允许滚动，但基线是有原因的 —— ` +
        "涨了说明首屏又塞了东西，先想想能不能挪到页签里。",
    );
    process.exit(1);
  }
  console.log("\n✓ 全部在基线 10% 以内");
}
