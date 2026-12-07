import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import ExperimentRevisions from "@/components/ExperimentRevisions.vue";
import type { ExperimentRevision } from "@/api/experiments";

/**
 * 修改留痕（B5-22）的展示层。
 *
 * 三个「看着对但坏了」的错法：
 * 1. 时间差 8 小时（后端存 UTC 且不带时区标记，直接 `new Date` 按本地解析）；
 * 2. 总条数 ≤ 已显示时还留着「查看全部」按钮 —— 点下去没变化，用户以为坏了；
 * 3. 空列表显示一片空白，用户以为功能没做。
 */

function rev(patch: Partial<ExperimentRevision> = {}): ExperimentRevision {
  return {
    at: "2026-12-07T08:05:00+00:00",
    by_id: "u1",
    by_name: "组员A",
    fields: ["title"],
    summary: "改了 标题",
    ...patch,
  };
}

function mountRev(revisions: ExperimentRevision[], total = revisions.length, expanded = false) {
  return mount(ExperimentRevisions, {
    props: { revisions, total, expanded },
  });
}

describe("ExperimentRevisions", () => {
  it("空列表说明「每次保存都会留一条」，不是一片空白", () => {
    const wrapper = mountRev([]);
    expect(wrapper.find(".rev__empty").text()).toContain("每次保存");
    expect(wrapper.find(".rev__list").exists()).toBe(false);
  });

  it("渲染时间 / 人 / 摘要三列", () => {
    const wrapper = mountRev([rev()]);
    expect(wrapper.find(".rev__at").text()).toBe("12-07 16:05");
    expect(wrapper.find(".rev__who").text()).toBe("组员A");
    expect(wrapper.find(".rev__what").text()).toBe("改了 标题");
  });

  it("无时区标记的 UTC 串也按 UTC 解析（不能差 8 小时）", () => {
    const wrapper = mountRev([rev({ at: "2026-12-07T08:05:00" })]);
    expect(wrapper.find(".rev__at").text()).toBe("12-07 16:05");
  });

  it("解析不出来的时间显示空串，不显示 Invalid Date", () => {
    const wrapper = mountRev([rev({ at: "not-a-date" })]);
    expect(wrapper.find(".rev__at").text()).toBe("");
  });

  it("没有名字时用「—」占位，不显示 null", () => {
    const wrapper = mountRev([rev({ by_name: "" })]);
    expect(wrapper.find(".rev__who").text()).toBe("—");
  });

  it("总条数多于已显示时才给「查看全部」", () => {
    const wrapper = mountRev([rev(), rev({ at: "2026-12-07T07:00:00+00:00" })], 12);
    const more = wrapper.find(".rev__more");
    expect(more.exists()).toBe(true);
    expect(more.text()).toContain("查看全部 12 条");
  });

  it("总条数等于已显示时不给按钮（点了没变化会被当成坏了）", () => {
    const wrapper = mountRev([rev()], 1);
    expect(wrapper.find(".rev__more").exists()).toBe(false);
  });

  it("已展开时不给按钮", () => {
    const wrapper = mountRev([rev()], 30, true);
    expect(wrapper.find(".rev__more").exists()).toBe(false);
  });

  it("点「查看全部」emit expand", async () => {
    const wrapper = mountRev([rev()], 12);
    await wrapper.find(".rev__more").trigger("click");
    expect(wrapper.emitted("expand")).toHaveLength(1);
  });

  it("加载中时按钮显示「正在加载…」且禁用", () => {
    const wrapper = mount(ExperimentRevisions, {
      props: { revisions: [rev()], total: 12, loading: true },
    });
    const more = wrapper.find(".rev__more");
    expect(more.text()).toContain("正在加载");
    expect(more.attributes("disabled")).toBeDefined();
  });

  it("显示「共 N 条」", () => {
    const wrapper = mountRev([rev()], 7);
    expect(wrapper.find(".rev__count").text()).toBe("共 7 条");
  });

  it("零条时不显示「共 0 条」（那是噪声）", () => {
    const wrapper = mountRev([], 0);
    expect(wrapper.find(".rev__count").exists()).toBe(false);
  });
});
