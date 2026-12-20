import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import FigureDataPanel from "@/components/figure/FigureDataPanel.vue";
import FigureToolbar from "@/components/figure/FigureToolbar.vue";
import type { ChartKind, DataRow, SeriesCfg } from "@/types/figure";

/**
 * 两步流重排（B5-17）。
 *
 * ## 这一层要守的是什么
 *
 * 重排本身是「把控件藏起来」，最容易出的错不是崩溃，而是**藏错了**：
 *
 * 1. **表格列跟着 series 全渲染** → 6 个系列里 3 个 show=false 也占列，
 *    300px 左栏被撑爆，数字被截成 `-0.13`（实测过）。
 *    判据不是「列数对」，而是「勾掉一列之后，剩下列取的是原来的第几个值」——
 *    用过滤后的序号去取 `VALUE_KEYS[index]` 会整体左移，数据静默错位。
 * 2. **标注轨收起来时 annTool 还停在 rect** → 标注层继续接管鼠标，
 *    画布点不动、hover 没 tooltip，界面上没有任何提示。
 *    这条在 FigureView 里，浏览器验收覆盖，这里不重复。
 * 3. **「更多」下拉少接一条命令** → 点了没反应，而菜单项看起来是好的。
 */

const SERIES: SeriesCfg[] = [
  { name: "估计值", show: true },
  { name: "95% 置信下界", show: true },
  { name: "95% 置信上界", show: true },
  { name: "系列 4", show: false },
  { name: "系列 5", show: false },
  { name: "系列 6", show: false },
];

const ROWS: DataRow[] = [
  { category: "票据市场统一", a: -0.081, b: -0.132, c: -0.03 },
  { category: "企业规模", a: 0.214, b: 0.108, c: 0.32 },
];

/**
 * 挂载左栏。
 *
 * `over` 用 `Partial<...>` 而不是 `Record<string, unknown>`：后者会让
 * `props.series` 的类型退化成 `unknown`（`over.series ?? SERIES` 推出 `{}`），
 * `vue-tsc` 直接报 TS2740 —— 单测能过、类型检查红，是那种「跑起来都对、
 * 只在 CI 里挂」的错法。
 */
type DataOverrides = {
  kind?: ChartKind;
  series?: SeriesCfg[];
  valueColumnCount?: number;
};

function mountData(over: DataOverrides = {}) {
  return mount(FigureDataPanel, {
    props: {
      kind: over.kind ?? ("coef" as ChartKind),
      rows: ROWS,
      series: over.series ?? SERIES,
      activeScenario: "",
      canSplit: false,
      mergeCount: 0,
      mergeBlockReason: () => "",
      errorBar: "none" as const,
      valueColumnCount: over.valueColumnCount ?? 3,
      twoPanel: false,
    },
    global: {
      stubs: {
        "el-select": true,
        "el-option": true,
        "el-switch": true,
        "el-checkbox": true,
        "el-dropdown": true,
        "el-dropdown-menu": true,
        "el-dropdown-item": true,
      },
    },
  });
}

describe("FigureDataPanel：首屏只剩两步", () => {
  it("只有 01 / 02 两个步骤编号，场景模板不再占首屏", () => {
    const wrapper = mountData();
    expect(wrapper.findAll(".figure__step-no").map((el) => el.text())).toEqual(["01", "02"]);
    // 场景按钮一个都不该在（已收进「导入 ▾」）
    expect(wrapper.findAll(".scene")).toHaveLength(0);
  });

  it("十个图型按钮全在（减的是同时可见，不是功能）", () => {
    const wrapper = mountData();
    expect(wrapper.findAll(".kind")).toHaveLength(10);
  });

  it("设置区默认收起，误差棒/两联图都不渲染", () => {
    const wrapper = mountData();
    expect(wrapper.find(".figure__settings").exists()).toBe(false);
  });

  it("点「设置」后展开，且误差棒与两联图一起出现", async () => {
    const wrapper = mountData({ kind: "bar" as ChartKind });
    const settingsBtn = wrapper
      .findAll("button.mini")
      .find((btn) => btn.text().includes("设置"));
    expect(settingsBtn).toBeDefined();
    await settingsBtn!.trigger("click");
    expect(wrapper.find(".figure__settings").exists()).toBe(true);
    const hint = wrapper.text();
    expect(hint).toContain("误差棒");
    expect(hint).toContain("两联图");
    expect(hint).toContain("列设置");
  });
});

describe("FigureDataPanel：表格只渲染勾选的列", () => {
  it("默认 3 列（而非 6 列）", () => {
    const wrapper = mountData();
    expect(wrapper.findAll(".tbl thead .tbl__num")).toHaveLength(3);
  });

  it("勾掉第 2 列后剩下两列取的是原第 1、3 列的值（不是左移）", () => {
    const series: SeriesCfg[] = [
      { name: "估计值", show: true },
      { name: "置信下界", show: false },
      { name: "置信上界", show: true },
    ];
    const wrapper = mountData({ series });
    const headers = wrapper.findAll(".tbl thead .tbl__num").map((el) => el.text());
    expect(headers).toEqual(["估计值", "置信上界"]);

    // 第一行两个输入框：-0.081（a）与 -0.03（c）。
    // 若按过滤后序号取 VALUE_KEYS[1]，第二个会变成 b=-0.132 —— 错位但看着正常
    const inputs = wrapper.findAll(".tbl tbody tr")[0].findAll("input.tbl__input--num");
    expect(inputs).toHaveLength(2);
    expect((inputs[0].element as HTMLInputElement).value).toBe("-0.081");
    expect((inputs[1].element as HTMLInputElement).value).toBe("-0.03");
  });

  it("一列都没勾时给一句能照做的话，而不是只剩类别列", () => {
    const series: SeriesCfg[] = [{ name: "估计值", show: false }];
    const wrapper = mountData({ series });
    expect(wrapper.findAll(".tbl thead .tbl__num")).toHaveLength(0);
    expect(wrapper.find(".tbl__empty").exists()).toBe(true);
    expect(wrapper.find(".tbl__empty").text()).toContain("设置");
  });
});

describe("FigureToolbar：常驻只有 6 个入口", () => {
  const props = {
    fromTitle: "",
    exportHint: "2970 × 1668",
    annTool: "pointer" as const,
    annColor: "#c0392b",
    annotationsCount: 0,
    hasTextInput: false,
    pickedBar: null,
    legendFree: null,
    draggingLegend: false,
    legendHover: null,
    canUndo: false,
    canRedo: false,
    overrideCount: 0,
    themeAnnotation: [{ name: "红", value: "#c0392b" }],
    themeLabel: "学术蓝",
    annOpen: false,
    paramOpen: true,
  };

  /**
   * el-dropdown 必须**渲染默认插槽**，不能 `true`（真空壳）。
   *
   * 空壳下触发按钮不渲染，于是「更多 ▾」在断言里凭空消失 ——
   * 而它在浏览器里是在的，测试会给出「按钮少了」的错误结论。
   * 显式给 name 是为了 `findComponent({ name: "ElDropdown" })` 还能拿到它，
   * 用来逐条验证 command → 事件的映射。
   */
  const STUBS = {
    "el-dropdown": { name: "ElDropdown", template: "<div><slot /></div>" },
    "el-dropdown-menu": { template: "<div><slot /></div>" },
    "el-dropdown-item": { template: "<div><slot /></div>" },
  } as const;

  it("顶部一行 6 个按钮：导出 / 撤销 / 重做 / 标注 / 参数 / 更多（含下拉触发）", () => {
    const wrapper = mount(FigureToolbar, { props, global: { stubs: STUBS } });
    const bar = wrapper.find(".figure__toolbar");
    const labels = bar.findAll("button").map((el) => el.text());
    expect(labels).toEqual(["导出 PNG", "↶", "↷", "标注", "参数", "更多 ▾"]);
  });

  it("「参数」按钮的按下态跟 paramOpen 走，点了 emit toggle-param", async () => {
    const wrapper = mount(FigureToolbar, { props, global: { stubs: STUBS } });
    const paramBtn = () => wrapper.findAll(".figure__toolbar button").find((b) => b.text() === "参数")!;
    expect(paramBtn().attributes("aria-pressed")).toBe("true");
    await paramBtn().trigger("click");
    expect(wrapper.emitted("toggle-param")).toHaveLength(1);
    await wrapper.setProps({ paramOpen: false });
    expect(paramBtn().attributes("aria-pressed")).toBe("false");
  });

  it("标注轨默认不渲染，annOpen 后才出现", async () => {
    const wrapper = mount(FigureToolbar, { props, global: { stubs: STUBS } });
    expect(wrapper.find(".figure__anntool").exists()).toBe(false);
    await wrapper.setProps({ annOpen: true });
    expect(wrapper.find(".figure__anntool").exists()).toBe(true);
    expect(wrapper.findAll(".annbtn")).toHaveLength(4);
  });

  it("标注数 >0 时按钮显示计数（收起后仍能看出画过几笔）", () => {
    const wrapper = mount(FigureToolbar, {
      props: { ...props, annotationsCount: 3 },
      global: { stubs: STUBS },
    });
    const labels = wrapper.find(".figure__toolbar").findAll("button").map((el) => el.text());
    expect(labels).toContain("标注（3）");
  });

  it("改图条默认不渲染；选中柱子后才出现", async () => {
    const wrapper = mount(FigureToolbar, { props, global: { stubs: STUBS } });
    expect(wrapper.find(".figure__edittool").exists()).toBe(false);
    await wrapper.setProps({ pickedBar: { series: 0, data: 1 } });
    expect(wrapper.find(".figure__edittool").exists()).toBe(true);
  });

  it("「更多」的六个命令都接到事件上（点了没反应是这类菜单的典型错法）", async () => {
    const wrapper = mount(FigureToolbar, { props, global: { stubs: STUBS } });
    const dropdown = wrapper.findComponent({ name: "ElDropdown" });
    // stub 之后不会真的展开菜单，直接调组件里的分发函数更可靠：
    // 通过 vm 拿到 setup 暴露的方法在 <script setup> 下不可行，所以改用
    // 逐条触发 dropdown 的 command 事件 —— 与用户点菜单项走的是同一条路径。
    const map: [string, string][] = [
      ["composite", "add-to-composite"],
      ["library", "save-to-library"],
      ["upload", "open-upload"],
      ["save-draft", "save-draft"],
      ["load-draft", "load-draft"],
      ["reset", "reset"],
    ];
    for (const [command, event] of map) {
      dropdown.vm.$emit("command", command);
      await wrapper.vm.$nextTick();
      expect(wrapper.emitted(event), `command=${command} 应触发 ${event}`).toBeTruthy();
    }
  });
});
