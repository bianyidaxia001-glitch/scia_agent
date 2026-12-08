/**
 * 视觉异常审计 v2 —— 用 `elementFromPoint` 做遮挡检测，避免 v1 的误报。
 *
 * ## v1 错在哪
 *
 * v1 用「两个文字元素矩形相交 >30%」判重叠。但 `.draft-row__title` 有
 * `padding-right: 34px`，正好是给「删除」按钮**预留**的位置 —— 边框盒相交是设计，
 * 不是缺陷。同理 el-table 的固定列副本、`.sr-only` 的裁剪技巧、跳过链接的
 * `left: -9999px` 全都会被 v1 误判。v1 报了 75 个 P1，几乎全是假的。
 *
 * ## v2 的判据
 *
 * **遮挡**：取文字元素矩形内的若干采样点，调 `elementFromPoint`。
 * 命中的元素若不在「它自己 / 它的祖先 / 它的后代」里，说明被别的东西盖住了。
 * 这个判据天然忽略 padding 与 z-index 推理，只问「用户能不能看到这段字」。
 *
 * **排除**：
 * - `.sr-only` / `.skip-to-content` / `[aria-hidden]` 内的装饰
 * - 祖先有 `overflow: hidden|auto|scroll` 的（被裁是设计，用户滚得到）
 * - `opacity < 0.05`（隐藏态按钮）
 *
 * **文字被裁**：`scrollWidth > clientWidth + 2` 且没有 ellipsis 且没有 line-clamp。
 *
 * **控件高度**：只看**直接兄弟**控件，且排除嵌套（input 在 input-number 里那种）。
 */
import { launch, sleep } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const PAGES = [
  ["/", "工作台"], ["/topics", "选题"], ["/search", "检索"], ["/library", "文献库"],
  ["/knowledge", "知识库"], ["/reader", "精读"], ["/ideas", "研究方案"], ["/graph", "知识图谱"],
  ["/experiments", "实验记录"], ["/figures", "科研绘图"], ["/qa", "知识库问答"],
  ["/vision", "配图理解"], ["/llm-compare", "大模型对比"], ["/agents", "多智能体"],
  ["/papers", "论文"], ["/submissions", "投稿"], ["/achievements", "成果"],
  ["/briefs", "简报"], ["/reviews", "综述"], ["/feedback", "反馈"], ["/domain", "领域知识"],
];

const PROBE = String.raw`
(() => {
  const issues = [];
  const VW = document.documentElement.clientWidth;
  const R = (e) => e.getBoundingClientRect();
  const cs = (e) => getComputedStyle(e);
  const path = (e) => {
    const p = [];
    let n = e;
    for (let i = 0; i < 3 && n && n.nodeType === 1; i++) {
      let s = n.tagName.toLowerCase();
      const c = typeof n.className === "string" ? n.className.trim().split(/\s+/)[0] : "";
      if (c) s += "." + c;
      p.unshift(s);
      n = n.parentElement;
    }
    return p.join(" > ");
  };
  const txt = (e) => (e.innerText || "").trim().slice(0, 30);
  const hidden = (e) => {
    const er = R(e);
    let n = e;
    while (n && n !== document.body) {
      const c = cs(n);
      if (parseFloat(c.opacity) < 0.05) return "opacity";
      if (c.visibility === "hidden") return "visibility";
      if (n.classList && (n.classList.contains("sr-only") || n.classList.contains("skip-to-content"))) return "sr";
      /* 祖先裁切只在「元素真的落在祖先框外」时才算隐藏。
       * 不能一见 overflow:hidden 就排除 —— 主内容区自己就有 overflow，
       * 那样会把整页排除掉（v2 第一版实测只剩 26 个节点）。 */
      if (n !== e && c.overflow !== "visible" && c.overflow !== "") {
        const nr = R(n);
        const fullyOut = er.bottom <= nr.top + 1 || er.top >= nr.bottom - 1 ||
                         er.right <= nr.left + 1 || er.left >= nr.right - 1;
        if (fullyOut) return "clipped-ancestor";
      }
      n = n.parentElement;
    }
    return null;
  };
  const visible = (e) => {
    if (!e.offsetParent && cs(e).position !== "fixed") return false;
    const r = R(e);
    if (r.width < 6 || r.height < 6) return false;
    if (r.bottom < 0 || r.top > window.innerHeight) return false;
    return hidden(e) === null;
  };

  const all = [...document.querySelectorAll("body *")].filter(visible);
  const leaves = all.filter((e) => {
    if ([...e.children].some((k) => (k.innerText || "").trim())) return false;
    return (e.innerText || "").trim().length >= 2;
  });

  /* 1. 遮挡检测：elementFromPoint */
  let occ = 0;
  for (const e of leaves) {
    if (occ >= 10) break;
    const r = R(e);
    const pts = [
      [r.left + r.width / 2, r.top + r.height / 2],
      [r.left + 4, r.top + r.height / 2],
      [r.right - 4, r.top + r.height / 2],
    ].filter(([x, y]) => x > 0 && x < VW && y > 0 && y < window.innerHeight);
    let covered = 0;
    let byEl = null;
    for (const [x, y] of pts) {
      const hit = document.elementFromPoint(x, y);
      if (!hit) continue;
      const related = hit === e || e.contains(hit) || hit.contains(e);
      if (!related) { covered++; byEl = hit; }
    }
    if (covered >= 2 && pts.length >= 2) {
      occ++;
      issues.push({
        kind: "occluded", sev: "P1",
        detail: covered + "/" + pts.length + " 个采样点被盖",
        at: path(e), text: txt(e),
        by: byEl ? path(byEl) + " «" + txt(byEl) + "»" : null,
      });
    }
  }

  /* 2. 文字被裁（无省略号、无 line-clamp） */
  for (const e of leaves) {
    const c = cs(e);
    if (c.textOverflow === "ellipsis") continue;
    if (c.webkitLineClamp && c.webkitLineClamp !== "none") continue;
    if (c.overflow === "visible") continue;
    if (e.scrollWidth > e.clientWidth + 2 && e.clientWidth > 20) {
      issues.push({
        kind: "text-clipped", sev: "P2",
        detail: "裁 " + (e.scrollWidth - e.clientWidth) + "px",
        at: path(e), text: txt(e),
      });
    }
  }

  /* 3. 控件高度：只看同一父容器里的直接兄弟控件 */
  for (const parent of [...document.querySelectorAll("body *")].filter(visible)) {
    const kids = [...parent.children].filter((k) => {
      if (!visible(k)) return false;
      const t = k.tagName.toLowerCase();
      return t === "button" || t === "input" || k.classList.contains("el-button") ||
             k.classList.contains("el-select") || k.classList.contains("el-input") ||
             k.classList.contains("el-checkbox") || k.classList.contains("el-radio-group");
    });
    if (kids.length < 2) continue;
    const hs = kids.map((k) => ({ h: Math.round(R(k).height), t: k.tagName.toLowerCase(), c: (typeof k.className === "string" ? k.className : "").split(" ")[0] }));
    const spread = Math.max(...hs.map((x) => x.h)) - Math.min(...hs.map((x) => x.h));
    if (spread > 4) {
      issues.push({
        kind: "control-height", sev: "P2",
        detail: "差 " + spread + "px（" + hs.map((x) => x.h).join("/") + "）",
        at: path(parent),
        text: hs.map((x) => x.t + "." + x.c).join(" | ").slice(0, 50),
      });
    }
  }

  /* 4. 元素横向溢出父容器（父容器不裁切，说明会视觉外露） */
  for (const e of all) {
    const p = e.parentElement;
    if (!p) continue;
    const pc = cs(p);
    if (pc.overflow !== "visible") continue;
    if (cs(e).position === "absolute" || cs(e).position === "fixed") continue;
    const er = R(e), pr = R(p);
    if (pr.width < 40) continue;
    const over = Math.max(er.right - pr.right, pr.left - er.left);
    if (over > 6) {
      issues.push({
        kind: "spill-out", sev: "P2",
        detail: "横向超出父级 " + Math.round(over) + "px",
        at: path(e), text: txt(e),
      });
    }
  }

  return { issues, vw: VW, nodes: all.length };
})()
`;

const token = await tokenFor("member");
const results = [];

const SIZES = process.argv[2]
  ? process.argv[2].split(",").map((x) => x.split("x").map(Number))
  : [[1440, 900], [1280, 800]];
for (const [w, h] of SIZES) {
  const b = await launch({ width: w, height: h });
  try {
    await b.login(token);
    for (const [p, label] of PAGES) {
      await b.goto(`${BASE}${p}`, 2600);
      const r = await b.evaluate(PROBE);
      if (r.issues.length) {
        results.push({ size: `${w}×${h}`, p, label, issues: r.issues });
        console.log(`\n### ${label} ${p} [${w}×${h}] 节点 ${r.nodes}`);
        for (const it of r.issues) {
          console.log(`  [${it.sev}] ${it.kind} ${it.detail}${it.at ? " @" + it.at : ""}${it.text ? " «" + it.text + "»" : ""}${it.by ? " 被:" + it.by : ""}`);
        }
      } else {
        console.log(`    OK ${label} [${w}×${h}] 节点 ${r.nodes}`);
      }
    }
  } finally {
    await b.close();
  }
}

const agg = {};
for (const r of results) for (const it of r.issues) {
  agg[it.kind] = agg[it.kind] ?? { P1: 0, P2: 0, P3: 0, pages: new Set() };
  agg[it.kind][it.sev]++;
  agg[it.kind].pages.add(r.label);
}
console.log("\n=== 汇总 ===");
for (const [k, v] of Object.entries(agg)) {
  console.log(`${k.padEnd(16)} P1=${v.P1} P2=${v.P2} 页: ${[...v.pages].join("/")}`);
}
