/**
 * 导师意见锚定的用例。
 *
 * 这条链路的判据只有一条：**能不能说清「哪条意见改在第几章」**。
 * 所以测试重点在「锚定 → 读回 → 解除」的完整性，以及脏数据不能崩。
 */

import { beforeEach, describe, expect, it } from "vitest";

import {
  clearAnchors,
  countAnchored,
  loadAnchor,
  MAX_PLAN,
  saveAnchor,
} from "@/utils/feedbackAnchor";

const KEY = "scia_feedback_anchors_v1";

beforeEach(() => {
  window.localStorage.clear();
});

describe("读写", () => {
  it("没锚定过返回 null（不是空对象）", () => {
    expect(loadAnchor("fb-1")).toBeNull();
  });

  it("锚定后能读回三个字段", () => {
    saveAnchor("fb-1", { sectionId: "sec-1", sectionTitle: "摘要", plan: "补样本区间" });

    const a = loadAnchor("fb-1");
    expect(a?.sectionId).toBe("sec-1");
    expect(a?.sectionTitle).toBe("摘要");
    expect(a?.plan).toBe("补样本区间");
  });

  it("不同意见互不干扰", () => {
    saveAnchor("fb-1", { sectionId: "sec-1", sectionTitle: "摘要", plan: "" });
    saveAnchor("fb-2", { sectionId: "sec-2", sectionTitle: "方法", plan: "" });

    expect(loadAnchor("fb-1")?.sectionTitle).toBe("摘要");
    expect(loadAnchor("fb-2")?.sectionTitle).toBe("方法");
  });

  it("备忘会 trim 并截断", () => {
    saveAnchor("fb-1", {
      sectionId: "sec-1",
      sectionTitle: "摘要",
      plan: `  ${"字".repeat(MAX_PLAN + 50)}  `,
    });

    expect(loadAnchor("fb-1")?.plan).toHaveLength(MAX_PLAN);
  });

  it("备忘可以留空 —— 锚定本身就是有价值的信息", () => {
    saveAnchor("fb-1", { sectionId: "sec-1", sectionTitle: "摘要", plan: "" });
    expect(loadAnchor("fb-1")?.plan).toBe("");
  });
});

describe("解除锚定", () => {
  it("传 null 把整条记录删掉，不留空壳", () => {
    saveAnchor("fb-1", { sectionId: "sec-1", sectionTitle: "摘要", plan: "x" });
    saveAnchor("fb-1", null);

    const raw = window.localStorage.getItem(KEY);
    const store = raw === null ? {} : JSON.parse(raw);
    expect(Object.keys(store)).toHaveLength(0);
    expect(loadAnchor("fb-1")).toBeNull();
  });

  it("sectionId 为空串也视为解除", () => {
    saveAnchor("fb-1", { sectionId: "sec-1", sectionTitle: "摘要", plan: "" });
    saveAnchor("fb-1", { sectionId: "", sectionTitle: "", plan: "" });
    expect(loadAnchor("fb-1")).toBeNull();
  });
});

describe("统计与清空", () => {
  it("countAnchored 数已锚定的意见条数", () => {
    saveAnchor("fb-1", { sectionId: "s1", sectionTitle: "A", plan: "" });
    saveAnchor("fb-2", { sectionId: "s2", sectionTitle: "B", plan: "" });
    expect(countAnchored()).toBe(2);
  });

  it("clearAnchors 全部清空", () => {
    saveAnchor("fb-1", { sectionId: "s1", sectionTitle: "A", plan: "" });
    clearAnchors();
    expect(countAnchored()).toBe(0);
  });
});

describe("脏数据容错", () => {
  it("JSON 损坏时返回 null，不抛异常", () => {
    window.localStorage.setItem(KEY, "{坏");
    expect(loadAnchor("fb-1")).toBeNull();
  });

  it("存的是数组时返回 null", () => {
    window.localStorage.setItem(KEY, JSON.stringify([1, 2]));
    expect(loadAnchor("fb-1")).toBeNull();
  });

  it("缺 sectionId 的旧数据视为未锚定", () => {
    window.localStorage.setItem(KEY, JSON.stringify({ "fb-1": { plan: "只有备忘" } }));
    expect(loadAnchor("fb-1")).toBeNull();
  });

  it("字段类型不对时按兜底处理，不崩", () => {
    window.localStorage.setItem(
      KEY,
      JSON.stringify({ "fb-1": { sectionId: "sec-1", sectionTitle: 123, plan: null } }),
    );

    const a = loadAnchor("fb-1");
    expect(a?.sectionId).toBe("sec-1");
    expect(a?.sectionTitle).toBe("");
    expect(a?.plan).toBe("");
  });
});
