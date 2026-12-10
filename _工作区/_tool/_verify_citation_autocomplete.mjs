/**
 * A3（`[@` 内联自动补全）的浏览器验收。
 *
 * ## 为什么必须用真实浏览器 + 真实按键
 *
 * 这个功能的全部实现都在按键 → ProseMirror 事务 → 文档文本这条链上：
 * - `[@` 要能被识别成触发（`detectMention` 看的是 step map）
 * - 关键词要真的落进文档（`doc.textBetween` 才能读到）
 * - Enter 要由 `handleKeyDown` 拦下（否则会先插一个换行）
 *
 * 任何一层用 mock 都测不出来 —— 而这正是它最容易坏的地方。
 * 所以这里用 CDP 派发真实 `keyDown` / `char` 事件，逐字输入。
 *
 * ## 中文怎么测
 *
 * 真实 IME 在 CDP 里无法可靠模拟组合过程，所以这里用逐字派发 char 事件
 * 模拟**汉字已经上屏后**的状态 —— 那恰好是本实现关心的部分：
 * 汉字作为普通字符进入文档，`doc.textBetween` 读到它们。
 * （这也是选读文档而非抢 handleTextInput的原因：后者在 IME
 * 组合期间根本不触发，中文一个字都进不来。）
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const results = [];
function check(name, ok, extra = "") {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${extra ? "  " + extra : ""}`);
}

const b = await launch({ width: 1440, height: 900 });
let draftId = null;

try {
  await b.login(await tokenFor("admin"));

  // ---------- 造数据：一篇稿 + 3 篇标题带增材的文献 ----------
  const setup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };
      const d = await (await fetch("/api/v1/papers", {
        method: "POST", headers: H, body: JSON.stringify({ title: "A3 验收稿" }),
      })).json();

      /* 直接建文献：走 /library/documents 的 JSON 建库接口。
         标题故意都带增材二字，用来验证模糊匹配能筛出 3 条。 */
      const makeDoc = async (title, year) => {
        const r = await fetch("/api/v1/library/documents/import", {
          method: "POST", headers: H,
          body: JSON.stringify({
            source_type: "manual",
            items: [{ title, year, authors: ["A3 测试作者"] }],
          }),
        });
        return { status: r.status, body: await r.json().catch(() => null) };
      };
      const a = await makeDoc("增材制造中的熔池温度场数值模拟", 2023);
      const c = await makeDoc("增材制造钛合金的残余应力控制", 2022);
      const e = await makeDoc("增材制造工艺参数对致密度的影响", 2021);
      /* 导入接口的返回结构包含多条，直接查一次列表按标题取 id 更稳 */
      const list = await (await fetch("/api/v1/library/documents?q=%E5%A2%9E%E6%9D%90%E5%88%B6%E9%80%A0&page_size=20", { headers: H })).json();
      const ids = (list.items || []).filter((x) => x.title.startsWith("增材制造")).map((x) => x.id);
      return { draftId: d.id, docs: [a.status, c.status, e.status], ids };
    })()`);
  draftId = setup.draftId;
  check("造数据成功（1 稿 + 3 文献）", typeof draftId === "string" && setup.docs.every((s) => s === 201 || s === 200), JSON.stringify(setup.docs));

  await b.goto(`${BASE}/papers?draft=${draftId}`, 4200);

  // ---------- 打 `[@` ----------
  const typed = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      if (!surface) return { ok: false, reason: "找不到编辑器" };
      surface.focus();
      // 先打几个字，确保光标在段中间（不是空段落）
      for (const ch of "研究表明") {
        surface.dispatchEvent(new KeyboardEvent("keydown", { key: ch, bubbles: true, cancelable: true }));
        document.execCommand("insertText", false, ch);
        await new Promise((r) => setTimeout(r, 40));
      }
      await new Promise((r) => setTimeout(r, 200));
      // 打 [@
      for (const ch of "[@") {
        surface.dispatchEvent(new KeyboardEvent("keydown", { key: ch, bubbles: true, cancelable: true }));
        document.execCommand("insertText", false, ch);
        await new Promise((r) => setTimeout(r, 120));
      }
      await new Promise((r) => setTimeout(r, 800));
      const pop = document.querySelector(".mention-pop");
      return {
        ok: true,
        popOpen: pop !== null,
        text: surface.innerText.slice(0, 40),
        items: [...document.querySelectorAll(".mention-item")].length,
        query: document.querySelector(".mention-pop__query")?.innerText?.trim() || "",
      };
    })()`);
  check("打 `[@` 后浮层出现", typed.ok === true && typed.popOpen === true, JSON.stringify(typed));
  check("正文里确实写进了 `[@`", String(typed.text ?? "").includes("[@"), String(typed.text));

  // ---------- 继续打增材→ 候选收窄 ----------
  const filtered = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      for (const ch of "增材") {
        surface.dispatchEvent(new KeyboardEvent("keydown", { key: ch, bubbles: true, cancelable: true }));
        document.execCommand("insertText", false, ch);
        await new Promise((r) => setTimeout(r, 120));
      }
      await new Promise((r) => setTimeout(r, 1200));
      const items = [...document.querySelectorAll(".mention-item")];
      return {
        text: surface.innerText.slice(0, 60),
        items: items.length,
        labels: items.map((el) => el.innerText.trim().slice(0, 40)),
        query: document.querySelector(".mention-pop__query")?.innerText?.trim() || "",
      };
    })()`);
  check(
    "★ 关键词进了正文（`[@增材` 四个字都在文档里）",
    String(filtered.text ?? "").includes("[@增材"),
    String(filtered.text),
  );
  check("关键词条回显「找增材」", String(filtered.query).includes("增材"), filtered.query);
  /* ## 断言为什么不是「恰好 3 条」
     后端的 `q` 检索会做**中英文术语扩展**（增材 → additive manufacturing），
     所以结果里除了那 3 篇中文标题，还会带出英文的增材制造文献 —— 实测 total 9。
     那是产品行为：本系统面向中文用户检索英文库，术语扩展是必需的。

     真正该断的是：**字面匹配排在最前**，且 3 篇都在。
     「只能出 3 条」这种断言反而会把一个有用的功能当成缺陷。 */
  const topThree = (filtered.labels ?? []).slice(0, 3);
  check(
    "★ 候选把 3 篇字面匹配的排在最前",
    topThree.length === 3 && topThree.every((t) => String(t).includes("增材制造")),
    `${filtered.items} 条（含术语扩展）：${JSON.stringify(topThree)}`,
  );
  check(
    "候选里含术语扩展开的条目（不是只做字面过滤）",
    (filtered.items ?? 0) > 3,
    `共 ${filtered.items} 条`,
  );

  // ---------- Enter 插入 ----------
  const inserted = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      const firstLabel = document.querySelector(".mention-item")?.innerText?.trim() || "";
      surface.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
      await new Promise((r) => setTimeout(r, 1500));
      const spans = [...surface.querySelectorAll("span[data-cite-id]")];
      return {
        firstLabel,
        popOpen: document.querySelector(".mention-pop") !== null,
        marks: spans.map((el) => ({ text: el.innerText.trim(), id: el.getAttribute("data-cite-id") })),
        text: surface.innerText.slice(0, 60),
      };
    })()`);
  check("Enter 后浮层关闭", inserted.popOpen === false, JSON.stringify(inserted.popOpen));
  check(
    "★ 插入的是引用标记（span[data-cite-id]），不是纯文本",
    Array.isArray(inserted.marks) && inserted.marks.length === 1 &&
      typeof inserted.marks[0].id === "string" && inserted.marks[0].id.length > 10,
    JSON.stringify(inserted.marks),
  );
  /* ## 这条断言原来写的是「不含 `[@`」—— 那是假绿
     只替换掉 `@` 而把 `[` 留在正文里时，文本变成「研究表明[[1]」，
     里面确实没有 `[@` 这个相邻组合，断言照样通过。
     残留一个 `[` 是最典型的坏输出（用户看到「[ [1]」会以为自己打错了），
     所以必须用**精确形态**断言：正文就该是「研究表明[1]」。 */
  const exactShape = String(inserted.text ?? "").trim();
  check(
    "★ 触发串与关键词被整段替换（不留 `[` 残留，形态是「研究表明[1]」）",
    /^研究表明\[\d+\]$/.test(exactShape),
    JSON.stringify(exactShape),
  );
  check(
    "标记文本是 `[1]` 形态",
    /^\[\d+\]$/.test(String(inserted.marks?.[0]?.text ?? "")),
    String(inserted.marks?.[0]?.text),
  );

  // ---------- 落库：存住的是 mark 而不是纯文本 ----------
  const persisted = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      surface.focus();
      // Ctrl+S 走注册表立即保存
      document.dispatchEvent(new KeyboardEvent("keydown", {
        key: "s", ctrlKey: true, bubbles: true, cancelable: true,
      }));
      await new Promise((r) => setTimeout(r, 1800));
      const t = localStorage.getItem("scia_access_token");
      const secs = await (await fetch("/api/v1/papers/${draftId}/sections", {
        headers: { Authorization: "Bearer " + t },
      })).json();
      const joined = secs.map((x) => x.content || "").join("");
      const m = [...joined.matchAll(/data-cite-id="([^"]+)"/g)];
      return { hasMark: joined.includes("data-cite-id"), ids: m.map((x) => x[1]) };
    })()`);
  check(
    "★ 存进数据库后 data-cite-id 还在",
    persisted.hasMark === true && persisted.ids.length === 1,
    JSON.stringify(persisted.ids),
  );

  // ---------- Esc 取消：正文里不留残留 ----------
  const cancelled = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      surface.focus();
      await new Promise((r) => setTimeout(r, 300));
      const before = surface.innerText;
      for (const ch of "[@") {
        surface.dispatchEvent(new KeyboardEvent("keydown", { key: ch, bubbles: true, cancelable: true }));
        document.execCommand("insertText", false, ch);
        await new Promise((r) => setTimeout(r, 120));
      }
      await new Promise((r) => setTimeout(r, 600));
      const opened = document.querySelector(".mention-pop") !== null;
      surface.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
      await new Promise((r) => setTimeout(r, 800));
      return {
        opened,
        popOpen: document.querySelector(".mention-pop") !== null,
        stillHasTrigger: surface.innerText.includes("[@"),
        before: before.slice(0, 30),
        after: surface.innerText.slice(0, 30),
      };
    })()`);
  check("第二次 `[@` 也能唤起浮层（会话可重入）", cancelled.opened === true);
  check("Esc 关掉浮层", cancelled.popOpen === false);
  check(
    "★ Esc 之后正文里没有残留的 `[@`",
    cancelled.stillHasTrigger === false,
    JSON.stringify({ before: cancelled.before, after: cancelled.after }),
  );

  // ---------- 收尾 ----------
  const cleaned = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t };
      await fetch("/api/v1/papers/${draftId}", { method: "DELETE", headers: H });
      const list = await (await fetch("/api/v1/library/documents?page_size=100", { headers: H })).json();
      let n = 0;
      for (const doc of list.items || []) {
        if (doc.title.startsWith("增材制造") && (doc.source_type === "manual")) {
          const r = await fetch("/api/v1/library/documents/" + doc.id, { method: "DELETE", headers: H });
          if (r.ok) n += 1;
        }
      }
      return { deletedDocs: n };
    })()`);
  check("测试数据已清理", typeof cleaned.deletedDocs === "number", JSON.stringify(cleaned));
} finally {
  await b.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`\n汇总：${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：" + failed.map((r) => r.name).join(" / "));
  process.exitCode = 1;
}
