/**
 * IDR「我的论证」三格的用例。
 *
 * 重点钉两条：
 *   1. 三格全空时要删记录，不能在 localStorage 里攒空壳
 *   2. 旧数据只有部分字段时要逐字段兜底，不能整条丢掉
 */

import { beforeEach, describe, expect, it } from "vitest";

import { filledCount, loadIdeaArg, MAX_FIELD, saveIdeaArg } from "@/utils/ideaArg";

const KEY = "scia_idea_args_v1";

beforeEach(() => {
  window.localStorage.clear();
});

describe("读写", () => {
  it("没有记录时返回三个空串，不是 null", () => {
    const arg = loadIdeaArg("idea-1");
    expect(arg).toEqual({ why: "", how: "", reject: "" });
  });

  it("存了能原样读回", () => {
    saveIdeaArg("idea-1", { why: "样本量足够", how: "双重差分", reject: "若数据缺年份就放弃" });

    const arg = loadIdeaArg("idea-1");
    expect(arg.why).toBe("样本量足够");
    expect(arg.how).toBe("双重差分");
    expect(arg.reject).toBe("若数据缺年份就放弃");
  });

  it("不同 IDR 互不干扰", () => {
    saveIdeaArg("idea-1", { why: "A", how: "", reject: "" });
    saveIdeaArg("idea-2", { why: "B", how: "", reject: "" });

    expect(loadIdeaArg("idea-1").why).toBe("A");
    expect(loadIdeaArg("idea-2").why).toBe("B");
  });

  it("存的内容会 trim，前后空白不留", () => {
    saveIdeaArg("idea-1", { why: "  有空白  ", how: "", reject: "" });
    expect(loadIdeaArg("idea-1").why).toBe("有空白");
  });

  it("超长内容截断到上限", () => {
    saveIdeaArg("idea-1", { why: "字".repeat(MAX_FIELD + 100), how: "", reject: "" });
    expect(loadIdeaArg("idea-1").why).toHaveLength(MAX_FIELD);
  });
});

describe("空壳清理", () => {
  it("三格全空时把整条记录删掉", () => {
    saveIdeaArg("idea-1", { why: "先写点", how: "", reject: "" });
    expect(loadIdeaArg("idea-1").why).toBe("先写点");

    // 清空 → 记录应消失，而不是留一个 {why:"",how:"",reject:""}
    saveIdeaArg("idea-1", { why: "", how: "", reject: "" });

    const raw = window.localStorage.getItem(KEY);
    const store = raw === null ? {} : JSON.parse(raw);
    expect(Object.keys(store)).toHaveLength(0);
    expect(loadIdeaArg("idea-1")).toEqual({ why: "", how: "", reject: "" });
  });

  it("只写一格也算有内容，不删", () => {
    saveIdeaArg("idea-1", { why: "", how: "做三组对比", reject: "" });

    const raw = window.localStorage.getItem(KEY);
    const store = raw === null ? {} : JSON.parse(raw);
    expect(Object.keys(store)).toHaveLength(1);
  });
});

describe("脏数据容错", () => {
  it("JSON 损坏时返回空，不抛异常", () => {
    window.localStorage.setItem(KEY, "{坏掉的");
    expect(loadIdeaArg("idea-1")).toEqual({ why: "", how: "", reject: "" });
  });

  it("存的是数组时返回空", () => {
    window.localStorage.setItem(KEY, JSON.stringify([1, 2, 3]));
    expect(loadIdeaArg("idea-1")).toEqual({ why: "", how: "", reject: "" });
  });

  it("旧数据只有 why 一个字段时，其余补空串", () => {
    window.localStorage.setItem(
      KEY,
      JSON.stringify({ "idea-1": { why: "只有理由" } }),
    );

    expect(loadIdeaArg("idea-1")).toEqual({ why: "只有理由", how: "", reject: "" });
  });

  it("字段类型不对时按空串处理", () => {
    window.localStorage.setItem(
      KEY,
      JSON.stringify({ "idea-1": { why: 123, how: null, reject: "正常" } }),
    );

    expect(loadIdeaArg("idea-1")).toEqual({ why: "", how: "", reject: "正常" });
  });
});

describe("进度计数", () => {
  it("三格全空算 0", () => {
    expect(filledCount({ why: "", how: "", reject: "" })).toBe(0);
  });

  it("写了两格算 2", () => {
    expect(filledCount({ why: "有", how: "有", reject: "" })).toBe(2);
  });

  it("只有空白不算填了", () => {
    expect(filledCount({ why: "   ", how: "", reject: "" })).toBe(0);
  });

  it("三格全填算 3", () => {
    expect(filledCount({ why: "a", how: "b", reject: "c" })).toBe(3);
  });
});
