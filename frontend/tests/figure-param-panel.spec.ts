import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import { KIND_GROUPS, KINDS, PALETTES, STYLE_PRESETS } from "@/constants/figure";
import { DEFAULT_STYLE, type CustomStyle } from "@/utils/figureStyle";
import FigureStylePanel from "@/components/figure/FigureStylePanel.vue";

/**
 * V4-2：样式抽屉 → Origin 式常驻参数面板（2026-12-20）。
 *
 * 这一层守三件容易「看着对、其实没接上」的事：
 *
 * 1. **分组顺序**：图型 / 标题与坐标轴 / 字号 / 配色 / 图例 必须排在前面（按用户的调参顺序），
 *    且每组标题真的渲染出来 —— 旧版是一长条无标题控件，找字号要翻。
 * 2. **图型下拉**：10 种图型按 3 组、一个不少；选一个 emit `pick-kind` 的是**新值**，
 *    不是旧的 `kind`（写错成 `emit('pick-kind', props.kind)` 也「有事件」但图不会变）。
 * 3. **折叠**：点组标题 → `aria-expanded` 变 false 且该组控件被 `display:none` 藏起来；再点回来。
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

function mountPanel(over: Record<string, unknown> = {}) {
  return mount(FigureStylePanel, {
    props: { ...baseProps, ...models, ...over },
    global: { stubs: STUBS },
  });
}

describe("FigureStylePanel 参数面板（V4-2）", () => {
  it("分组标题按调参顺序出现：图型 → 标题与坐标轴 → 字号 → 配色 → 图例 → …", () => {
    const wrapper = mountPanel();
    const titles = wrapper.findAll(".param-sec__title").map((el) => el.text().trim());
    expect(titles.slice(0, 5)).toEqual(["图型", "标题与坐标轴", "字号", "配色", "图例"]);
    expect(titles).toContain("网格与数值标签");
    expect(titles).toContain("图形与比例");
    expect(titles).toContain("期刊预设");
    expect(titles.some((t) => t.startsWith("我的样式"))).toBe(true);
  });

  it("图型下拉：3 个 optgroup、10 个选项（与左栏 01 同一份 KINDS）", () => {
    const wrapper = mountPanel();
    const groups = wrapper.findAll(".param-kind optgroup");
    expect(groups).toHaveLength(KIND_GROUPS.length);
    expect(groups.map((g) => g.attributes("label"))).toEqual(KIND_GROUPS);
    expect(wrapper.findAll(".param-kind option")).toHaveLength(KINDS.length);
    expect((wrapper.find(".param-kind").element as HTMLSelectElement).value).toBe("bar");
  });

  it("图型下拉选中新值 → emit pick-kind 带的是新值", async () => {
    const wrapper = mountPanel();
    await wrapper.find(".param-kind").setValue("coef");
    expect(wrapper.emitted("pick-kind")?.[0]).toEqual(["coef"]);
  });

  it("图型下拉选回当前值时不 emit（不是用户改的，不记历史）", async () => {
    const wrapper = mountPanel();
    await wrapper.find(".param-kind").setValue("bar");
    expect(wrapper.emitted("pick-kind")).toBeUndefined();
  });

  it("点组标题折叠：aria-expanded 变 false，该组控件 display:none；再点展开", async () => {
    const wrapper = mountPanel();
    const head = wrapper.findAll(".param-sec__head")[2]; // 字号
    expect(head.attributes("aria-expanded")).toBe("true");
    const body = wrapper.findAll(".param-sec__body")[2];
    expect((body.element as HTMLElement).style.display).not.toBe("none");

    await head.trigger("click");
    expect(head.attributes("aria-expanded")).toBe("false");
    expect((body.element as HTMLElement).style.display).toBe("none");

    await head.trigger("click");
    expect(head.attributes("aria-expanded")).toBe("true");
    expect((body.element as HTMLElement).style.display).not.toBe("none");
  });

  it("配色：色块数与 PALETTES 一致；点第二套 emit update:paletteIndex + commit，并显示当前配色名", async () => {
    const wrapper = mountPanel();
    const palettes = wrapper.findAll(".palette");
    expect(palettes).toHaveLength(PALETTES.length);
    expect(wrapper.find(".param-sec:nth-of-type(4) .field__hint").text()).toContain(
      `当前配色：${PALETTES[0].name}`,
    );

    await palettes[1].trigger("click");
    expect(wrapper.emitted("update:paletteIndex")?.[0]).toEqual([1]);
    expect(wrapper.emitted("commit")).toHaveLength(1);
  });

  it("配色：选中那套 aria-pressed=true，其余 false", () => {
    const wrapper = mountPanel({ paletteIndex: 4 });
    const pressed = wrapper.findAll(".palette").map((b) => b.attributes("aria-pressed"));
    expect(pressed.filter((v) => v === "true")).toHaveLength(1);
    expect(pressed[4]).toBe("true");
  });

  it("图例位置/画布比例沿用旧控件；柱宽只对 bar、线宽只对 line/radar 出现", () => {
    // 只查 .field__label：正文提示里天然有「柱宽、线宽」这几个字（存样式那段说明），
    // 拿整段 text() 判会永远命中。
    const labels = (w: ReturnType<typeof mountPanel>) =>
      w.findAll(".field__label").map((el) => el.text().trim());

    const bar = mountPanel();
    expect(labels(bar).some((t) => t.startsWith("柱宽"))).toBe(true);
    expect(labels(bar).some((t) => t.startsWith("线宽"))).toBe(false);

    const line = mountPanel({ kind: "line" });
    expect(labels(line).some((t) => t.startsWith("线宽"))).toBe(true);
    expect(labels(line).some((t) => t.startsWith("柱宽"))).toBe(false);
    expect(labels(line)).toContain("平滑曲线");
    expect(labels(line)).toContain("面积填充");

    const coef = mountPanel({ kind: "coef" });
    expect(labels(coef).some((t) => t.startsWith("柱宽"))).toBe(false);
    expect(labels(coef).some((t) => t.startsWith("线宽"))).toBe(false);
  });

  it("饼图/雷达图：X/Y 轴名 inputs 禁用", () => {
    const wrapper = mountPanel({ kind: "pie" });
    const inputs = wrapper.findAll('input[aria-label="X 轴名"], input[aria-label="Y 轴名"]');
    expect(inputs).toHaveLength(2);
    expect(inputs.every((i) => i.attributes("disabled") !== undefined)).toBe(true);
  });

  it("期刊预设：三套都在；当前样式匹配哪套就高亮哪套，并显示该套的说明", () => {
    const wrapper = mountPanel({ currentStyle: { ...STYLE_PRESETS[1].style } });
    expect(wrapper.findAll(".preset")).toHaveLength(3);
    expect(wrapper.findAll(".preset--active")).toHaveLength(1);
    expect(wrapper.find(".preset--active").text()).toContain(STYLE_PRESETS[1].label);
    expect(wrapper.text()).toContain(STYLE_PRESETS[1].hint);
  });

  it("我的样式：存下 / 套用 / 删除照旧（事件名未改）", async () => {
    const wrapper = mountPanel({
      customStyles: [{ id: "x1", name: "我的样式", style: DEFAULT_STYLE }],
    });
    await wrapper.find(".custom__apply").trigger("click");
    expect(wrapper.emitted("apply-custom")?.[0]).toEqual(["x1"]);
    await wrapper.find(".custom__del").trigger("click");
    expect(wrapper.emitted("delete-custom")?.[0]).toEqual(["x1"]);

    await wrapper.find(".custom-save input").setValue("新样式");
    await wrapper.find(".custom-save").trigger("submit");
    expect(wrapper.emitted("save-custom")?.[0]).toEqual(["新样式"]);
  });
});
