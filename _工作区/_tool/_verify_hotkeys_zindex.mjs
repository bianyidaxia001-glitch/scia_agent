/**
 * G2（快捷键）+ G3（浮层层级）的浏览器验收。
 *
 * 层级不靠「截图看谁盖住谁」判断 —— 那在缩略图上看不出来，而且
 * 两个浮层同时出现在同一处需要构造巧合。改为读 `getComputedStyle`
 * 拿真实 z-index，再断言**排序**。这是确定性的。
 *
 * 快捷键走真实页面：真按 Ctrl+K（焦点在搜索框里）、真按 Ctrl+S。
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";

const results = [];
function check(name, ok, extra = "") {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${extra ? "  " + extra : ""}`);
}

const b = await launch({ width: 1440, height: 900 });
let draftId = null;

try {
  await b.login(await tokenFor("admin"));

  // ---------- G3：层级变量的实际取值 ----------
  await b.goto(`${BASE}/library`, 3600);

  const z = await b.evaluate(`
    (() => {
      const read = (name) =>
        getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      const order = ["--z-base", "--z-raised", "--z-sticky", "--z-widget",
                     "--z-widget-hint", "--z-popover", "--z-popover-mask",
                     "--z-command", "--z-menu"];
      const out = {};
      for (const n of order) out[n] = read(n);
      return out;
    })()`);

  check("九个层级变量都已定义", Object.values(z).every((v) => v !== ""), JSON.stringify(z));

  const num = (name) => Number(z[name]);
  check("页内层级 < 挂件（1 < 2000）", num("--z-base") < num("--z-widget"), `${z["--z-base"]} < ${z["--z-widget"]}`);
  check(
    "引用卡片在挂件之上（2600 > 2000）",
    num("--z-popover") > num("--z-widget"),
    `${z["--z-popover"]} > ${z["--z-widget"]}`,
  );
  check(
    "命令面板在引用卡片之上（2900 > 2600）",
    num("--z-command") > num("--z-popover"),
    `${z["--z-command"]} > ${z["--z-popover"]}`,
  );
  check(
    "★ 右键菜单最高（3000 > 2900 > 2600）",
    num("--z-menu") > num("--z-command") && num("--z-menu") > num("--z-popover"),
    `${z["--z-menu"]} 最高`,
  );
  check(
    "卡片的遮罩刚好比卡片低 1（不然点不到卡片上的按钮）",
    num("--z-popover") - num("--z-popover-mask") === 1,
    `${z["--z-popover-mask"]} → ${z["--z-popover"]}`,
  );

  // 右键菜单组件真的用上了变量
  const menuZ = await b.evaluate(`
    (() => {
      // 让菜单出现：右键点第一行
      const row = document.querySelector(".el-table__row") || document.querySelector("tbody tr");
      if (!row) return { rowFound: false };
      row.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 300, clientY: 300 }));
      return { rowFound: true };
    })()`);
  await new Promise((r) => setTimeout(r, 500));

  const menuComputed = await b.evaluate(`
    (() => {
      const el = document.querySelector(".row-context-menu") ||
                 [...document.querySelectorAll("div")].find((d) => {
                   const s = getComputedStyle(d);
                   return s.position === "fixed" && Number(s.zIndex) >= 2900;
                 });
      if (!el) return { found: false };
      return { found: true, className: el.className, z: getComputedStyle(el).zIndex };
    })()`);
  check(
    "右键菜单实际 z-index 解析成 3000（变量生效）",
    menuComputed.found && menuComputed.z === "3000",
    JSON.stringify(menuComputed),
  );

  /* 硬编码普查不在这里做：浏览器里遍历 styleSheets 会把 Element Plus 自己的
     `.el-overlay` / `.el-popper` / `.el-loading-mask` 全算进来（它们的 2000
     不归我们管，永远不可能清零）。这条改由 `npm run verify:zindex` 静态校验
     我们自己的源码 —— 见本次提交的 scripts/verify-zindex.mjs。 */
  check("硬编码普查交给 verify:zindex 静态校验（本条仅提示）", true, "见 npm run verify:zindex");

  // ---------- G2：Ctrl+K 在输入框里也生效 ----------
  await b.goto(`${BASE}/library`, 3200);
  const ctrlK = await b.evaluate(`
    (async () => {
      const input = document.querySelector("input[type='text'], input:not([type])") ||
                    document.querySelector("input");
      if (!input) return { ok: false, reason: "找不到输入框" };
      input.focus();
      const focusedTag = document.activeElement?.tagName;
      document.dispatchEvent(new KeyboardEvent("keydown", {
        key: "k", ctrlKey: true, bubbles: true, cancelable: true,
      }));
      await new Promise((r) => setTimeout(r, 600));
      const palette = document.querySelector(".gsearch");
      const visible = palette !== null && getComputedStyle(palette).display !== "none";
      return { ok: true, focusedTag, visible, hasPalette: palette !== null };
    })()`);
  check("焦点在输入框时按 Ctrl+K 仍唤起命令面板", ctrlK.ok && ctrlK.visible, JSON.stringify(ctrlK));

  // 关掉面板
  await b.evaluate(`document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }))`);
  await new Promise((r) => setTimeout(r, 400));

  // ---------- G2：Ctrl+S 在论文页只在有稿时生效 ----------
  const setup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };
      const d = await (await fetch("/api/v1/papers", {
        method: "POST", headers: H, body: JSON.stringify({ title: "G2 快捷键验收" }),
      })).json();
      return d.id;
    })()`);
  draftId = setup;
  await b.goto(`${BASE}/papers?draft=${draftId}`, 4200);

  // Ctrl+S 在没有改动时给「没有未保存的改动」提示
  const ctrlS = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      if (!surface) return { ok: false, reason: "找不到编辑器" };
      surface.focus();
      const prevented = [];
      const spy = (e) => prevented.push(e.defaultPrevented);
      document.addEventListener("keydown", spy, true);
      document.dispatchEvent(new KeyboardEvent("keydown", {
        key: "s", ctrlKey: true, bubbles: true, cancelable: true,
      }));
      await new Promise((r) => setTimeout(r, 800));
      document.removeEventListener("keydown", spy, true);
      const msg = document.querySelector(".el-message")?.innerText?.trim() || "";
      return { ok: true, msg, prevented };
    })()`);
  check(
    "正文（contenteditable）里按 Ctrl+S 有反馈",
    ctrlS.ok && (ctrlS.msg.includes("没有未保存") || ctrlS.msg.includes("已保存")),
    JSON.stringify(ctrlS),
  );

  /* 打字后 Ctrl+S 必须**先于**防抖落库。
     ## 为什么检查点要卡在 400ms
     防抖是 800ms。如果在 1200ms 才查数据库，那**防抖自己也会存进去** ——
     于是「Ctrl+S 生效」与「Ctrl+S 没生效但防抖救了」两种情况的观察结果相同，
     这条断言就是假绿（B1 那次验收里我已经犯过一次同类错误）。
     所以：打字 → 等 150ms 让 Tiptap 的 mutation observer 落地 →
     按 Ctrl+S → 等 400ms（总耗时 550ms，防抖还没到）→ 查库。 */
  const ctrlSSaves = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      surface.focus();
      document.execCommand("insertText", false, "快捷键保存测试");
      // 等 Tiptap 的 DOM observer 把这次编辑转成 transaction
      await new Promise((r) => setTimeout(r, 150));
      const dirtyBefore = document.querySelector(".save-state")?.innerText?.trim() || "";
      document.dispatchEvent(new KeyboardEvent("keydown", {
        key: "s", ctrlKey: true, bubbles: true, cancelable: true,
      }));
      // 400ms 后查：距按键只过了 400ms，防抖（800ms）还没触发
      await new Promise((r) => setTimeout(r, 400));
      const t = localStorage.getItem("scia_access_token");
      const secs = await (await fetch("/api/v1/papers/${draftId}/sections", {
        headers: { Authorization: "Bearer " + t },
      })).json();
      const joined = secs.map((s) => s.content || "").join(" | ");
      return {
        dirtyBefore,
        savedBeforeDebounce: joined.includes("快捷键保存测试"),
        msg: document.querySelector(".el-message")?.innerText?.trim() || "",
      };
    })()`);
  check(
    "打字后状态条显示「有改动未保存」",
    ctrlSSaves.dirtyBefore.includes("未保存") || ctrlSSaves.dirtyBefore.includes("保存中"),
    ctrlSSaves.dirtyBefore,
  );
  check(
    "★ Ctrl+S 在 800ms 防抖之前就落库了（证明是快捷键存的，不是防抖兜的）",
    ctrlSSaves.savedBeforeDebounce === true,
    JSON.stringify(ctrlSSaves),
  );

  // ---------- 收尾 ----------
  const cleaned = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const r = await fetch("/api/v1/papers/${draftId}", {
        method: "DELETE", headers: { Authorization: "Bearer " + t },
      });
      return r.status;
    })()`);
  check("测试稿已删除", cleaned === 200 || cleaned === 204, String(cleaned));
} finally {
  await b.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`\n汇总：${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：" + failed.map((r) => r.name).join(" / "));
  process.exitCode = 1;
}
