/**
 * 组会 PPT 的幻灯片清单（W2-5，2026-12-20）。
 *
 * 钉住的是「预览与导出对不上」的三类事：
 * 1. 页序必须是后端 `KIND_ORDER`（论文 → 实验 → 图表 → …），不是看板 group 的顺序；
 * 2. 封面「N 项成果」必须是**进 PPT 的条数**（导出时封面写的就是它）；
 * 3. 标题 46 / 描述 150·320 的截断规则与后端 `_item_slide` 一致。
 */

import { describe, expect, it } from "vitest";

import type { Achievement, AchievementBoard, AchievementGroup } from "@/types/research";
import {
  DECK_KIND_ORDER,
  FALLBACK_PALETTE,
  buildDeck,
  clipSlideDesc,
  clipSlideTitle,
  deckIncludedCount,
  deckOrderItems,
  slideCaption,
  slideThemeStyle,
} from "@/utils/slideDeck";

function ach(patch: Partial<Achievement> & { id: string; kind: Achievement["kind"] }): Achievement {
  return {
    owner_id: "u-1",
    owner_display_name: "示例学生",
    kind_label: "论文",
    title: `成果 ${patch.id}`,
    description: null,
    document_id: null,
    paper_draft_id: null,
    experiment_record_id: null,
    figure_key: null,
    highlights: [],
    include_in_ppt: true,
    display_order: 10,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    source_kind: "manual",
    ...patch,
  };
}

function group(kind: Achievement["kind"], label: string, items: Achievement[]): AchievementGroup {
  return { kind, label, count: items.length, items };
}

/** 故意把 group 排成「图表在前、论文在后」—— 后端导出是论文在前。 */
const BOARD: AchievementBoard = {
  total: 4,
  ppt_count: 3,
  groups: [
    group("figure", "图表", [
      ach({ id: "f1", kind: "figure", title: "图一", include_in_ppt: true }),
    ]),
    group("paper", "论文", [
      ach({ id: "p1", kind: "paper", title: "论文甲", include_in_ppt: true }),
      ach({ id: "p2", kind: "paper", title: "论文乙", include_in_ppt: false }),
    ]),
    group("experiment", "实验", [
      ach({ id: "e1", kind: "experiment", title: "实验一", include_in_ppt: true }),
    ]),
  ],
  empty_kinds: [],
};

describe("deckOrderItems", () => {
  it("按 KIND_ORDER 排：论文 → 实验 → 图表（不是看板 group 顺序）", () => {
    expect(deckOrderItems(BOARD).map((x) => x.id)).toEqual(["p1", "p2", "e1", "f1"]);
  });

  it("组内保持原顺序", () => {
    const ids = deckOrderItems(BOARD).filter((x) => x.kind === "paper").map((x) => x.id);
    expect(ids).toEqual(["p1", "p2"]);
  });

  it("空看板 / null → 空数组", () => {
    expect(deckOrderItems(null)).toEqual([]);
    expect(deckOrderItems({ total: 0, ppt_count: 0, groups: [], empty_kinds: [] })).toEqual([]);
  });

  it("KIND_ORDER 首尾是 paper / other", () => {
    expect(DECK_KIND_ORDER[0]).toBe("paper");
    expect(DECK_KIND_ORDER[DECK_KIND_ORDER.length - 1]).toBe("other");
  });
});

describe("buildDeck", () => {
  const deck = buildDeck({ board: BOARD, title: "组会汇报", subtitle: "第 8 周", dateText: "2026-12-20" });

  it("封面在第 1 页，随后每条成果一页（含不进 PPT 的）", () => {
    expect(deck).toHaveLength(5);
    expect(deck[0].kind).toBe("cover");
    expect(deck.map((s) => s.no)).toEqual([1, 2, 3, 4, 5]);
    expect(deck[1].kind === "item" && deck[1].item.id).toBe("p1");
    expect(deck[4].kind === "item" && deck[4].item.id).toBe("f1");
  });

  it("封面 meta 的「N 项成果」= 进 PPT 的条数（3），不是总数（4）", () => {
    const cover = deck[0];
    expect(cover.kind === "cover" && cover.meta).toBe("3 项成果 · 2026-12-20");
  });

  it("封面 title / subtitle 原样带上；空标题回落「科研进展汇报」", () => {
    expect(deck[0].kind === "cover" && deck[0].title).toBe("组会汇报");
    expect(deck[0].kind === "cover" && deck[0].subtitle).toBe("第 8 周");
    const d2 = buildDeck({ board: BOARD, title: "   ", dateText: "2026-12-20" });
    expect(d2[0].kind === "cover" && d2[0].title).toBe("科研进展汇报");
  });

  it("不进 PPT 的成果也在清单里，inPpt=false（隐藏幻灯片）", () => {
    const p2 = deck.find((s) => s.kind === "item" && s.item.id === "p2");
    expect(p2?.kind === "item" && p2.inPpt).toBe(false);
    const p1 = deck.find((s) => s.kind === "item" && s.item.id === "p1");
    expect(p1?.kind === "item" && p1.inPpt).toBe(true);
  });

  it("kindLabel 取看板 group 的中文标签", () => {
    const e1 = deck.find((s) => s.kind === "item" && s.item.id === "e1");
    expect(e1?.kind === "item" && e1.kindLabel).toBe("实验");
    const f1 = deck.find((s) => s.kind === "item" && s.item.id === "f1");
    expect(f1?.kind === "item" && f1.kindLabel).toBe("图表");
  });

  it("空看板 → 只有封面（1 页，0 项成果）", () => {
    const d = buildDeck({ board: null, title: "空", dateText: "2026-12-20" });
    expect(d).toHaveLength(1);
    expect(d[0].kind === "cover" && d[0].meta).toBe("0 项成果 · 2026-12-20");
  });

  it("deckIncludedCount：3 条进 PPT", () => {
    expect(deckIncludedCount(deck)).toBe(3);
  });
});

describe("clipSlideTitle", () => {
  it("≤ 46 字原样", () => {
    expect(clipSlideTitle("短标题")).toBe("短标题");
    expect(clipSlideTitle("字".repeat(46))).toBe("字".repeat(46));
  });

  it("> 46 字：45 字 + …（与后端 title[:45] + '…' 一致）", () => {
    const out = clipSlideTitle("字".repeat(60));
    expect(out).toBe(`${"字".repeat(45)}…`);
    expect(out.length).toBe(46);
  });

  it("首尾空白先去掉", () => {
    expect(clipSlideTitle("  标题  ")).toBe("标题");
  });
});

describe("clipSlideDesc", () => {
  it("≤ max 原样；> max 切到 max 字（不加省略号，与后端 _clip_text 同口径）", () => {
    expect(clipSlideDesc("12345", 5)).toBe("12345");
    expect(clipSlideDesc("1234567890", 5)).toBe("12345");
  });

  it("空值不报错", () => {
    expect(clipSlideDesc("", 10)).toBe("");
  });
});

describe("slideCaption", () => {
  it("封面写「封面：标题」；成果页写「类型：标题」", () => {
    const deck = buildDeck({ board: BOARD, title: "组会汇报", dateText: "2026-12-20" });
    expect(slideCaption(deck[0])).toBe("封面：组会汇报");
    expect(slideCaption(deck[1])).toBe("论文：论文甲");
  });
});

describe("slideThemeStyle", () => {
  const palettes = {
    academic_blue: {
      ink: "1D2129",
      muted: "4E5969",
      faint: "86909C",
      line: "E5E6EB",
      primary: "1E40AF",
      primary_soft: "EFF4FF",
      accent: "0F766E",
      background: null,
      dark: false,
    },
    dark: {
      ink: "F2F3F5",
      muted: "C9CDD4",
      faint: "86909C",
      line: "3A3F47",
      primary: "7BA0F7",
      primary_soft: "262B33",
      accent: "5EC8B0",
      background: "16181D",
      dark: true,
    },
  };

  it("十六进制补上 #；background=null 回落白底", () => {
    const style = slideThemeStyle("academic_blue", palettes);
    expect(style["--s-primary"]).toBe("#1E40AF");
    expect(style["--s-soft"]).toBe("#EFF4FF");
    expect(style["--s-ink"]).toBe("#1D2129");
    expect(style["--s-bg"]).toBe("#ffffff");
    expect(Object.keys(style)).toHaveLength(8);
  });

  it("深色主题带上深底色", () => {
    const style = slideThemeStyle("dark", palettes);
    expect(style["--s-bg"]).toBe("#16181D");
    expect(style["--s-primary"]).toBe("#7BA0F7");
  });

  it("未知主题 → 回落 academic_blue 的色板", () => {
    const style = slideThemeStyle("nope", palettes);
    expect(style["--s-primary"]).toBe("#1E40AF");
  });

  it("整个色板没下发（老接口）→ 用 CSS 变量回落，不抛错", () => {
    const style = slideThemeStyle("academic_blue", undefined);
    expect(style["--s-primary"]).toBe(FALLBACK_PALETTE.primary);
    expect(style["--s-bg"]).toBe("#ffffff");
  });
});
