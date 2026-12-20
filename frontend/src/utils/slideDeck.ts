/**
 * 组会 PPT 的「幻灯片清单」（W2-5，2026-12-20，成果页 PPT 式预览）。
 *
 * ## 预览必须与导出同一个顺序
 *
 * 后端 `achievement_service.build_pptx` 的页序是：
 *   **封面 → 按 `KIND_ORDER`（论文 → 实验 → 图表 → 数据集 → 代码 → 专利 → 其他）→ 组内保持 items 顺序**
 * 预览若按「看板上 group 的先后」或「创建时间」排，就会出现「预览第 3 页
 * 是图表、导出来第 3 页是论文」—— 错的是预览，但你只会觉得导出坏了。
 *
 * ## 截断规则也照后端抄
 *
 * 标题 > 46 字截成 45 + `…`（`_item_slide` 的 `title[:45] + "…"`）；
 * 描述有图截 150、无图截 320（`_clip_text(item.description, 150 / 320)`）。
 * 不截的话预览会把一整段文字塞进幻灯片框里，看起来比导出的更挤。
 *
 * ## 「不进 PPT」的成果也留在清单里
 *
 * 与 PowerPoint 的「隐藏幻灯片」同处理：灰着留在缩略图带里、带「不进 PPT」角标，
 * 点它照样能预览 —— 但导出时跳过（后端 `only_include_in_ppt`）。
 * 若直接从清单里删掉，用户取消了勾选就再也点不回来（只能去导出弹窗里找）。
 */

import type { Achievement, AchievementBoard, AchievementKind } from "@/types/research";
import type { PptThemePalette } from "@/types/research";

/** 与后端 `achievement.KIND_ORDER` 同序。 */
export const DECK_KIND_ORDER: readonly AchievementKind[] = [
  "paper",
  "experiment",
  "figure",
  "dataset",
  "code",
  "patent",
  "other",
];

export interface DeckCoverSlide {
  kind: "cover";
  /** 页码（1 起，含封面） */
  no: number;
  title: string;
  subtitle: string;
  /** 封面底部那行：`N 项成果　·　2026-12-20` */
  meta: string;
}

export interface DeckItemSlide {
  kind: "item";
  no: number;
  item: Achievement;
  /** 类型小标签（论文 / 实验 / 图表 …） */
  kindLabel: string;
  /** 是否导出（`include_in_ppt`） */
  inPpt: boolean;
}

export type DeckSlide = DeckCoverSlide | DeckItemSlide;

export interface DeckInput {
  board: AchievementBoard | null;
  /** 封面标题（导出弹窗里的「标题」） */
  title: string;
  subtitle?: string;
  /** 封面日期（`YYYY-MM-DD`）—— 由调用方给，测试才能钉住 */
  dateText: string;
}

/** 标题截断：> max 字时取前 max-1 字 + `…`（后端是 46 → 45 + `…`）。 */
export function clipSlideTitle(title: string, max = 46): string {
  const text = String(title ?? "").trim();
  if (text.length <= max) return text;
  return `${text.slice(0, max - 1)}…`;
}

/** 描述截断：超过 max 直接切到 max 字（后端 `_clip_text` 口径，不加省略号）。 */
export function clipSlideDesc(text: string, max: number): string {
  const raw = String(text ?? "");
  return raw.length <= max ? raw : raw.slice(0, max);
}

/** 看板里的全部成果，按导出页序排：先按 `DECK_KIND_ORDER` 分组，组内保持 items 顺序。 */
export function deckOrderItems(board: AchievementBoard | null): Achievement[] {
  if (board === null) return [];
  const byKind = new Map<string, Achievement[]>();
  for (const group of board.groups ?? []) {
    byKind.set(group.kind, group.items ?? []);
  }
  const out: Achievement[] = [];
  for (const kind of DECK_KIND_ORDER) {
    out.push(...(byKind.get(kind) ?? []));
  }
  return out;
}

/** 某种 kind 的中文标签（看板里没有这一组时回落 kind 原文）。 */
function kindLabelOf(board: AchievementBoard | null, kind: string): string {
  const group = board?.groups?.find((g) => g.kind === kind);
  if (group !== undefined) return group.label;
  return kind;
}

/** 进 PPT 的条数（导出时实际的成果页数 = 这个数；封面另算 1 页）。 */
export function deckIncludedCount(deck: readonly DeckSlide[]): number {
  return deck.filter((slide) => slide.kind === "item" && slide.inPpt).length;
}

/**
 * 清单：封面 + 全部成果页（按导出顺序；不进的也在，带 `inPpt=false`）。
 *
 * 封面 `meta` 里的「N 项成果」= **进 PPT 的条数**（导出时封面写的也是它：
 * 后端 `_cover(prs, payload, len(items))` 的 `len(items)` 是筛过的）。
 */
export function buildDeck(input: DeckInput): DeckSlide[] {
  const { board, dateText } = input;
  const items = deckOrderItems(board);
  const included = items.filter((item) => item.include_in_ppt).length;
  const title = String(input.title ?? "").trim() || "科研进展汇报";
  const subtitle = String(input.subtitle ?? "").trim();

  const slides: DeckSlide[] = [
    {
      kind: "cover",
      no: 1,
      title,
      subtitle,
      meta: `${included} 项成果 · ${dateText}`,
    },
  ];
  for (const item of items) {
    slides.push({
      kind: "item",
      no: slides.length + 1,
      item,
      kindLabel: kindLabelOf(board, item.kind),
      inPpt: item.include_in_ppt,
    });
  }
  return slides;
}

/** 某个页签的样子标注（缩略图的 aria-label / title）。 */
export function slideCaption(slide: DeckSlide): string {
  if (slide.kind === "cover") return `封面：${slide.title}`;
  return `${slide.kindLabel}：${clipSlideTitle(slide.item.title, 28)}`;
}

/* ---------------- 主题色板 → 样式 ---------------- */

/** 没有拿到后端色板时的中性回落（用站内 CSS 变量，不硬编码颜色）。 */
export const FALLBACK_PALETTE: PptThemePalette = {
  ink: "var(--ink-900)",
  muted: "var(--ink-600)",
  faint: "var(--ink-400)",
  line: "var(--rule)",
  primary: "var(--ink-900)",
  primary_soft: "var(--paper-2)",
  accent: "var(--seal)",
  background: null,
  dark: false,
};

/** 后端给的是不带 `#` 的十六进制；`var(...)` 这种原样放过。 */
function cssColor(value: string): string {
  const text = String(value ?? "").trim();
  if (text === "") return "transparent";
  if (text.startsWith("var(") || text.startsWith("#")) return text;
  return `#${text}`;
}

/**
 * 把一套主题色板变成 CSS 变量表（给 `:style` 绑定用）。
 *
 * 返回 `--s-ink` / `--s-muted` / `--s-faint` / `--s-line` / `--s-primary` /
 * `--s-soft` / `--s-accent` / `--s-bg` 八个变量。`palettes` 里没有这个主题
 * （或整个没下发）→ 用 `FALLBACK_PALETTE`。
 */
export function slideThemeStyle(
  themeId: string,
  palettes?: Record<string, PptThemePalette> | null,
): Record<string, string> {
  const found = palettes?.[themeId] ?? palettes?.["academic_blue"] ?? null;
  const p: PptThemePalette = found ?? FALLBACK_PALETTE;
  return {
    "--s-ink": cssColor(p.ink),
    "--s-muted": cssColor(p.muted),
    "--s-faint": cssColor(p.faint),
    "--s-line": cssColor(p.line),
    "--s-primary": cssColor(p.primary),
    "--s-soft": cssColor(p.primary_soft),
    "--s-accent": cssColor(p.accent),
    "--s-bg": p.background === null || p.background === "" ? "#ffffff" : cssColor(p.background),
  };
}
