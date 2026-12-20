/**
 * 方案卡「用它做综述」（B4-26）。
 *
 * ## 为什么这个动作要单独测
 *
 * 它是「选题 → 综述」这条链路唯一的入口。三个失败模式**用户都看不出来**：
 *
 * 1. 按钮渲染了但点了不 emit（`@click` 绑错成 `useForReview()` 提前调用）→
 *    「点了没反应」，而控制台干净；
 * 2. 标题是空白串时按钮仍可点 → 跳到综述页，主题只有一个空格，
 *    检索恒为空、页面不报错；
 * 3. emit 的值没清洗 → 主题带前后空白，用户看到输入框里「像是有字」
 *    但搜不到东西。
 *
 * 三条都在这里钉住。样式不测（那是 `_audit.mjs` 的活）。
 */
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import ElementPlus from "element-plus";

import PlanCard from "@/components/PlanCard.vue";
import type { TopicPlanItem } from "@/api/topics";
import { reviewTopicOfPlan } from "@/utils/topic-plan";

/** 与 `TopicPlanItem` 对齐的最小方案：只填渲染必需字段。 */
function plan(overrides: Partial<TopicPlanItem> = {}): TopicPlanItem {
  return {
    title: "激光功率对 SLM 致密度的影响机制",
    reason: "现有研究在 200–300W 区间结论不一致",
    doc_ids: ["d1"],
    ...overrides,
  } as TopicPlanItem;
}

/** 挂载一张卡（el-button / el-tooltip / el-tag 都要真渲染，所以挂全量 Element）。 */
function mountCard(item: TopicPlanItem) {
  return mount(PlanCard, {
    props: { plan: item, index: 0 },
    global: { plugins: [ElementPlus] },
  });
}

describe("reviewTopicOfPlan（判据的单一来源）", () => {
  it("正常标题原样返回", () => {
    expect(reviewTopicOfPlan({ title: "激光增材" })).toBe("激光增材");
  });

  it("**前后空白会被清掉**（带空白原样传过去，用户看到「像是有字」但搜不到）", () => {
    expect(reviewTopicOfPlan({ title: "  激光增材  " })).toBe("激光增材");
  });

  it("**只有空白 → null**（不是空串）", () => {
    // 返回空串的话，卡片判 `!== null` 会当成可用，按钮就可点了
    expect(reviewTopicOfPlan({ title: "   " })).toBeNull();
    expect(reviewTopicOfPlan({ title: "\n\t" })).toBeNull();
  });

  it("空串 / null / undefined / 缺字段 → null", () => {
    expect(reviewTopicOfPlan({ title: "" })).toBeNull();
    expect(reviewTopicOfPlan({ title: null })).toBeNull();
    expect(reviewTopicOfPlan({})).toBeNull();
  });
});

describe("PlanCard 的「用它做综述」按钮", () => {
  it("按钮存在且可点，点击 emit 清洗后的主题", async () => {
    const wrapper = mountCard(plan({ title: "  激光功率与致密度  " }));
    const button = wrapper.findAll("button").find((item) => item.text() === "用它做综述");
    expect(button, "卡片上没找到「用它做综述」按钮").toBeTruthy();
    expect(button!.attributes("disabled")).toBeUndefined();

    await button!.trigger("click");

    const events = wrapper.emitted("use-for-review");
    expect(events, "点击没有 emit use-for-review").toHaveLength(1);
    // 清洗过：不带前后空白
    expect(events![0]).toEqual(["激光功率与致密度"]);
  });

  it("**标题只有空白时按钮禁用**（可点的话会跳到综述页并检索空串）", () => {
    const wrapper = mountCard(plan({ title: "   " }));
    const button = wrapper.findAll("button").find((item) => item.text() === "用它做综述");
    expect(button).toBeTruthy();
    expect(button!.attributes("disabled")).toBeDefined();
  });

  it("禁用的按钮点了也不 emit（防「禁用只做在样式上」）", async () => {
    const wrapper = mountCard(plan({ title: "" }));
    const button = wrapper.findAll("button").find((item) => item.text() === "用它做综述");
    // trigger 在 DOM 层不会触发 disabled 按钮的 click，这里直接调也应有守卫
    await button!.trigger("click");
    expect(wrapper.emitted("use-for-review")).toBeUndefined();
  });

  it("按钮与「需人工核实」同处右侧动作区（结构回归）", () => {
    const wrapper = mountCard(plan({ needs_verification: true } as Partial<TopicPlanItem>));
    const actions = wrapper.find(".plan-card__actions");
    expect(actions.exists()).toBe(true);
    expect(actions.text()).toContain("需人工核实");
    expect(actions.text()).toContain("用它做综述");
  });

  it("方案卡其余内容不受影响（标题/理由/依据仍在）", () => {
    const wrapper = mountCard(plan());
    const text = wrapper.text();
    expect(text).toContain("激光功率对 SLM 致密度的影响机制");
    expect(text).toContain("200–300W");
    expect(text).toContain("1 篇文献");
  });
});

describe("PlanCard 的「用它做方案」按钮（I3-2 · T4「选一个」入口）", () => {
  it("点击 emit use-for-plan，值为清洗后的标题（= 方案页的研究方向）", async () => {
    const wrapper = mountCard(plan({ title: "  数字金融与融资约束  " }));
    const button = wrapper.findAll("button").find((item) => item.text() === "用它做方案");
    expect(button, "卡片上没找到「用它做方案」按钮").toBeTruthy();
    expect(button!.attributes("disabled")).toBeUndefined();

    await button!.trigger("click");

    const events = wrapper.emitted("use-for-plan");
    expect(events, "点击没有 emit use-for-plan").toHaveLength(1);
    expect(events![0]).toEqual(["数字金融与融资约束"]);
  });

  it("标题只有空白 → 按钮禁用、点了也不 emit", async () => {
    const wrapper = mountCard(plan({ title: "   " }));
    const button = wrapper.findAll("button").find((item) => item.text() === "用它做方案");
    expect(button).toBeTruthy();
    expect(button!.attributes("disabled")).toBeDefined();
    await button!.trigger("click");
    expect(wrapper.emitted("use-for-plan")).toBeUndefined();
  });

  it("两个动作都在右侧动作区，且「用它做方案」排在「用它做综述」前面", () => {
    const wrapper = mountCard(plan());
    const actions = wrapper.find(".plan-card__actions");
    const text = actions.text();
    expect(text).toContain("用它做方案");
    expect(text).toContain("用它做综述");
    expect(text.indexOf("用它做方案")).toBeLessThan(text.indexOf("用它做综述"));
  });
});
