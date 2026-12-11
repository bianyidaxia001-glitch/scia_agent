/**
 * scoped 样式归属校验（C3/C4 踩坑后的机械防线）。
 *
 * ## 为什么需要它
 *
 * 这个坑一次就能耗掉半小时：`<style scoped src="./paper-view.css">` 是
 * **PaperView 独占的**，在里面写 `.library-page` 的样式，**编译不报错、
 * 静态校验全过、`getComputedStyle` 甚至能读出正确值**（如果元素恰好匹配到
 * 别的规则），但页面上的效果就是不出现。
 *
 * 实测经过：C3/C4 的样式写进了 `paper-view.css` → 拖拽高亮、筛选浮层布局
 * 全部静默失效。定位用了三轮（查 DOM class → 查 computed style →
 * 查 `document.styleSheets` 里到底有没有这条规则）。
 *
 * ## 判据
 *
 * 一条简单规则：**某个 `.vue` 文件的 scoped 样式文件（`<style scoped src=...>`）
 * 里出现的顶层选择器，其"看起来属于哪个页面"的前缀必须与该页面一致。**
 *
 * 完全自动判断「属于哪个页面」做不到（选择器是自由文本），所以这里只查
 * **明确跨页**的情况：本文档里维护一张「页面特征类名 → 允许出现在哪个 css」
 * 的表。命中即报错。
 *
 * 它不追求覆盖全部样式，只覆盖**已经踩过的坑**和**最容易被跨页写入的类名**
 * （`.library-*` / `.notes-*` / `.paper-*` 这些带页面名的前缀）。
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = "src";

/**
 * 页面特征类名 → 允许出现的 css 文件（相对 `src/`）。
 *
 * 加新条目时问一句：这个类名是不是只在某一页用？如果是，就登记。
 * 不登记不会报错，但下次跨页写入就没人拦得住。
 */
const OWNERSHIP = {
  ".library-page": ["views/LibraryView.vue"],
  ".lib-projects": ["views/LibraryView.vue"],
  ".filter-pop": ["views/LibraryView.vue"],
  ".notes-body": ["views/NotesView.vue"],
  ".note-card": ["views/NotesView.vue"],
  ".note-block": ["views/NoteDetailView.vue"],
  ".paper-split": ["components/PaperSplitPreview.vue"],
  ".paper-preview": ["components/PaperPreview.vue"],
  ".figure-stage": ["views/FigureView.vue"],
  ".xref-item": ["views/PaperView.vue"],
};

/**
 * 找出所有 `<style scoped src="./x.css">` 的外链样式，返回
 * `css 文件 → 宿主 .vue 文件`。
 *
 * 只处理 `scoped`：非 scoped 的外链是全局的，写跨页样式是**合法**的
 * （`axis.css` 就是这样，`.face-bar` 全站共用）。
 */
function collectScopedCss() {
  const map = new Map(); // css 路径 → vue 路径
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const full = join(dir, name);
      const st = statSync(full);
      if (st.isDirectory()) {
        walk(full);
      } else if (name.endsWith(".vue")) {
        const text = readFileSync(full, "utf8");
        for (const match of text.matchAll(
          /<style[^>]*\bscoped\b[^>]*\bsrc=["']([^"']+)["'][^>]*>/g,
        )) {
          const src = match[1];
          /* 归一成相对 `src/` 的路径（与 OWNERSHIP 的白名单同一坐标系）。
             第一版用 `join()` 得到的是绝对路径（含 `src/views/...` 前缀），
             与白名单的 `views/PaperView.vue` 永远不相等 —— 于是**所有**
             条目都被判成违规（实测 5 处全误报）。 */
          const cssPath = join(full, "..", src).replace(/\\/g, "/");
          const vuePath = full.replace(/\\/g, "/");
          map.set(cssPath, vuePath.startsWith(`${ROOT}/`) ? vuePath.slice(ROOT.length + 1) : vuePath);
        }
      }
    }
  };
  walk(ROOT);
  return map;
}

/** 从 css 源码里抽出顶层选择器（只处理平铺的规则，忽略 @media 内部）。 */
function topLevelSelectors(css) {
  const out = [];
  let depth = 0;
  let buffer = "";
  let inComment = false;
  for (let i = 0; i < css.length; i += 1) {
    const ch = css[i];
    const next = css[i + 1];
    if (!inComment && ch === "/" && next === "*") {
      inComment = true;
      i += 1;
      continue;
    }
    if (inComment) {
      if (ch === "*" && next === "/") {
        inComment = false;
        i += 1;
      }
      continue;
    }
    if (ch === "{") {
      if (depth === 0 && !buffer.trim().startsWith("@")) {
        out.push(buffer.trim());
      }
      depth += 1;
      buffer = "";
      continue;
    }
    if (ch === "}") {
      depth = Math.max(0, depth - 1);
      buffer = "";
      continue;
    }
    if (depth === 0) buffer += ch;
  }
  return out.filter((sel) => sel !== "");
}

const scopedCss = collectScopedCss();
const problems = [];

for (const [cssPath, vuePath] of scopedCss) {
  let css;
  try {
    css = readFileSync(cssPath, "utf8");
  } catch {
    problems.push(`${relative(".", cssPath)}：被 ${relative(".", vuePath)} 引用但读不到`);
    continue;
  }
  const vueRel = vuePath;  // 已在 collectScopedCss 里归一成相对 src/ 的路径
  for (const selector of topLevelSelectors(css)) {
    for (const [className, owners] of Object.entries(OWNERSHIP)) {
      // 选择器里出现这个类名，且它不属于宿主页面
      if (!selector.includes(className)) continue;
      if (owners.includes(vueRel)) continue;
      problems.push(
        `${relative(ROOT, cssPath)} 里有 ${className}（${selector}），` +
          `但它是 ${owners.join(" / ")} 专属的；` +
          `这是 scoped 样式，写在这里对那个页面无效`,
      );
    }
  }
}

if (problems.length > 0) {
  console.log(`✗ scoped 样式归属有 ${problems.length} 处问题：\n`);
  for (const line of problems) console.log(`  · ${line}`);
  console.log(
    "\n判据：`<style scoped src=...>` 只作用于宿主 .vue 渲染的元素。\n" +
      "跨页的样式要么写在使用它的组件里，要么放进全局 css（如 axis.css）。",
  );
  process.exit(1);
}

console.log(
  `✓ scoped 样式归属正确：${scopedCss.size} 个外链样式文件，` +
    `${Object.keys(OWNERSHIP).length} 个页面特征类名全部在自己的宿主里`,
);
