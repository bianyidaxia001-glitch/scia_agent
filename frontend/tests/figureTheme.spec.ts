import { describe, expect, it } from "vitest";

import { PALETTES, STYLE_PRESETS, THEMES } from "@/constants/figure";
import { ANNOTATION_COLORS } from "@/utils/annotation";
import {
  annotationColorsOf,
  isColorInTheme,
  pickAnnotationColor,
  seriesColorsOf,
  themeByIndex,
} from "@/utils/figureTheme";

/**
 * 颜色主题（B5-18）。
 *
 * 这一层最贵的错法是**作用域串了**：
 *
 * - 把 PDF 阅读器的标注色（`ANNOTATION_COLORS`）也改成跟绘图主题走
 *   → 用户给文献划重点的颜色会随「图表配色」变，两件无关的事被绑在一起；
 * - 换主题时把**已经画上去的标注**改色 → 改用户的图，等于数据损失；
 * - `paletteIndex` 越界（旧草稿）时直接读 `THEMES[i].series` → 渲染期抛错，
 *   报错信息指不到「草稿索引过期」。
 */

describe("THEMES", () => {
  it("每套主题都同时有数据色与记号色（成对定义）", () => {
    // 「成对」是这一项的核心：拆成两张表时加一套配色会忘加记号色，
    // 用户切过去就看到「新柱子 + 旧红框」
    for (const theme of THEMES) {
      expect(theme.key).not.toBe("");
      expect(theme.label).not.toBe("");
      expect(theme.series.length).toBeGreaterThanOrEqual(3);
      expect(theme.annotation.length).toBeGreaterThanOrEqual(3);
      for (const color of theme.series) expect(color).toMatch(/^#[0-9a-fA-F]{6}$/);
      for (const item of theme.annotation) {
        expect(item.name).not.toBe("");
        expect(item.value).toMatch(/^#[0-9a-fA-F]{6}$/);
      }
    }
  });

  it("key 不重复（重复会让「按 key 找主题」拿到错的那套）", () => {
    const keys = THEMES.map((item) => item.key);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("首套仍是「学术蓝」，且记号色与老常量一致", () => {
    // 老用户升级后画面必须一模一样。首套的记号色若变了，
    // 他打开旧稿会看到「红框变砖红」这种无从解释的变化
    const first = THEMES[0];
    expect(first.key).toBe("academic");
    expect(first.annotation.map((item) => item.value)).toEqual(
      ANNOTATION_COLORS.map((item) => item.value),
    );
  });

  it("色盲安全那套的 8 色顺序未变（C10）", () => {
    const okabe = THEMES.find((item) => item.key === "okabe")!;
    expect(okabe.series).toEqual([
      "#000000",
      "#E69F00",
      "#56B4E9",
      "#009E73",
      "#F0E442",
      "#0072B2",
      "#D55E00",
      "#CC79A7",
    ]);
  });

  it("色盲那套的记号色跳过黄色（白底对比度不够）", () => {
    const okabe = THEMES.find((item) => item.key === "okabe")!;
    expect(okabe.annotation.some((item) => item.value === "#F0E442")).toBe(false);
  });
});

describe("PALETTES 与 THEMES 的关系", () => {
  it("PALETTES 是 THEMES 的数据色派生（顺序与长度一致）", () => {
    // 两张表若各写一份，加主题时必然漂移
    expect(PALETTES).toHaveLength(THEMES.length);
    PALETTES.forEach((palette, index) => {
      expect(palette.colors).toEqual(THEMES[index].series);
      expect(palette.name).toBe(THEMES[index].label);
    });
  });

  it("STYLE_PRESETS 的 paletteIndex 都指向真实主题", () => {
    for (const preset of STYLE_PRESETS) {
      expect(preset.style.paletteIndex).toBeLessThan(THEMES.length);
    }
  });

  it("色盲预设指向 okabe", () => {
    const cvd = STYLE_PRESETS.find((item) => item.key === "cvd")!;
    expect(THEMES[cvd.style.paletteIndex].key).toBe("okabe");
  });
});

describe("themeByIndex", () => {
  it("合法索引返回对应主题", () => {
    expect(themeByIndex(0).key).toBe("academic");
    expect(themeByIndex(4).key).toBe("okabe");
  });

  it("越界回落成第一套（旧草稿可能存着已被删的主题索引）", () => {
    // 不兜底的话 `THEMES[i].series` 会抛「cannot read series of undefined」，
    // 报错位置在渲染期，信息指不到源头
    expect(themeByIndex(99).key).toBe("academic");
    expect(themeByIndex(-1).key).toBe("academic");
    expect(themeByIndex(1.5).key).toBe("academic");
    expect(themeByIndex(NaN).key).toBe("academic");
  });
});

describe("seriesColorsOf / annotationColorsOf", () => {
  it("按索引取数据色", () => {
    expect(seriesColorsOf(1)).toEqual(THEMES[1].series);
    expect(seriesColorsOf(99)).toEqual(THEMES[0].series);
  });

  it("按索引取记号色", () => {
    expect(annotationColorsOf(2).map((item) => item.value)).toEqual(
      THEMES[2].annotation.map((item) => item.value),
    );
  });

  it("每套主题至少有一个记号色（`[0]` 不会取到 undefined）", () => {
    for (let i = 0; i < THEMES.length; i += 1) {
      expect(annotationColorsOf(i)[0]?.value).toMatch(/^#[0-9a-fA-F]{6}$/);
    }
  });
});

describe("isColorInTheme", () => {
  it("数据色算在主题里", () => {
    expect(isColorInTheme(0, THEMES[0].series[0])).toBe(true);
  });

  it("记号色算在主题里", () => {
    expect(isColorInTheme(0, THEMES[0].annotation[0].value)).toBe(true);
  });

  it("大小写不敏感（草稿里可能存小写）", () => {
    expect(isColorInTheme(4, "#d55e00")).toBe(true);
    expect(isColorInTheme(4, "#D55E00")).toBe(true);
  });

  it("别的主题的颜色不算", () => {
    // 学术蓝的红不在色盲那套里
    expect(isColorInTheme(4, "#d92b2b")).toBe(false);
  });

  it("空串不算", () => {
    expect(isColorInTheme(0, "")).toBe(false);
  });
});

describe("pickAnnotationColor", () => {
  it("原色还在新主题里就保留（不打断用户的选择）", () => {
    const color = THEMES[0].annotation[1].value;
    expect(pickAnnotationColor(0, color)).toBe(color);
  });

  it("原色不在新主题里则换成新主题第一记号色", () => {
    // 学术蓝的红 → 色盲那套没有红
    expect(pickAnnotationColor(4, "#d92b2b")).toBe(THEMES[4].annotation[0].value);
  });

  it("返回值一定属于当前主题（调用方不必再判）", () => {
    for (let i = 0; i < THEMES.length; i += 1) {
      const picked = pickAnnotationColor(i, "#123456");
      expect(isColorInTheme(i, picked)).toBe(true);
    }
  });

  it("索引越界时按第一套算", () => {
    expect(pickAnnotationColor(99, "#d92b2b")).toBe("#d92b2b");
  });
});

describe("作用域隔离：《绘图标注色》与《文献高亮色》是两份东西", () => {
  it("utils/annotation 的 ANNOTATION_COLORS 保持原样（绘图标注用）", () => {
    // B5-18 改的是「图的记号色从哪里来」（主题），但这份常量本身没变 ——
    // 首套主题仍与它逐一对应，所以老稿子打开画面一模一样。
    expect(ANNOTATION_COLORS).toHaveLength(5);
    expect(ANNOTATION_COLORS[0]).toEqual({ name: "红", value: "#d92b2b" });
    const others = THEMES.slice(1).map((theme) => theme.annotation.map((i) => i.value).join(","));
    expect(others).not.toContain(ANNOTATION_COLORS.map((i) => i.value).join(","));
  });

  it("utils/annotationCoords 的 ANNOTATION_COLORS 与主题完全无关（PDF 文献高亮）", async () => {
    // ⚠️ 工程里有**两个同名常量**：
    //   utils/annotation.ts       → 十六进制（红/橙/蓝/绿/黑），绘图标注
    //   utils/annotationCoords.ts → CSS 变量（黄/绿/蓝/粉/灰、半透明），PDF 文献高亮
    // 这条测试守的是「后者一行没被改」：它的值是 `var(--mark-*)`，与主题的
    // 十六进制色值形态都不同 —— 若将来有人把它们合并，这里立刻红。
    const { ANNOTATION_COLORS: PDF_COLORS } = await import("@/utils/annotationCoords");
    expect(PDF_COLORS).toHaveLength(5);
    for (const item of PDF_COLORS) {
      expect(item.cssVar.startsWith("var(--mark-")).toBe(true);
      expect(item.inkVar.startsWith("var(--mark-")).toBe(true);
    }
    // 两套色板的「值」集合没有任何交集 —— 它们确实不是同一份东西
    const pdfValues = new Set(PDF_COLORS.map((item) => item.value));
    for (const item of ANNOTATION_COLORS) {
      expect(pdfValues.has(item.value as never)).toBe(false);
    }
  });
});
