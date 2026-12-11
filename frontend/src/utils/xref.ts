/**
 * 交叉引用的编号映射与重排（A5）。
 *
 * ## 一次重排要做三件事，而且必须按这个顺序
 *
 * ```
 * ① 图注 / 表注重新编号      （目标自己的号）
 * ② 扫全文建「targetId → 新号」映射
 * ③ 按映射改正文里所有交叉引用的显示文本
 * ```
 *
 * 漏掉 ②③ 就是本项目最典型的那种缺陷：**图号变了、引用没变**，
 * 页面上「见图 3」指的是原来那张图，而接口 200、无报错、单测全过。
 * 所以这里只暴露一个 `renumberAllXrefs()`，不把三步拆给调用方自由组合。
 *
 * ## 为什么单章函数不够，必须整篇建映射
 *
 * 交叉引用的号可能跨章：第 2 章正文写「见图 5」，而图 5 在第 3 章。
 * 单章处理时看不到第 3 章，只能猜 —— 猜错的表现是「引用指向错图」。
 * 与图注重排（`figureCaption.ts` 已按整篇处理）同一口径。
 *
 * ## 表的 id 从哪来
 *
 * `<table data-tab-id>` —— 由 `RichTextEditor` 的 `TableWithId` 扩展在插入时
 * 生成（`tab-<8 位随机>`）。**老内容的表格没有这个属性**，它们没有号、
 * 也不能被引用；这是有意的：拿 `innerHTML` 的哈希当 id 的话，
 * 用户改一个单元格就断链，而断链是静默的。
 *
 * ## 公式的 id 从哪来
 *
 * `$$…$$ {#label}` 里的 label。渲染时 `renderSectionMath` 会把 `{#…}` 剥掉
 * 只留公式，所以**预览与导出里看不到它**；但编辑区是源码态，会照常显示 ——
 * 详见 `paperMath.WHOLE_BLOCK_PATTERN` 的注释。
 * 这是 LaTeX 的常规写法（对应 `\label{}`），写论文的人认这个。
 */

import { XREF_LABELS, type XrefKind } from "@/extensions/XrefMark";

/** 一整篇的目标编号表。 */
export interface XrefNumbers {
  fig: Map<string, number>;
  tab: Map<string, number>;
  eq: Map<string, number>;
}

export interface XrefSection {
  id: string;
  content: string;
}

/** 空映射（三种都用同一个形状，调用方不必判 null）。 */
function emptyNumbers(): XrefNumbers {
  return { fig: new Map(), tab: new Map(), eq: new Map() };
}

/**
 * 公式段落的判据：整段只有一个 `$$…$$`，后面可以跟一个 `{#label}`。
 *
 * 与 `paperMath.WHOLE_BLOCK_PATTERN` 同一条规则（整段一个 display 公式），
 * **额外允许**末尾的 `{#label}`。不一致的话会出现「渲染成公式了但没编号」
 * 或者反过来的错位。
 */
const EQ_PARAGRAPH = /^\s*\$\$([\s\S]+?)\$\$\s*(?:\{#([\w:.-]+)\})?\s*$/;

/** 图注前缀（与 `figureCaption.CAPTION_RE` 同一口径，这里只需要读号）。 */
const FIG_CAPTION = /^\s*图\s*(\d+)\s*[·:：、.．]?\s*/;

/** 表注前缀。表注在表**上方**（学术规范，与图注相反）。 */
const TAB_CAPTION = /^\s*表\s*(\d+)\s*[·:：、.．]?\s*/;

/** 把一段 HTML 解析成可查询的文档片段。 */
function parse(html: string): HTMLElement {
  const host = document.createElement("template");
  host.innerHTML = String(html ?? "");
  // template 本身不是 Element，但 content 里第一个元素就够了；
  // 用 div 包一层便于 querySelector 跨顶层节点查
  const wrapper = document.createElement("div");
  wrapper.appendChild(host.content.cloneNode(true));
  return wrapper;
}

/**
 * 扫一段 HTML，把三类目标的号填进映射（不重排、只在没填过时写入）。
 *
 * `overwrite=false` 时重复 id 只保留**第一次**出现的号 —— 同一张图被插两次时，
 * 引用应当指向第一处（读者的阅读顺序），而「指向最后一个」会让引用跳回文末。
 */
function scanSection(html: string, numbers: XrefNumbers): void {
  const root = parse(html);

  /* ---- 图：img[data-fig-id] 后面紧跟的 p 图 N ---- */
  for (const img of Array.from(root.querySelectorAll("img[data-fig-id]"))) {
    const figId = img.getAttribute("data-fig-id") ?? "";
    if (figId === "") continue;
    // 图注在图之后：块级 img 是顶层节点，图注是它的 nextElementSibling
    const caption = img.nextElementSibling;
    if (caption === null || caption.tagName !== "P") continue;
    const match = FIG_CAPTION.exec(caption.textContent ?? "");
    if (match === null) continue;
    const number = Number(match[1]);
    if (!Number.isFinite(number) || number <= 0) continue;
    if (!numbers.fig.has(figId)) numbers.fig.set(figId, number);
  }

  /* ---- 表：table[data-tab-id] 前面紧邻的 p 表 N ---- */
  for (const table of Array.from(root.querySelectorAll("table[data-tab-id]"))) {
    const tabId = table.getAttribute("data-tab-id") ?? "";
    if (tabId === "") continue;
    /* 表注在表上方。为什么不像图那样找 nextElementSibling：
       学术表格的注在上方是通行规范（GB/T 7713），写在下面会被审稿人挑。
       两种都认也没用 —— 一个表格头上同时有两个「表 N」时无法判断该信哪个。 */
    const caption = table.previousElementSibling;
    if (caption === null || caption.tagName !== "P") continue;
    const match = TAB_CAPTION.exec(caption.textContent ?? "");
    if (match === null) continue;
    const number = Number(match[1]);
    if (!Number.isFinite(number) || number <= 0) continue;
    if (!numbers.tab.has(tabId)) numbers.tab.set(tabId, number);
  }

  /* ---- 公式：整段 $$…$$ {#label} ---- */
  for (const paragraph of Array.from(root.querySelectorAll("p"))) {
    const match = EQ_PARAGRAPH.exec(paragraph.textContent ?? "");
    if (match === null) continue;
    const label = match[2];
    /* 没有 label 的公式仍然**占号**（渲染时按首现次序编），但不可被引用。
       这里不记进映射，`applyXrefNumbers` 就会把它标成未解析 —— 正确行为。 */
    if (label === undefined || label === "") continue;
    if (!numbers.eq.has(label)) numbers.eq.set(label, countFormulaOrdinal(root, paragraph));
  }
}

/**
 * 这个公式段落是全篇第几个独立公式。
 *
 * ## 为什么现数而不是用 `countBlockFormulas`
 *
 * `countBlockFormulas(html)` 只给「这一段里有几个」，拿不到「这个段落排第几」。
 * 而交叉引用要的正是后者。判据仍用同一个正则（`EQ_PARAGRAPH` 去掉 label 部分后
 * 与 `paperMath` 的 `WHOLE_BLOCK_PATTERN` 等价），所以两者数出来的次序一致。
 */
function countFormulaOrdinal(root: HTMLElement, target: Element): number {
  let ordinal = 0;
  for (const paragraph of Array.from(root.querySelectorAll("p"))) {
    if (!EQ_PARAGRAPH.test(paragraph.textContent ?? "")) continue;
    ordinal += 1;
    if (paragraph === target) return ordinal;
  }
  return 0;
}

/**
 * 扫全篇建映射。**章序必须已经是文档顺序**（调用方按 `order_index` 排好）。
 *
 * 公式号是跨章连续的：第 1 章有 3 个公式，第 2 章第一个公式就是 (4)。
 * 所以每扫完一章要把「已数过的公式数」带进下一章。
 */
export function buildXrefNumbers(sections: readonly XrefSection[]): XrefNumbers {
  const numbers = emptyNumbers();
  let formulaOffset = 0;
  for (const section of sections) {
    const root = parse(section.content ?? "");
    // 本章的公式序号要从 formulaOffset 之后接着数
    const chapterNumbers: XrefNumbers = emptyNumbers();
    scanSection(section.content ?? "", chapterNumbers);
    for (const [label, local] of chapterNumbers.eq) {
      numbers.eq.set(label, local + formulaOffset);
    }
    for (const [id, number] of chapterNumbers.fig) {
      if (!numbers.fig.has(id)) numbers.fig.set(id, number);
    }
    for (const [id, number] of chapterNumbers.tab) {
      if (!numbers.tab.has(id)) numbers.tab.set(id, number);
    }
    formulaOffset += countFormulasIn(root);
  }
  return numbers;
}

/** 数一章里有几个独立公式（含不带 label 的）。 */
function countFormulasIn(root: HTMLElement): number {
  let count = 0;
  for (const paragraph of Array.from(root.querySelectorAll("p"))) {
    if (EQ_PARAGRAPH.test(paragraph.textContent ?? "")) count += 1;
  }
  return count;
}

/** 按 kind + targetId 查号。查不到返回 0（调用方渲染成 `?`）。 */
export function lookupNumber(
  numbers: XrefNumbers,
  kind: XrefKind,
  targetId: string | null,
): number {
  if (targetId === null || targetId === "") return 0;
  return numbers[kind].get(targetId) ?? 0;
}

/** 可选的一个引用目标（给「引用图表」浮层用）。 */
export interface XrefTarget {
  kind: XrefKind;
  id: string;
  /** 当前号。0 = 还没编号（老内容里的表） */
  number: number;
  /** 目标的自述：图注 / 表注的正文部分，或公式的 label */
  label: string;
  /** 在哪一章（id）。点引用跳转时靠它判断「在不在当前章」 */
  sectionId: string;
  /** 那章的标题（浮层里显示「第 2 章」，否则同名图表分不清） */
  sectionTitle: string;
}

/**
 * 列出全篇所有可被引用的目标。
 *
 * ## 为什么把「章标题」也带上
 *
 * 一篇论文里常有多个「表 1」（不同章节各自起号的老内容）或同名的
 * 「图 参数对比」。只显示图表文字时，用户在浮层里看到两条一模一样的，
 * 只能靠试。带上章名之后至少能判断「我要的是实验那章的」。
 *
 * ## 为什么不在这里过滤「number === 0」
 *
 * 那些是**不该出现**的目标（老内容的表没有 id、只有图注缺失的图）。
 * 但过滤掉会让用户困惑「我明明有张图，为什么列表里没有」。
 * 所以照列出来、标成「未编号」，并且插入后渲染成「图 ?」——
 * 用户看到问号会回来查，比列表里静默少一项好。
 */
export function listXrefTargets(
  sections: readonly XrefSection[],
  sectionTitles: Map<string, string> = new Map(),
): XrefTarget[] {
  const numbers = buildXrefNumbers(sections);
  const out: XrefTarget[] = [];

  for (const section of sections) {
    const root = parse(section.content ?? "");
    const sectionTitle = sectionTitles.get(section.id) ?? "";

    for (const img of Array.from(root.querySelectorAll("img[data-fig-id]"))) {
      const id = img.getAttribute("data-fig-id") ?? "";
      if (id === "") continue;
      const caption = img.nextElementSibling;
      const text = caption?.tagName === "P" ? (caption.textContent ?? "") : "";
      out.push({
        kind: "fig",
        id,
        number: lookupNumber(numbers, "fig", id),
        label: text.replace(FIG_CAPTION, "").trim() || img.getAttribute("alt") || "（无图注）",
        sectionId: section.id,
        sectionTitle,
      });
    }

    for (const table of Array.from(root.querySelectorAll("table[data-tab-id]"))) {
      const id = table.getAttribute("data-tab-id") ?? "";
      if (id === "") continue;
      const caption = table.previousElementSibling;
      const text = caption?.tagName === "P" ? (caption.textContent ?? "") : "";
      out.push({
        kind: "tab",
        id,
        number: lookupNumber(numbers, "tab", id),
        label: text.replace(TAB_CAPTION, "").trim() || "（无表注）",
        sectionId: section.id,
        sectionTitle,
      });
    }

    for (const paragraph of Array.from(root.querySelectorAll("p"))) {
      const match = EQ_PARAGRAPH.exec(paragraph.textContent ?? "");
      if (match === null) continue;
      const id = match[2];
      if (id === undefined || id === "") continue;
      out.push({
        kind: "eq",
        id,
        number: lookupNumber(numbers, "eq", id),
        // 公式没有「标题」，用 LaTeX 源码前 40 字让作者认出来是哪一条
        label: match[1].trim().slice(0, 40),
        sectionId: section.id,
        sectionTitle,
      });
    }
  }

  return out;
}

/**
 * 改一章里所有交叉引用的显示文本。返回新 HTML 与统计。
 *
 * ## 为什么要连 `data-xref-unresolved` 一起改
 *
 * 标记只在「目标不见了」时才置位。但用户可能先写了一条引用（当时目标不存在，
 * 标了未解析），后来又把图插上了 —— 不摘掉这个标记，那条引用会**一直**显示灰底，
 * 用户会一直以为它是坏的。
 */
export function applyXrefNumbers(
  html: string,
  numbers: XrefNumbers,
): { html: string; changed: number; unresolved: number } {
  const source = String(html ?? "");
  if (!source.includes("data-xref-id")) {
    return { html: source, changed: 0, unresolved: 0 };
  }
  const root = parse(source);
  let changed = 0;
  let unresolvedCount = 0;

  for (const span of Array.from(root.querySelectorAll("span[data-xref-id]"))) {
    const kindAttr = span.getAttribute("data-xref-kind") ?? "fig";
    const kind: XrefKind = kindAttr === "tab" || kindAttr === "eq" ? kindAttr : "fig";
    const targetId = span.getAttribute("data-xref-id");
    const number = lookupNumber(numbers, kind, targetId);
    const unresolved = number <= 0;
    if (unresolved) unresolvedCount += 1;

    const text =
      number > 0
        ? kind === "eq"
          ? `${XREF_LABELS.eq} (${number})`
          : `${XREF_LABELS[kind]} ${number}`
        : `${XREF_LABELS[kind]} ${kind === "eq" ? "(?)" : "?"}`;

    if (span.textContent !== text) {
      span.textContent = text;
      changed += 1;
    }
    if (unresolved) {
      if (span.getAttribute("data-xref-unresolved") !== "1") {
        span.setAttribute("data-xref-unresolved", "1");
      }
    } else if (span.hasAttribute("data-xref-unresolved")) {
      span.removeAttribute("data-xref-unresolved");
      // 摘掉标记也算一次变更 —— 否则「引用从坏变好」不会触发保存
      changed += 1;
    }
  }

  return { html: changed === 0 ? source : root.innerHTML, changed, unresolved: unresolvedCount };
}

/**
 * 给一章的表注补号（A5 新增，与图注同一条规则）。
 *
 * ## 为什么表注单独一个函数而不是复用 `renumberSectionCaptions`
 *
 * 图注在 `<img>` **之后**、表注在 `<table>` **之前**，结构位置相反；
 * 而 `renumberSectionCaptions` 的正则是写死「img 后跟 p」的。
 * 硬塞进去会让那个正则变成两条分支，而它现在有测试盯着图注的形态。
 *
 * @param startNumber 本章第一张表应该拿到的号（跨章连续）
 */
export function renumberSectionTableCaptions(
  html: string,
  startNumber: number,
): { html: string; count: number } {
  const source = String(html ?? "");
  if (!source.includes("<table")) return { html: source, count: 0 };

  const root = parse(source);
  let cursor = startNumber;
  let count = 0;

  for (const table of Array.from(root.querySelectorAll("table"))) {
    const caption = table.previousElementSibling;
    if (caption === null || caption.tagName !== "P") continue;
    const text = caption.textContent ?? "";
    const match = TAB_CAPTION.exec(text);
    if (match === null) continue;
    const body = text.replace(TAB_CAPTION, "").trim();
    const label = `表 ${cursor}`;
    caption.textContent = body === "" ? label : `${label} · ${body}`;
    cursor += 1;
    count += 1;
  }

  return { html: count === 0 ? source : root.innerHTML, count };
}

/**
 * 整篇一次做完：表注重排 → 建映射 → 改引用。
 *
 * 图注重排**不在这里** —— 它已经在 `figureCaption.renumberDocumentCaptions` 里，
 * 而且那个函数会被单独调用（插入图片后立刻重排本章）。
 * 调用方的正确顺序见本文件头。
 *
 * @returns 只包含真的变了的章（与 `renumberDocumentCaptions` 同一口径，
 *          避免把未改动的章也刷一遍 `revision`）
 */
export function renumberAllXrefs(sections: readonly XrefSection[]): {
  changed: Map<string, string>;
  totalTables: number;
  unresolved: number;
} {
  const changed = new Map<string, string>();
  let cursor = 1;
  const renamed: XrefSection[] = [];

  // ① 表注先重排，否则建映射时读到的还是旧号
  for (const section of sections) {
    const before = section.content ?? "";
    const { html, count } = renumberSectionTableCaptions(before, cursor);
    cursor += count;
    if (html !== before) changed.set(section.id, html);
    renamed.push({ id: section.id, content: html });
  }

  // ② 用重排后的内容建映射
  const numbers = buildXrefNumbers(renamed);

  // ③ 改引用
  let unresolved = 0;
  for (const section of renamed) {
    const before = section.content;
    const result = applyXrefNumbers(before, numbers);
    unresolved += result.unresolved;
    if (result.changed > 0) {
      changed.set(section.id, result.html);
    }
  }

  return { changed, totalTables: cursor - 1, unresolved };
}
