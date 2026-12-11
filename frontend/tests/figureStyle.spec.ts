import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount } from "@vue/test-utils";

import { PALETTES, STYLE_PRESETS } from "@/constants/figure";
import {
  CUSTOM_STYLE_LIMIT,
  DEFAULT_STYLE,
  diffStyleKeys,
  loadCustomStyles,
  migrateLocalStyles,
  __isStyleMigrated,
  __resetStyleMigratedForTest,
  parseStyle,
  sameStyle,
  saveCustomStyles,
  upsertCustomStyle,
  type CustomStyle,
} from "@/utils/figureStyle";
import FigureStylePanel from "@/components/figure/FigureStylePanel.vue";

/**
 * 样式预设与自定义样式（B5-13）。
 *
 * 这一层的错法有两种，都不是崩溃型：
 * 1. **预设覆盖了标题** —— 用户点一下「双栏期刊」，自己写的标题变成示例文字；
 * 2. **坏数据静默生效** —— localStorage 里一条 `titleSize: "abc"` 写进 ref 后，
 *    滑块停在 16 而图按默认字号画，用户以为界面坏了。
 */

describe("STYLE_PRESETS", () => {
  it("三套预设都在，且都满足滑块范围", () => {
    // 范围与 FigureStylePanel 的 :min / :max 必须一致 —— 预设给一个超出范围的值，
    // 滑块会显示边界值而图按真值画，两者对不上
    const ranges: Record<string, [number, number]> = {
      titleSize: [12, 28],
      axisFontSize: [9, 18],
      barWidth: [6, 48],
      lineWidth: [1, 6],
    };
    expect(STYLE_PRESETS.map((item) => item.key)).toEqual(["single", "double", "cvd"]);
    for (const preset of STYLE_PRESETS) {
      for (const [key, [min, max]] of Object.entries(ranges)) {
        const value = preset.style[key as "titleSize"];
        expect(value, `${preset.key}.${key}=${value}`).toBeGreaterThanOrEqual(min);
        expect(value, `${preset.key}.${key}=${value}`).toBeLessThanOrEqual(max);
      }
    }
  });

  it("调色板索引都指向真实存在的配色", () => {
    // 索引越界时 `PALETTES[i].colors` 直接抛 undefined 错误，而错在渲染期，
    // 报错信息是「cannot read colors of undefined」，指不到预设
    for (const preset of STYLE_PRESETS) {
      expect(preset.style.paletteIndex).toBeLessThan(PALETTES.length);
      expect(preset.style.paletteIndex).toBeGreaterThanOrEqual(0);
    }
  });

  it("色盲安全预设指向 Okabe-Ito（正好 8 色）", () => {
    const cvd = STYLE_PRESETS.find((item) => item.key === "cvd");
    expect(cvd).toBeDefined();
    const palette = PALETTES[cvd!.style.paletteIndex];
    expect(palette.name).toContain("Okabe-Ito");
    // C10：8 色是固定值，不能增删
    expect(palette.colors).toHaveLength(8);
  });

  it("三套预设**不含**标题与轴名", () => {
    // 最重要的边界：预设是外观，不含内容。含了就等于「点一下预设冲掉用户写的标题」
    for (const preset of STYLE_PRESETS) {
      expect(preset.style).not.toHaveProperty("title");
      expect(preset.style).not.toHaveProperty("subtitle");
      expect(preset.style).not.toHaveProperty("xName");
      expect(preset.style).not.toHaveProperty("yName");
    }
  });

  it("单栏与双栏的字号是递增的（8pt→10pt 的换算结果）", () => {
    const single = STYLE_PRESETS.find((item) => item.key === "single")!.style;
    const double = STYLE_PRESETS.find((item) => item.key === "double")!.style;
    expect(single.axisFontSize).toBe(11); // 8pt ≈ 10.7px
    expect(double.axisFontSize).toBe(13); // 10pt ≈ 13.3px
    expect(double.axisFontSize).toBeGreaterThan(single.axisFontSize);
  });
});

describe("parseStyle", () => {
  it("合法对象原样返回", () => {
    const input = { ...DEFAULT_STYLE, titleSize: 20, legendPos: "bottom" as const };
    expect(parseStyle(input)).toEqual(input);
  });

  it("空对象回落成默认值", () => {
    expect(parseStyle({})).toEqual(DEFAULT_STYLE);
    expect(parseStyle(null)).toEqual(DEFAULT_STYLE);
    expect(parseStyle(undefined)).toEqual(DEFAULT_STYLE);
  });

  it("数字字符串被转成数字（localStorage 里什么都可能有）", () => {
    expect(parseStyle({ titleSize: "20" }).titleSize).toBe(20);
  });

  it("超范围被钳到边界而不是丢弃整条", () => {
    // 用户自存样式里只有一个字段写坏时，保留其余 11 个更合理
    const parsed = parseStyle({ titleSize: 999, axisFontSize: 1, barWidth: 0, lineWidth: 99 });
    expect(parsed.titleSize).toBe(28);
    expect(parsed.axisFontSize).toBe(9);
    expect(parsed.barWidth).toBe(6);
    expect(parsed.lineWidth).toBe(6);
  });

  it("非数字回落成默认值", () => {
    expect(parseStyle({ titleSize: "abc" }).titleSize).toBe(DEFAULT_STYLE.titleSize);
    expect(parseStyle({ titleSize: NaN }).titleSize).toBe(DEFAULT_STYLE.titleSize);
    expect(parseStyle({ titleSize: Infinity }).titleSize).toBe(DEFAULT_STYLE.titleSize);
  });

  it("调色板索引越界回落成 0", () => {
    // 越界会让 `PALETTES[i].colors` 抛错，且报错指不到源头
    expect(parseStyle({ paletteIndex: 99 }).paletteIndex).toBe(0);
    expect(parseStyle({ paletteIndex: -1 }).paletteIndex).toBe(0);
    expect(parseStyle({ paletteIndex: 1.5 }).paletteIndex).toBe(0);
  });

  it("非法枚举回落成默认值", () => {
    expect(parseStyle({ legendPos: "middle" }).legendPos).toBe(DEFAULT_STYLE.legendPos);
    expect(parseStyle({ ratio: "2:1" }).ratio).toBe(DEFAULT_STYLE.ratio);
  });

  it("合法枚举被保留", () => {
    expect(parseStyle({ legendPos: "none" }).legendPos).toBe("none");
    expect(parseStyle({ ratio: "3:4" }).ratio).toBe("3:4");
  });

  it("布尔字段非布尔回落成默认值", () => {
    expect(parseStyle({ showLabel: "yes" }).showLabel).toBe(DEFAULT_STYLE.showLabel);
    expect(parseStyle({ showGridX: 1 }).showGridX).toBe(DEFAULT_STYLE.showGridX);
    expect(parseStyle({ showLabel: true }).showLabel).toBe(true);
  });
});

describe("sameStyle / diffStyleKeys", () => {
  it("完全一致判 true", () => {
    expect(sameStyle(DEFAULT_STYLE, { ...DEFAULT_STYLE })).toBe(true);
  });

  it("差一个字段判 false", () => {
    expect(sameStyle(DEFAULT_STYLE, { ...DEFAULT_STYLE, titleSize: 17 })).toBe(false);
  });

  it("diff 列出差异字段名", () => {
    const other = { ...DEFAULT_STYLE, titleSize: 17, legendPos: "none" as const };
    expect(diffStyleKeys(DEFAULT_STYLE, other).sort()).toEqual(["legendPos", "titleSize"]);
  });

  it("无差异返回空数组", () => {
    expect(diffStyleKeys(DEFAULT_STYLE, { ...DEFAULT_STYLE })).toEqual([]);
  });
});

describe("upsertCustomStyle", () => {
  const style = { ...DEFAULT_STYLE, titleSize: 20 };

  it("新增排在最前", () => {
    const list = upsertCustomStyle([], "我的", style);
    expect(list).toHaveLength(1);
    expect(list[0].name).toBe("我的");
    expect(list[0].style.titleSize).toBe(20);
    expect(list[0].id).not.toBe("");
  });

  it("同名覆盖而不是新增", () => {
    // 用户调完再点「存下」用同一个名字，想的是「更新这套」
    const first = upsertCustomStyle([], "我的", style);
    const second = upsertCustomStyle(first, "我的", { ...style, titleSize: 22 });
    expect(second).toHaveLength(1);
    expect(second[0].id).toBe(first[0].id); // id 不变，列表不闪
    expect(second[0].style.titleSize).toBe(22);
  });

  it("名字前后空白被裁掉，裁完为空则不动", () => {
    const list = upsertCustomStyle([], "  我的  ", style);
    expect(list[0].name).toBe("我的");
    expect(upsertCustomStyle([], "   ", style)).toEqual([]);
  });

  it("名字过长被截到 20 字", () => {
    const list = upsertCustomStyle([], "一".repeat(40), style);
    expect(list[0].name).toHaveLength(20);
  });

  it("超过上限时保留最新的，挤掉最旧的", () => {
    let list: CustomStyle[] = [];
    for (let i = 0; i < CUSTOM_STYLE_LIMIT + 3; i += 1) {
      list = upsertCustomStyle(list, `样式${i}`, style);
    }
    expect(list).toHaveLength(CUSTOM_STYLE_LIMIT);
    expect(list[0].name).toBe(`样式${CUSTOM_STYLE_LIMIT + 2}`);
    expect(list.some((item) => item.name === "样式0")).toBe(false);
  });

  it("不改入参", () => {
    const original: CustomStyle[] = [];
    upsertCustomStyle(original, "我的", style);
    expect(original).toHaveLength(0);
  });
});

describe("loadCustomStyles / saveCustomStyles", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("没有存过时返回空数组", () => {
    expect(loadCustomStyles()).toEqual([]);
  });

  it("存了能读回来", () => {
    const list = upsertCustomStyle([], "我的", { ...DEFAULT_STYLE, titleSize: 20 });
    expect(saveCustomStyles(list)).toBe(true);
    const loaded = loadCustomStyles();
    expect(loaded).toHaveLength(1);
    expect(loaded[0].name).toBe("我的");
    expect(loaded[0].style.titleSize).toBe(20);
  });

  it("JSON 坏掉返回空数组（不让绘图页打不开）", () => {
    window.localStorage.setItem("scia.figure.customStyles", "{不是 JSON");
    expect(loadCustomStyles()).toEqual([]);
  });

  it("顶层不是数组返回空数组", () => {
    window.localStorage.setItem("scia.figure.customStyles", '{"a":1}');
    expect(loadCustomStyles()).toEqual([]);
  });

  it("单条坏数据只跳过它自己", () => {
    window.localStorage.setItem(
      "scia.figure.customStyles",
      JSON.stringify([
        { id: "a", name: "好的", style: { titleSize: 20 } },
        "这不是对象",
        { id: "b", name: "也是好的", style: { titleSize: 18 } },
      ]),
    );
    const loaded = loadCustomStyles();
    expect(loaded.map((item) => item.name)).toEqual(["好的", "也是好的"]);
    // 残缺的 style 用默认值补齐
    expect(loaded[0].style.legendPos).toBe(DEFAULT_STYLE.legendPos);
    expect(loaded[0].style.titleSize).toBe(20);
  });

  it("缺 id 时补一个（不补会让两条同名项在列表里互相顶掉）", () => {
    window.localStorage.setItem(
      "scia.figure.customStyles",
      JSON.stringify([{ name: "无 id", style: {} }]),
    );
    const loaded = loadCustomStyles();
    expect(loaded[0].id).not.toBe("");
  });

  it("写入失败返回 false（存储满时不能静默吞掉）", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    expect(saveCustomStyles([])).toBe(false);
  });
});

describe("FigureStylePanel 的预设区", () => {
  /**
   * 轻量 stub：这 5 条断言只验「点按钮 emit 了哪个 key / 按钮是否 disabled」，
   * 与 Element Plus 组件内部无关。
   *
   * 不 `import ElementPlus` 有两个原因：① 整包会把 EP 的 CSS/JS 拖进本文件的
   * transform，并发跑时加剧 vitest 写转换缓存的 EPERM 竞态（实测本文件会被
   * 整包跳过）；② 全量注册要 300ms 以上，而这 5 条只值 10ms。
   */
  const STUBS = {
    "el-slider": true,
    "el-radio-group": true,
    "el-radio-button": true,
    "el-switch": true,
  } as const;

  const baseProps = {
    kind: "bar" as const,
    axisHint: "",
    currentStyle: { ...DEFAULT_STYLE },
    customStyles: [] as CustomStyle[],
  };

  /** 17 个 defineModel 都要给初值，否则 mount 时 assert required 失败。 */
  const models = {
    title: "标题",
    subtitle: "",
    xName: "X",
    yName: "Y",
    titleSize: 16,
    axisFontSize: 12,
    paletteIndex: 0,
    legendPos: "top" as const,
    showLabel: false,
    showGridX: false,
    showGridY: true,
    barWidth: 20,
    lineWidth: 2,
    smooth: false,
    area: false,
    ratio: "16:9" as const,
  };

  it("点预设按钮 emit key（面板自己不改任何值）", async () => {
    const wrapper = mount(FigureStylePanel, { props: { ...baseProps, ...models }, global: { stubs: STUBS } });
    const buttons = wrapper.findAll(".preset");
    expect(buttons).toHaveLength(3);
    await buttons[1].trigger("click");
    expect(wrapper.emitted("apply-preset")?.[0]).toEqual(["double"]);
  });

  it("当前样式与某预设一致时高亮那一套", () => {
    const wrapper = mount(FigureStylePanel, {
      props: { ...baseProps, ...models, currentStyle: { ...STYLE_PRESETS[0].style } },
      global: { stubs: STUBS },
    });
    const active = wrapper.findAll(".preset--active");
    expect(active).toHaveLength(1);
    expect(active[0].text()).toContain(STYLE_PRESETS[0].label);
  });

  it("不匹配任何预设时不亮任何一套", () => {
    const wrapper = mount(FigureStylePanel, { props: { ...baseProps, ...models }, global: { stubs: STUBS } });
    expect(wrapper.findAll(".preset--active")).toHaveLength(0);
  });

  it("自定义样式列表可套用、可删", async () => {
    const wrapper = mount(FigureStylePanel, {
      props: {
        ...baseProps,
        ...models,
        customStyles: [{ id: "x1", name: "我的样式", style: DEFAULT_STYLE }],
      },
      global: { stubs: STUBS },
    });
    await wrapper.find(".custom__apply").trigger("click");
    expect(wrapper.emitted("apply-custom")?.[0]).toEqual(["x1"]);
    await wrapper.find(".custom__del").trigger("click");
    expect(wrapper.emitted("delete-custom")?.[0]).toEqual(["x1"]);
  });

  it("名字为空时「存下」不可点", async () => {
    const wrapper = mount(FigureStylePanel, { props: { ...baseProps, ...models }, global: { stubs: STUBS } });
    const saveBtn = wrapper.find(".custom-save__btn");
    expect(saveBtn.attributes("disabled")).toBeDefined();
    await wrapper.find(".custom-save input").setValue("新样式");
    expect(wrapper.find(".custom-save__btn").attributes("disabled")).toBeUndefined();
    await wrapper.find(".custom-save").trigger("submit");
    expect(wrapper.emitted("save-custom")?.[0]).toEqual(["新样式"]);
  });
});

/* ============================================================
 * D2：从 localStorage 迁到服务端
 * ============================================================ */

describe("migrateLocalStyles", () => {
  beforeEach(() => {
    window.localStorage.clear();
    __resetStyleMigratedForTest();
  });

  afterEach(() => {
    window.localStorage.clear();
  });

  function seedLocal(list: CustomStyle[]): void {
    saveCustomStyles(list);
  }

  it("把本机存的样式逐条推上去", async () => {
    seedLocal([
      { id: "a", name: "期刊 A", style: { ...DEFAULT_STYLE, titleSize: 20 } },
      { id: "b", name: "期刊 B", style: { ...DEFAULT_STYLE, lineWidth: 4 } },
    ]);
    const pushed: [string, number][] = [];
    const result = await migrateLocalStyles(async (name, style) => {
      pushed.push([name, style.titleSize]);
    });
    expect(result.migrated).toBe(true);
    expect(result.pushed).toBe(2);
    expect(pushed).toEqual([
      ["期刊 A", 20],
      ["期刊 B", 16],
    ]);
  });

  it("迁完写标记，第二次不再重复推", async () => {
    seedLocal([{ id: "a", name: "期刊 A", style: DEFAULT_STYLE }]);
    await migrateLocalStyles(async () => undefined);

    let calls = 0;
    const again = await migrateLocalStyles(async () => {
      calls += 1;
    });
    expect(again.migrated).toBe(false);
    expect(calls).toBe(0);
    expect(__isStyleMigrated()).toBe(true);
  });

  it("本机没有数据时直接写标记，不推任何东西", async () => {
    const result = await migrateLocalStyles(async () => {
      throw new Error("不该被调用");
    });
    expect(result.migrated).toBe(false);
    expect(result.pushed).toBe(0);
    expect(__isStyleMigrated()).toBe(true);
  });

  it("某一条失败**不写**标记，下次会重试", async () => {
    /* 写了标记就等于「这次迁过了」，失败的几条永远上不去且没有任何提示。
       这是「静默丢数据」的典型形态，必须守住。 */
    seedLocal([
      { id: "a", name: "能过的", style: DEFAULT_STYLE },
      { id: "b", name: "会失败的", style: DEFAULT_STYLE },
    ]);
    let attempt = 0;
    const result = await migrateLocalStyles(async (name) => {
      attempt += 1;
      if (name === "会失败的") throw new Error("网络断了");
      return undefined;
    });
    expect(result.pushed).toBe(1);
    expect(result.failed).toBe(1);
    expect(attempt).toBe(2);
    expect(__isStyleMigrated()).toBe(false);

    // 第二次重试：这次都成功
    const retry = await migrateLocalStyles(async () => undefined);
    expect(retry.migrated).toBe(true);
    expect(retry.pushed).toBe(2);
    expect(__isStyleMigrated()).toBe(true);
  });

  it("迁完不删本机数据（失败的那部分只在这里）", async () => {
    seedLocal([{ id: "a", name: "留着的", style: DEFAULT_STYLE }]);
    await migrateLocalStyles(async () => undefined);
    // 本机那份还在 —— 它是最后的兜底
    expect(loadCustomStyles().length).toBe(1);
    expect(loadCustomStyles()[0].name).toBe("留着的");
  });

  it("本机数据坏掉时不炸，当作没有数据", async () => {
    window.localStorage.setItem("scia.figure.customStyles", "{not json");
    const result = await migrateLocalStyles(async () => {
      throw new Error("不该被调用");
    });
    expect(result.migrated).toBe(false);
    expect(result.failed).toBe(0);
  });
});
