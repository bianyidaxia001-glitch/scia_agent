import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

/**
 * 检索式对话框的分组（B7-6）。
 *
 * ## 为什么在组件层测而不是只测 util
 *
 * util 保证「组模型能组装成正确的请求体」，但**发不发得对**取决于组件：
 * 单层发 `conditions`、两层发 `groups`，两者互斥。发错了后端会 422，
 * 或者更糟 —— 后端接受了一个用户没在界面上看到的条件组合。
 *
 * 另外这条守一个容易漏的细节：**开关来回切之后，条件不能丢**。
 * 用户填了 5 行、手滑点了「分组」再点「取消」，条件全没了是不可接受的。
 */

const STUBS = {
  "el-dialog": {
    template: '<div class="dlg"><slot /><slot name="footer" /></div>',
    props: ["modelValue", "title", "width", "closeOnClickModal"],
    emits: ["update:modelValue"],
  },
  "el-button": {
    template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
    props: ["disabled", "loading", "size", "type", "link"],
  },
  "el-input": {
    template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
    props: ["modelValue", "size", "placeholder", "maxlength"],
    emits: ["update:modelValue"],
  },
  "el-select": {
    template: '<select><slot /></select>',
    props: ["modelValue", "size"],
    emits: ["update:modelValue"],
  },
  "el-option": { template: "<option />", props: ["label", "value"] },
  "el-radio-group": {
    template: '<div class="rg"><slot /></div>',
    props: ["modelValue", "size"],
    emits: ["update:modelValue"],
  },
  "el-radio-button": { template: "<label><slot /></label>", props: ["value"] },
};

import SearchExpressionDialog from "@/components/SearchExpressionDialog.vue";

function mountDialog() {
  return mount(SearchExpressionDialog, {
    props: {
      modelValue: true,
      groupName: "激光工艺",
      keywords: ["选区熔化", "孔隙"],
    },
    global: { stubs: STUBS },
  });
}

/** 找到按钮的文字（stub 后按钮内容就是 slot 文本）。 */
function buttonByText(wrapper: ReturnType<typeof mountDialog>, text: string) {
  return wrapper.findAll("button").find((btn) => btn.text().includes(text));
}

describe("SearchExpressionDialog 分组（B7-6）", () => {
  it("单层提交只带 conditions，不带 groups", async () => {
    const wrapper = mountDialog();
    const submit = buttonByText(wrapper, "按此检索");
    expect(submit).toBeTruthy();
    await submit!.trigger("click");

    const payload = wrapper.emitted("run")?.[0]?.[0] as {
      conditions?: unknown[];
      groups?: unknown[];
      joiner: string;
    };
    expect(payload.conditions).toBeDefined();
    // 关键：单层时不能带 groups —— 两者互斥，后端会 422
    expect(payload.groups).toBeUndefined();
    expect(payload.conditions!.length).toBe(2); // 预填了两个关键词
  });

  it("开启分组后提交带 groups，且每组有 joiner", async () => {
    const wrapper = mountDialog();
    const toggle = buttonByText(wrapper, "分组");
    expect(toggle).toBeTruthy();
    await toggle!.trigger("click");

    const submit = buttonByText(wrapper, "按此检索");
    await submit!.trigger("click");

    const payload = wrapper.emitted("run")?.[0]?.[0] as {
      conditions?: unknown[];
      groups?: { conditions: unknown[]; joiner: string }[];
      joiner: string;
    };
    expect(payload.groups).toBeDefined();
    // 两层时不能带 conditions，否则后端判冲突
    expect(payload.conditions).toBeUndefined();
    // 空组会被丢掉：开启分组后第二组是空的，只剩第一组
    expect(payload.groups!.length).toBe(1);
    expect(payload.groups![0].joiner).toBe("AND");
  });

  it("开启分组不会丢掉已填的条件", async () => {
    const wrapper = mountDialog();
    await buttonByText(wrapper, "分组")!.trigger("click");

    // 第一组应保留原来预填的两条
    const inputs = wrapper.findAll("input");
    const values = inputs.map((input) => (input.element as HTMLInputElement).value);
    expect(values).toContain("选区熔化");
    expect(values).toContain("孔隙");
  });

  it("取消分组后回到单层，仍保留第一组条件", async () => {
    const wrapper = mountDialog();
    await buttonByText(wrapper, "分组")!.trigger("click");
    await buttonByText(wrapper, "取消分组")!.trigger("click");

    const submit = buttonByText(wrapper, "按此检索");
    await submit!.trigger("click");

    const payload = wrapper.emitted("run")?.[0]?.[0] as {
      conditions?: unknown[];
      groups?: unknown[];
    };
    // 回到单层形态
    expect(payload.groups).toBeUndefined();
    expect(payload.conditions!.length).toBe(2);
  });

  it("分组模式下能再添加一组，且组数上限 4", async () => {
    const wrapper = mountDialog();
    await buttonByText(wrapper, "分组")!.trigger("click");

    // 已经有 2 组（启用分组时新建了一个空组）
    const addGroup = buttonByText(wrapper, "＋ 组");
    expect(addGroup).toBeTruthy();
    await addGroup!.trigger("click");
    await addGroup!.trigger("click");

    // 再点一次应被禁用（4 组上限）
    const again = buttonByText(wrapper, "＋ 组");
    expect(again!.attributes("disabled")).toBeDefined();
  });
});
