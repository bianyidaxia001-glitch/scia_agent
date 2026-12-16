/**
 * 文献矩阵的展示工具（P1，2026-12-16）。
 *
 * 钉住的是「空值怎么显示」：没摘要 / 摘要未提 / 人工清空 —— 三种都显示「—」，
 * 而悬停说明必须分得清是哪一种（不然用户会把「我们没给它摘要」当成「这篇没写」）。
 */

import { describe, expect, it } from "vitest";

import {
  MATRIX_DIMENSIONS,
  authorsOf,
  authorYearOf,
  cellDisplay,
  cellTitle,
  isEditable,
  matrixStatusLabel,
  statusLabel,
} from "@/utils/matrix";

describe("列定义", () => {
  it("5 个内容列，顺序与后端一致", () => {
    expect([...MATRIX_DIMENSIONS]).toEqual(["研究对象", "数据", "方法", "结论", "不足"]);
  });
});

describe("cellDisplay", () => {
  it("有字显示字，没字一律「—」", () => {
    expect(cellDisplay({ text: "双重差分", status: "ok" })).toBe("双重差分");
    expect(cellDisplay({ text: "", status: "not_reported" })).toBe("—");
    expect(cellDisplay({ text: "   ", status: "edited" })).toBe("—");
    expect(cellDisplay(null)).toBe("—");
    expect(cellDisplay(undefined)).toBe("—");
  });
});

describe("cellTitle / isEditable", () => {
  it("三种空态各有各的说法（区分「没给它材料」与「它没写」）", () => {
    expect(cellTitle({ text: "", status: "no_source" })).toContain("没有摘要");
    expect(cellTitle({ text: "", status: "not_reported" })).toContain("没有提到");
    expect(cellTitle({ text: "x", status: "edited" })).toContain("人工");
    expect(cellTitle({ text: "x", status: "ok" })).toContain("抽取");
    expect(cellTitle(null)).toBe("");
  });

  it("无摘要的行不可编辑（点了也不能改）", () => {
    expect(isEditable({ text: "", status: "no_source" })).toBe(false);
    expect(isEditable({ text: "", status: "not_reported" })).toBe(true);
    expect(isEditable({ text: "x", status: "ok" })).toBe(true);
  });

  it("状态短文案", () => {
    expect(statusLabel("ok")).toBe("模型抽取");
    expect(statusLabel("not_reported")).toBe("摘要未提");
    expect(statusLabel("no_source")).toBe("无摘要");
    expect(statusLabel("edited")).toBe("已改");
    expect(statusLabel("???")).toBe("");
  });
});

describe("authorsOf / authorYearOf", () => {
  it("≤2 人全名，>2 人「第一作者 等」，空 → 「—」", () => {
    expect(authorsOf(["张三"])).toBe("张三");
    expect(authorsOf(["张三", "李四"])).toBe("张三，李四");
    expect(authorsOf(["张三", "李四", "王五"])).toBe("张三 等");
    expect(authorsOf([])).toBe("—");
    expect(authorsOf(null)).toBe("—");
  });

  it("作者（年份）", () => {
    expect(authorYearOf(["张三", "李四"], 2021)).toBe("张三，李四（2021）");
    expect(authorYearOf(["张三", "李四", "王五"], 2019)).toBe("张三 等（2019）");
    expect(authorYearOf([], 2020)).toBe("2020");
    expect(authorYearOf(["张三"], null)).toBe("张三");
    expect(authorYearOf([], null)).toBe("—");
  });
});

describe("matrixStatusLabel", () => {
  it("生成中 / 已生成 / 失败", () => {
    expect(matrixStatusLabel("generating")).toBe("生成中");
    expect(matrixStatusLabel("ready")).toBe("已生成");
    expect(matrixStatusLabel("failed")).toBe("失败");
  });
});
