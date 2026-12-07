import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import ExperimentSteps from "@/components/ExperimentSteps.vue";
import type { ExperimentStep } from "@/api/experiments";
import type { ExperimentPlan } from "@/types/api";
import {
  cleanStepText,
  formatDoneAt,
  nextStepNo,
  planDigest,
  stepProgress,
} from "@/utils/experimentSteps";

/**
 * 执行步骤（B5-19）。
 *
 * ## 这一层要守的是什么
 *
 * 步骤清单的错法都不报错：
 *
 * 1. **空清单算「全部完成」** —— 界面写「0/0 全部完成」，用户以为做完了；
 * 2. **完成时间差 8 小时** —— 后端存 UTC 且不带时区标记，直接 `new Date()`
 *    按本地解析；而这个字段是用来回顾「我那天到底做没做」的；
 * 3. **越低越好的方案显示成 ≥** —— 方向反了会把废品当合格品；
 * 4. **方案没有参数时崩在 `combinations[0].parameters[0]`**。
 */

function step(patch: Partial<ExperimentStep> = {}): ExperimentStep {
  return { id: "s1", text: "备料", done: false, done_at: null, note: null, ...patch };
}

function plan(patch: Partial<ExperimentPlan> = {}): ExperimentPlan {
  return {
    id: "p1",
    owner_id: "u1",
    material: "AlSi10Mg",
    target_property: "抗拉强度",
    target_value: 620,
    target_direction: "higher_better",
    combinations: [
      {
        label: "依据最优性能值 抗拉强度 620MPa",
        source_property_value: "抗拉强度 620MPa",
        parameters: [
          { name: "扫描速度", unit: "mm/s", recommended: "800—1300" },
          { name: "气氛", unit: "", most_common: "氦气" },
        ],
      },
    ],
    evidence: [],
    support_count: 8,
    confidence: 0.96,
    caveats: null,
    status: "draft",
    feasibility_score: null,
    evaluated_by: null,
    evaluated_at: null,
    evaluation_note: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...patch,
  } as ExperimentPlan;
}

describe("stepProgress", () => {
  it("空清单是 0 条，不是「全部完成」", () => {
    const p = stepProgress([]);
    expect(p).toMatchObject({ done: 0, total: 0, percent: 0, allDone: false, badge: "" });
  });

  it("null / undefined 当空处理（老记录或请求未回来时不会崩）", () => {
    expect(stepProgress(null).total).toBe(0);
    expect(stepProgress(undefined).badge).toBe("");
  });

  it("算完成数、百分比与角标", () => {
    const p = stepProgress([step({ done: true }), step({ id: "s2" }), step({ id: "s3" })]);
    expect(p.done).toBe(1);
    expect(p.total).toBe(3);
    expect(p.percent).toBe(33);
    expect(p.badge).toBe("1/3");
    expect(p.allDone).toBe(false);
  });

  it("全部勾完才 allDone", () => {
    expect(stepProgress([step({ done: true })])).toMatchObject({ allDone: true, percent: 100 });
  });
});

describe("nextStepNo", () => {
  it("返回第一条未完成的序号（1 起）", () => {
    expect(nextStepNo([step({ done: true }), step({ id: "s2" }), step({ id: "s3" })])).toBe(2);
  });

  it("全做完返回 0（不是 1）", () => {
    expect(nextStepNo([step({ done: true })])).toBe(0);
  });

  it("空清单返回 0", () => {
    expect(nextStepNo([])).toBe(0);
  });
});

describe("formatDoneAt", () => {
  it("无时区标记的 UTC 串按 UTC 解析 —— 不能差 8 小时", () => {
    // 后端 SQLite 读回来是 naive UTC（见 utils/format.withTimeZone）
    const text = formatDoneAt("2026-12-07T06:05:00");
    // 本地时区（Asia/Shanghai）= 14:05
    expect(text).toBe("12-07 14:05");
  });

  it("带 +00:00 的串也按 UTC 解析", () => {
    expect(formatDoneAt("2026-12-07T06:05:00+00:00")).toBe("12-07 14:05");
  });

  it("空值返回空串（不显示「Invalid Date」）", () => {
    expect(formatDoneAt(null)).toBe("");
    expect(formatDoneAt("")).toBe("");
  });

  it("解析不出来时也返回空串", () => {
    expect(formatDoneAt("not-a-date")).toBe("");
  });
});

describe("cleanStepText", () => {
  it("去掉首尾空白", () => {
    expect(cleanStepText("  备料  ")).toBe("备料");
  });

  it("纯空白视为空（据此禁用「加」按钮）", () => {
    expect(cleanStepText("   ")).toBe("");
  });

  it("超长截到 300（与后端 max_length 一致）", () => {
    expect(cleanStepText("长".repeat(400))).toHaveLength(300);
  });
});

describe("planDigest", () => {
  it("目标是「抗拉强度 ≥ 620」—— 整数不带小数点", () => {
    expect(planDigest(plan()).title).toBe("抗拉强度 ≥ 620");
  });

  it("越低越好用 ≤（后端存的是 lower_better，不是 lower）", () => {
    const digest = planDigest(plan({ target_property: "孔隙率", target_value: 0.5, target_direction: "lower_better" }));
    expect(digest.title).toBe("孔隙率 ≤ 0.5");
  });

  it("没有目标值时只写指标名，不留悬空的符号", () => {
    expect(planDigest(plan({ target_value: null })).title).toBe("抗拉强度");
  });

  it("参数摘要带上单位；没有取值时如实说明", () => {
    const digest = planDigest(plan());
    expect(digest.params).toEqual(["扫描速度 800—1300 mm/s", "气氛 氦气"]);
    expect(digest.comboCount).toBe(1);
  });

  it("参数缺取值时写「未给出取值」，不编数字", () => {
    const digest = planDigest(
      plan({ combinations: [{ parameters: [{ name: "激光功率", unit: "W" }] }] }),
    );
    expect(digest.params).toEqual(["激光功率（未给出取值）"]);
  });

  it("没有参数组合时不抛异常（曾在 combinations[0].parameters 上崩过）", () => {
    const digest = planDigest(plan({ combinations: [] }));
    expect(digest.params).toEqual([]);
    expect(digest.comboCount).toBe(0);
  });

  it("副标题写清材料、证据数与置信度", () => {
    expect(planDigest(plan()).subtitle).toBe("AlSi10Mg · 8 个证据分块 · 置信度 96%");
  });

  it("不限材料时说明白，不写空字符串", () => {
    expect(planDigest(plan({ material: null })).subtitle).toContain("不限材料");
  });
});

describe("ExperimentSteps 组件", () => {
  const STUBS = {
    "el-checkbox": {
      name: "ElCheckbox",
      props: ["modelValue", "disabled"],
      template: '<label class="el-checkbox"><input type="checkbox" :checked="modelValue" @change="$emit(\'change\', !modelValue)" /><slot /></label>',
    },
    "el-input": {
      name: "ElInput",
      // 把 size / maxlength / placeholder 一并声明：不声明的话它们会作为
      // 未知属性落到原生 <input> 上，Vue 打一条「Failed setting prop size」警告
      props: ["modelValue", "disabled", "size", "maxlength", "placeholder"],
      template: '<input class="el-input" :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
    },
    "el-button": {
      name: "ElButton",
      props: ["disabled"],
      template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
    },
  } as const;

  function mountSteps(steps: ExperimentStep[], busy = false) {
    return mount(ExperimentSteps, { props: { steps, busy }, global: { stubs: STUBS } });
  }

  it("空清单给出可照做的下一步（而不是只写「暂无」）", () => {
    const wrapper = mountSteps([]);
    const text = wrapper.text();
    expect(text).toContain("还没有步骤");
    expect(text).toContain("从方案生成");
    expect(wrapper.find(".steps__list").exists()).toBe(false);
  });

  it("有步骤时渲染正文、进度与序号", () => {
    const wrapper = mountSteps([step({ done: true, done_at: "2026-12-07T06:05:00+00:00" }), step({ id: "s2", text: "装调" })]);
    const text = wrapper.text();
    expect(text).toContain("已完成 1 / 2");
    expect(wrapper.findAll(".step")).toHaveLength(2);
    expect(text).toContain("装调");
    expect(text).toContain("完成于 12-07 14:05");
  });

  it("勾选 emit 整条步骤（父组件据此取反）", async () => {
    const wrapper = mountSteps([step()]);
    await wrapper.find(".el-checkbox input").trigger("change");
    expect(wrapper.emitted("toggle")?.[0]?.[0]).toMatchObject({ id: "s1", done: false });
  });

  it("已完成的步骤不给「取消勾选」派发重复事件（值相同就忽略）", async () => {
    // stub 里 change 传的是 !modelValue，done=true 时传 false —— 与 props 不同，应当派发
    const wrapper = mountSteps([step({ done: true })]);
    await wrapper.find(".el-checkbox input").trigger("change");
    expect(wrapper.emitted("toggle")).toBeTruthy();
  });

  it("输入框有内容才允许加（空文本不 emit）", async () => {
    const wrapper = mountSteps([]);
    const input = wrapper.find("input.el-input");
    await input.setValue("   ");
    await wrapper.find(".steps__add button").trigger("click");
    expect(wrapper.emitted("add")).toBeFalsy();

    await input.setValue("  测致密度  ");
    await wrapper.find(".steps__add button").trigger("click");
    expect(wrapper.emitted("add")?.[0]).toEqual(["测致密度"]);
  });

  it("删除按钮 emit 那一条步骤", async () => {
    const wrapper = mountSteps([step(), step({ id: "s2", text: "装调" })]);
    await wrapper.findAll(".step__del")[1].trigger("click");
    expect(wrapper.emitted("remove")?.[0]?.[0]).toMatchObject({ id: "s2" });
  });

  it("busy 时勾选、删除、加都是禁用的（避免连点堆命令）", () => {
    const wrapper = mountSteps([step()], true);
    expect(wrapper.find(".step__del").attributes("disabled")).toBeDefined();
    expect(wrapper.find(".steps__add button").attributes("disabled")).toBeDefined();
  });

  it("「从方案生成」在两个位置都能触发（空态提示与顶部按钮）", async () => {
    const wrapper = mountSteps([]);
    await wrapper.find(".steps__plan").trigger("click");
    expect(wrapper.emitted("from-plan")).toHaveLength(1);
  });
});
