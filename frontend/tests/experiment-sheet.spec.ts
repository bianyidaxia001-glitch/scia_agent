/**
 * 实验记录「Excel 式表格」的纯逻辑（V4-1，2026-12-20）。
 *
 * 钉住四件「错了不报错、只是数据悄悄变了或没变」的事：
 * 1. 列 = 标题 / 状态 / 条件并集 / 指标并集（首次出现序），不是只看第一条；
 * 2. 某条记录没有这一格 → 空串（UI 显示 —），**不能显示 0**；
 * 3. 改一格只发该字段的 PATCH：条件浅合并、清空删键；指标保留 unit/sd/n、没这项就追加；
 *    值没变 → 不带 payload（调用方跳过请求）；
 * 4. 列宽：坏数据不抛错、夹在 [56, 560]。
 */

import { describe, expect, it } from "vitest";

import type { ExperimentRecord } from "@/api/experiments";
import {
  buildSheetColumns,
  cellDisplay,
  cellEdit,
  cellEditText,
  clampSheetWidth,
  defaultSheetWidth,
  parseSheetWidths,
  serializeSheetWidths,
  sheetColumnWidth,
  sheetTableWidth,
  toMetricValue,
  type SheetColumn,
} from "@/utils/experimentSheet";

function record(patch: Partial<ExperimentRecord> = {}): ExperimentRecord {
  return {
    id: "r1",
    owner_id: "u1",
    title: "LPBF 致密度试验",
    topic_plan_id: null,
    status: "finished",
    conditions: { 激光功率: "200 W", 扫描速度: "800 mm/s" },
    metrics: [
      { name: "致密度", value: 99.2, unit: "%" },
      { name: "抗拉强度", value: 420, unit: "MPa", sd: 12, n: 3 },
    ],
    metrics_key: {},
    figure_refs: [],
    notes: null,
    steps: [],
    sections: [],
    revisions: [],
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...patch,
  };
}

const TITLE: SheetColumn = { key: "title", label: "标题", kind: "title" };
const STATUS: SheetColumn = { key: "status", label: "状态", kind: "status" };
const cond = (name: string): SheetColumn => ({ key: `cond:${name}`, label: name, kind: "condition", field: name });
const metric = (name: string): SheetColumn => ({ key: `metric:${name}`, label: name, kind: "metric", field: name });

describe("buildSheetColumns", () => {
  it("空记录 → 只有 标题 + 状态", () => {
    expect(buildSheetColumns([]).map((c) => c.key)).toEqual(["title", "status"]);
  });

  it("条件键 / 指标名取所有记录的并集，按首次出现序，不重复", () => {
    const cols = buildSheetColumns([
      record(),
      record({
        id: "r2",
        conditions: { 扫描速度: "600 mm/s", 层厚: "30 μm" },
        metrics: [{ name: "致密度", value: 98, unit: "%" }, { name: "孔隙率", value: 1.2, unit: "%" }],
      }),
    ]);
    expect(cols.map((c) => c.key)).toEqual([
      "title",
      "status",
      "cond:激光功率",
      "cond:扫描速度",
      "cond:层厚",
      "metric:致密度",
      "metric:抗拉强度",
      "metric:孔隙率",
    ]);
    expect(cols[4]).toMatchObject({ label: "层厚", kind: "condition", field: "层厚" });
    expect(cols[5]).toMatchObject({ label: "致密度", kind: "metric", field: "致密度" });
  });

  it("指标名为空白的条目跳过（脏数据不造出空表头）", () => {
    const cols = buildSheetColumns([
      record({ conditions: {}, metrics: [{ name: "  ", value: 1, unit: null }] }),
    ]);
    expect(cols.map((c) => c.key)).toEqual(["title", "status"]);
  });
});

describe("cellDisplay", () => {
  const r = record({ conditions: { 激光功率: "200 W", 嵌套: { a: 1 } } });

  it("标题 / 状态（中文）/ 条件 / 指标（带单位）", () => {
    expect(cellDisplay(r, TITLE)).toBe("LPBF 致密度试验");
    expect(cellDisplay(r, STATUS)).toBe("已完成");
    expect(cellDisplay(r, cond("激光功率"))).toBe("200 W");
    expect(cellDisplay(r, metric("致密度"))).toBe("99.2 %");
    expect(cellDisplay(r, metric("抗拉强度"))).toBe("420 MPa");
  });

  it("没有这一格 → 空串（不是 0）", () => {
    expect(cellDisplay(r, cond("层厚"))).toBe("");
    expect(cellDisplay(r, metric("孔隙率"))).toBe("");
  });

  it("条件值是对象 → JSON 字符串，不出现 [object Object]", () => {
    expect(cellDisplay(r, cond("嵌套"))).toBe('{"a":1}');
  });

  it("指标单位为空 → 只有数值；值为文本 → 原文", () => {
    const r2 = record({ metrics: [{ name: "备注", value: "未测", unit: null }, { name: "计数", value: 5, unit: "" }] });
    expect(cellDisplay(r2, metric("备注"))).toBe("未测");
    expect(cellDisplay(r2, metric("计数"))).toBe("5");
  });

  it("未知状态按「计划中」显示（不露英文）", () => {
    expect(cellDisplay(record({ status: "weird" as ExperimentRecord["status"] }), STATUS)).toBe("计划中");
  });
});

describe("cellEditText（编辑时的原始值）", () => {
  it("指标格只给数值不给单位（否则改完 99.5 % 会被解析成字符串）", () => {
    const r = record();
    expect(cellEditText(r, metric("致密度"))).toBe("99.2");
    expect(cellDisplay(r, metric("致密度"))).toBe("99.2 %");
  });

  it("状态格给英文值（select 的 option value）", () => {
    expect(cellEditText(record(), STATUS)).toBe("finished");
  });

  it("不存在的指标 / 条件 → 空串", () => {
    expect(cellEditText(record(), metric("孔隙率"))).toBe("");
    expect(cellEditText(record(), cond("层厚"))).toBe("");
  });
});

describe("toMetricValue", () => {
  it("数字 / 数字串 → number", () => {
    expect(toMetricValue("99.5")).toBe(99.5);
    expect(toMetricValue(" 420 ")).toBe(420);
    expect(toMetricValue("-0.081")).toBe(-0.081);
  });

  it("千分位（英文/中文逗号）→ number", () => {
    expect(toMetricValue("1,180")).toBe(1180);
    expect(toMetricValue("1，180")).toBe(1180);
  });

  it("± / 文本 → 保留原文", () => {
    expect(toMetricValue("99.2±0.3")).toBe("99.2±0.3");
    expect(toMetricValue("未测")).toBe("未测");
  });

  it("空串 → 空串", () => {
    expect(toMetricValue("  ")).toBe("");
  });
});

describe("cellEdit", () => {
  it("标题：改了发 {title}；没变不带 payload；空 → 不允许", () => {
    const r = record();
    expect(cellEdit(r, TITLE, " 新标题 ")).toEqual({ ok: true, payload: { title: "新标题" }, message: "已保存标题" });
    expect(cellEdit(r, TITLE, "LPBF 致密度试验")).toEqual({ ok: true });
    expect(cellEdit(r, TITLE, "   ")).toMatchObject({ ok: false });
    expect(cellEdit(r, TITLE, "   ").payload).toBeUndefined();
  });

  it("状态：改了发 {status}；非法值拒绝；没变 noop", () => {
    const r = record({ status: "planning" });
    expect(cellEdit(r, STATUS, "finished")).toMatchObject({ ok: true, payload: { status: "finished" } });
    expect(cellEdit(r, STATUS, "finished").message).toContain("已完成");
    expect(cellEdit(r, STATUS, "bogus")).toMatchObject({ ok: false });
    expect(cellEdit(r, STATUS, "planning")).toEqual({ ok: true });
  });

  it("条件：改一格只动这个键，其它键保留", () => {
    const r = record();
    const res = cellEdit(r, cond("激光功率"), "250 W");
    expect(res.ok).toBe(true);
    expect(res.payload).toEqual({ conditions: { 激光功率: "250 W", 扫描速度: "800 mm/s" } });
  });

  it("条件：清空 → 删掉这个键（其余保留）；原本就没有 → noop", () => {
    const r = record();
    expect(cellEdit(r, cond("激光功率"), "  ").payload).toEqual({ conditions: { 扫描速度: "800 mm/s" } });
    expect(cellEdit(r, cond("层厚"), "")).toEqual({ ok: true });
    expect(cellEdit(r, cond("层厚"), "").payload).toBeUndefined();
  });

  it("条件：没变 → 不带 payload", () => {
    expect(cellEdit(record(), cond("激光功率"), "200 W")).toEqual({ ok: true });
  });

  it("指标：改值保留 unit / sd / n，并把数字串转成数字", () => {
    const r = record();
    const res = cellEdit(r, metric("致密度"), "99.5");
    expect(res.ok).toBe(true);
    expect(res.message).toBe("已保存「致密度」");
    expect(res.payload).toEqual({
      metrics: [
        { name: "致密度", value: 99.5, unit: "%" },
        { name: "抗拉强度", value: 420, unit: "MPa", sd: 12, n: 3 },
      ],
    });
  });

  it("指标：改值保持它在 metrics 里的位置（不被挪到末尾）", () => {
    const r = record();
    const res = cellEdit(r, metric("抗拉强度"), "430");
    const names = (res.payload?.metrics ?? []).map((m) => m.name);
    expect(names).toEqual(["致密度", "抗拉强度"]);
    expect(res.payload?.metrics?.[1]).toEqual({ name: "抗拉强度", value: 430, unit: "MPa", sd: 12, n: 3 });
  });

  it("指标：带千分位的值 → 数字", () => {
    const r = record({ metrics: [{ name: "样本量", value: 1000, unit: null }] });
    expect(cellEdit(r, metric("样本量"), "1,180").payload).toEqual({
      metrics: [{ name: "样本量", value: 1180, unit: null }],
    });
  });

  it("指标：文本值保留原文（不强行转数字）", () => {
    const r = record({ metrics: [{ name: "备注", value: "未测", unit: null }] });
    expect(cellEdit(r, metric("备注"), "待补").payload).toEqual({
      metrics: [{ name: "备注", value: "待补", unit: null }],
    });
  });

  it("指标：这条记录没有这个指标 → 追加一项（unit 为 null），其它指标保留", () => {
    const r = record();
    const res = cellEdit(r, metric("孔隙率"), "0.8");
    expect(res.payload?.metrics).toEqual([
      { name: "致密度", value: 99.2, unit: "%" },
      { name: "抗拉强度", value: 420, unit: "MPa", sd: 12, n: 3 },
      { name: "孔隙率", value: 0.8, unit: null },
    ]);
  });

  it("指标：清空 → 删掉这个指标（同名全删），其它保留；没有可删 → noop", () => {
    const r = record({
      metrics: [
        { name: "致密度", value: 99.2, unit: "%" },
        { name: "致密度", value: 98.1, unit: "%" },
        { name: "抗拉强度", value: 420, unit: "MPa" },
      ],
    });
    expect(cellEdit(r, metric("致密度"), "").payload).toEqual({
      metrics: [{ name: "抗拉强度", value: 420, unit: "MPa" }],
    });
    expect(cellEdit(record(), metric("孔隙率"), "")).toEqual({ ok: true });
  });

  it("指标：没变 → 不带 payload（不白跑一次 PATCH）", () => {
    expect(cellEdit(record(), metric("致密度"), "99.2")).toEqual({ ok: true });
  });
});

describe("列宽", () => {
  it("clampSheetWidth：夹在 [56, 560]；NaN → 56", () => {
    expect(clampSheetWidth(10)).toBe(56);
    expect(clampSheetWidth(9999)).toBe(560);
    expect(clampSheetWidth(120.6)).toBe(121);
    expect(clampSheetWidth(Number.NaN)).toBe(56);
  });

  it("默认宽度按列类型：标题 240 / 状态 92 / 条件 120 / 指标 108", () => {
    expect(defaultSheetWidth(TITLE)).toBe(240);
    expect(defaultSheetWidth(STATUS)).toBe(92);
    expect(defaultSheetWidth(cond("x"))).toBe(120);
    expect(defaultSheetWidth(metric("y"))).toBe(108);
  });

  it("sheetColumnWidth：拖过的取拖过的，没拖过取默认；脏值回默认", () => {
    const widths = { "cond:激光功率": 200, "metric:致密度": Number.NaN, title: 99999 };
    expect(sheetColumnWidth(widths, cond("激光功率"))).toBe(200);
    expect(sheetColumnWidth(widths, metric("致密度"))).toBe(108);
    expect(sheetColumnWidth(widths, TITLE)).toBe(560);
    expect(sheetColumnWidth(widths, metric("孔隙率"))).toBe(108);
  });

  it("parseSheetWidths：坏 JSON / 非对象 / 非数字值一律忽略，不抛错", () => {
    expect(parseSheetWidths(null)).toEqual({});
    expect(parseSheetWidths("{oops")).toEqual({});
    expect(parseSheetWidths("[1,2]")).toEqual({});
    expect(parseSheetWidths('{"a": "200", "b": 300, "c": -5}')).toEqual({ b: 300, c: 56 });
  });

  it("serialize → parse 往返一致（并夹取）", () => {
    const raw = serializeSheetWidths({ title: 300, "cond:x": 10 });
    expect(parseSheetWidths(raw)).toEqual({ title: 300, "cond:x": 56 });
  });

  it("sheetTableWidth = 各列宽之和", () => {
    const cols = [TITLE, STATUS, cond("激光功率")];
    expect(sheetTableWidth({}, cols)).toBe(240 + 92 + 120);
    expect(sheetTableWidth({ "cond:激光功率": 200 }, cols)).toBe(240 + 92 + 200);
  });
});
