/**
 * 全局搜索面板的纯逻辑（C1）。
 *
 * 三处"看起来显然、写错却不会报错"的判断放在这里，因为它们都能单测：
 *
 * 1. **中文输入法**：用拼音打「激光」时，回车是「确认候选词」，
 *    不是「跳转到第一条结果」。不拦 `isComposing` 的后果是：
 *    用户每选一次候选词就跳走一次，面板根本没法用。
 * 2. **请求乱序**：打 `激` 的响应可能晚于 `激光` 到达，
 *    列表于是显示前者、输入框里是后者。
 * 3. **键盘导航**：↑↓ 的边界与循环，错了会"卡在最后一条出不去"。
 */

import type { GlobalSearchHit } from "@/types/api";

/** 一行结果 = 命中 + 高亮片段。模板直接渲染，不在模板里做字符串切分。 */
export interface Row extends GlobalSearchHit {
  /** 标题切成「命中 / 未命中」片段，供高亮渲染 */
  parts: TitlePart[];
}

export interface TitlePart {
  text: string;
  hit: boolean;
}

/**
 * 把标题按查询词切成片段。
 *
 * ## 为什么不用正则 + `v-html`
 *
 * 标题来自用户数据，`v-html` 会把它当 HTML 解析 —— 一个标题里带 `<script>`
 * 就成了注入点。切成片段后用 `v-for` 渲染纯文本，天然免疫。
 *
 * ## 为什么大小写不敏感、且逐处匹配
 *
 * 用户输 `lpbf`，标题里 `LPBF` 也该高亮 —— 但**保留原文的大小写**
 * （把 `LPBF` 显示成 `lpbf` 是在改用户的数据）。
 *
 * ## 中文没有词边界
 *
 * 所以是纯子串匹配，不尝试分词。这也意味着查询词越长、高亮越准；
 * 短查询（2 个字）会高亮很多处，那是正确的 —— 它确实出现在那些位置。
 */
export function splitHighlight(title: string, query: string): TitlePart[] {
  const needle = (query ?? "").trim();
  if (!needle || !title) {
    return title ? [{ text: title, hit: false }] : [];
  }

  const haystack = title.toLowerCase();
  const lower = needle.toLowerCase();
  const parts: TitlePart[] = [];
  let cursor = 0;

  while (cursor < title.length) {
    const found = haystack.indexOf(lower, cursor);
    if (found === -1) break;
    if (found > cursor) {
      parts.push({ text: title.slice(cursor, found), hit: false });
    }
    parts.push({ text: title.slice(found, found + needle.length), hit: true });
    cursor = found + needle.length;
  }

  if (cursor < title.length) {
    parts.push({ text: title.slice(cursor), hit: false });
  }
  return parts.length > 0 ? parts : [{ text: title, hit: false }];
}

/** 按 `kind` 分组，保持后端给的顺序（后端已按档位排好，不要在这里重排）。 */
export interface HitGroup {
  kind: string;
  label: string;
  rows: Row[];
}

export function groupHits(
  hits: GlobalSearchHit[],
  labels: Record<string, string>,
  query: string,
): HitGroup[] {
  const order: string[] = [];
  const buckets = new Map<string, Row[]>();

  for (const hit of hits) {
    if (!buckets.has(hit.kind)) {
      buckets.set(hit.kind, []);
      order.push(hit.kind);
    }
    buckets.get(hit.kind)?.push({ ...hit, parts: splitHighlight(hit.title, query) });
  }

  return order.map((kind) => ({
    kind,
    // 后端没给标签时退回 kind 原文 —— 显示 `topic_plan` 一眼能看出漏了映射
    label: labels[kind] ?? kind,
    rows: buckets.get(kind) ?? [],
  }));
}

/** 把分组拍平成一维，用于键盘上下移动（视觉上是分组的，操作上是一条线）。 */
export function flatten(groups: HitGroup[]): Row[] {
  return groups.flatMap((group) => group.rows);
}

/**
 * 上/下移动选中项，**在两端回绕**。
 *
 * ## 为什么回绕而不是停住
 *
 * 停在两端时，用户看不到"已经到底了"的任何提示，只会觉得方向键失灵了。
 * 回绕至少是确定的：再按一次就回到另一端。
 */
export function moveIndex(current: number, delta: number, total: number): number {
  if (total <= 0) return -1;
  if (current < 0) return delta > 0 ? 0 : total - 1;
  return (current + delta + total) % total;
}

/**
 * 输入法是否正在组合（拼音未上屏）。
 *
 * 两处入口都要判：`event.isComposing` 在多数浏览器上有，但 Safari 的
 * `compositionend` 与 `keydown` 顺序不同，所以额外维护一个 `composing` 标志。
 */
export function isComposing(event: KeyboardEvent, composing: boolean): boolean {
  return composing || event.isComposing || event.keyCode === 229;
}

/**
 * 该不该发请求。
 *
 * 少于最小长度不发：单字在中文语料上几乎命中全部标题，返回的是噪音。
 */
export function shouldSearch(query: string, minLength: number): boolean {
  return query.trim().length >= Math.max(1, minLength);
}

/**
 * 判断一份响应是否已经过期。
 *
 * 后端的 `query` 是 strip 后的值，所以比较前也对本地输入做 strip ——
 * 否则输入 `激光 `（带空格）的响应会被误判成过期，用户看到空列表。
 */
export function isStale(responseQuery: string, currentInput: string): boolean {
  return responseQuery !== currentInput.trim();
}

/**
 * 有类别被截断时的提示。
 *
 * 不带参数：后端只知道"某一类超了"，不说是哪一类 —— 而看分组长度就能看出来
 * （某一组正好 5 条就是它）。为此加一个 `truncatedKinds` 字段，
 * 换来的是一份要跟着 `PER_KIND` 一起维护的列表，不值得。
 */
export function truncationHint(): string {
  return "每类只显示前 5 条。要看全部，去对应页面用那边的搜索。";
}

/** 输入框为空时的引导语：告诉用户能搜什么，比一句"请输入关键词"有用。 */
export function emptyHint(minLength: number): string {
  return `输入至少 ${minLength} 个字，搜文献、IDR、选题、实验、论文、投稿、成果、摘录、关键词组`;
}

/** 搜过但没结果时的说明：把"没找到"与"没搜对"分开。 */
export function noResultHint(query: string): string {
  return `没有标题包含「${query}」的记录。这个搜索只匹配标题，不搜正文。`;
}
