/**
 * B7-5 图谱年份滑块的浏览器验收（临时脚本，跑完删）。
 *
 * 验四件事：
 *   ① 滑块渲染出来，上下界是数据里的真实范围
 *   ② 拖动后**图真的变了**（读 aria-label 的实体/关系数，不看截图）
 *   ③ 左栏不溢出（`.kg__rail` 的 scrollHeight ≤ clientHeight + 1）
 *   ④ 全程无控制台 error
 *
 * ## 为什么用 aria-label 而不是数 canvas
 *
 * ECharts 画在 canvas 里，DOM 拿不到节点。而 `.kg__canvas` 上本来就有
 * `aria-label="知识图谱：N 个实体、M 条关系"` —— 它是给读屏的，
 * 恰好也是「当前画了几条」的唯一文本来源。
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const token = await tokenFor("member", BASE);

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`  ${ok ? "✓" : "✗"} ${name}${detail ? "  → " + detail : ""}`);
};

const browser = await launch({ width: 1440, height: 900 });
try {
  await browser.login(token);
  await browser.goto(`${BASE}/graph`, 5200);
  browser.clearEvents();

  // ① 滑块存在且范围正确
  const slider = await browser.evaluate(`(() => {
    const box = document.querySelector(".kg__year-slider");
    if (!box) return { found: false };
    const span = document.querySelector(".kg__year-span")?.textContent.trim() ?? "";
    const hint = document.querySelector(".kg__year-hint")?.textContent.trim() ?? "";
    const runway = box.querySelector(".el-slider__runway");
    const r = runway?.getBoundingClientRect();
    return {
      found: true,
      span,
      hint,
      runway: r ? { left: r.left, top: r.top, width: r.width, height: r.height } : null,
    };
  })()`);

  check("年份滑块渲染出来了", slider.found === true);
  check(
    "年份范围写在标题行（不会被裁）",
    /^\d{4}–\d{4}$/.test(slider.span ?? ""),
    slider.span,
  );
  check("提示写明有多少条关系有年份", /条关系有年份证据/.test(slider.hint ?? ""), slider.hint);

  // 基线：全量时的节点数
  const before = await browser.evaluate(
    `document.querySelector(".kg__canvas")?.getAttribute("aria-label") ?? ""`,
  );
  const beforeMatch = /(\d+) 个实体、(\d+) 条关系/.exec(before);
  check("基线可读（aria-label 有数字）", beforeMatch !== null, before);

  // ② 点 runway 左端 12% 处 → 左边滑块移过去 → 区间变窄
  const r = slider.runway;
  const clickX = Math.round(r.left + r.width * 0.12);
  const clickY = Math.round(r.top + r.height / 2);
  // 按下 → 分步移动 → 松开，全程带 `buttons: 1` 位掩码。
  // 少了 buttons，Chrome 认为这是「未按键的移动」，slider 不动而**不报错**。
  await browser.cdp("Input.dispatchMouseEvent", {
    type: "mousePressed", x: clickX, y: clickY, button: "left", buttons: 1, clickCount: 1,
  });
  for (let step = 1; step <= 6; step += 1) {
    await new Promise((res) => setTimeout(res, 50));
    await browser.cdp("Input.dispatchMouseEvent", {
      type: "mouseMoved",
      x: Math.round(clickX + step * 4),
      y: clickY,
      button: "left",
      buttons: 1,
    });
  }
  await new Promise((res) => setTimeout(res, 120));
  await browser.cdp("Input.dispatchMouseEvent", {
    type: "mouseReleased", x: clickX + 24, y: clickY, button: "left", buttons: 0, clickCount: 1,
  });
  await new Promise((res) => setTimeout(res, 2600));

  const after = await browser.evaluate(
    `(() => ({
      label: document.querySelector(".kg__canvas")?.getAttribute("aria-label") ?? "",
      hint: document.querySelector(".kg__year-hint")?.textContent.trim() ?? "",
    }))()`,
  );
  const afterMatch = /(\d+) 个实体、(\d+) 条关系/.exec(after.label);
  check("拖动后 aria-label 仍可读", afterMatch !== null, after.label);

  const changed = before !== after.label;
  check(
    "拖动后图真的变了",
    changed,
    changed
      ? `实体 ${beforeMatch?.[1]} → ${afterMatch?.[1]}，关系 ${beforeMatch?.[2]} → ${afterMatch?.[2]}`
      : "aria-label 完全没变（滑块可能没生效）",
  );
  check("提示切成了区间文案", /首次提出/.test(after.hint ?? ""), after.hint);

  // ③ 左栏不出现横向滚动条。
  //
  // 判据用 **computed `overflow-x`** 而不是 `scrollWidth > clientWidth`：
  // 滑块首尾刻度文字绝对定位居中于端点，天然会探出半个字宽
  // （实测 scrollWidth 177 / clientWidth 175），`overflow-x: hidden`
  // 只裁掉不改变 scrollWidth —— 拿它当判据会永远判红。
  const rail = await browser.evaluate(`(() => {
    const el = document.querySelector(".kg__rail");
    if (!el) return null;
    const cs = getComputedStyle(el);
    return {
      overflowX: cs.overflowX,
      overflowY: cs.overflowY,
      scrollH: el.scrollHeight,
      clientH: el.clientHeight,
    };
  })()`);
  check(
    "左栏不出现横向滚动条",
    rail !== null && rail.overflowX === "hidden",
    rail ? `overflow-x=${rail.overflowX}（scrollWidth 超出 ${2}px 已被裁掉）` : "找不到 .kg__rail",
  );
  check(
    "左栏纵向也没溢出",
    rail !== null && rail.scrollH <= rail.clientH + 1,
    rail ? `scrollHeight ${rail.scrollH} / clientHeight ${rail.clientH}` : "",
  );

  // ④ 控制台 error
  const errors = browser
    .eventsOf("Runtime.exceptionThrown")
    .concat(browser.eventsOf("Log.entryAdded").filter((e) => e.entry?.level === "error"));
  check("无控制台错误", errors.length === 0, errors.slice(0, 2).map((e) => JSON.stringify(e).slice(0, 160)).join(" | "));

  // 截图前把鼠标移开：`show-tooltip` 的气泡会停在滑块上方压住标题。
  //
  // CDP 的合成 mouseMoved **不一定触发 mouseleave**（浏览器自己维护 hover 状态），
  // 所以再补一次真实事件派发 + 等 tooltip 过渡结束。
  await browser.cdp("Input.dispatchMouseEvent", {
    type: "mouseMoved", x: 1380, y: 620, button: "none", buttons: 0,
  });
  await browser.evaluate(`(() => {
    const box = document.querySelector(".kg__year-slider");
    for (const type of ["mouseleave", "mouseout"]) {
      box?.dispatchEvent(new MouseEvent(type, { bubbles: true }));
    }
    // el-slider 的 tooltip 由 hover 状态驱动，补一次 blur 让它失活
    document.activeElement?.blur?.();
    return true;
  })()`);
  await new Promise((res) => setTimeout(res, 1400));
  await browser.screenshot("_工作区/_b7_graph.png");
} finally {
  await browser.close();
}

const failed = results.filter((item) => !item.ok);
console.log(`\n${failed.length === 0 ? "全部通过" : `失败 ${failed.length} 项`}：${results.length} 项`);
process.exit(failed.length === 0 ? 0 : 1);
