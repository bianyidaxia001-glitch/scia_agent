import { describe, expect, it } from "vitest";

import type { ExperimentRecord } from "@/api/experiments";
import {
  comparableMetricCount,
  conditionRows,
  formatMetric,
  isNumericValue,
  statusBadge,
  statusCounts,
  STATUS_META,
} from "@/utils/experiment";

/**
 * 实验记录的展示规则（B04 左栏）。
 *
 * 钉住三件「显示错了也不报错」的事：
 * 1. 状态必须翻中文带颜色，不能把 finished 直接露给用户；
 * 2. 指标值是文本（「未测」）时不能当数字格式化，也不能算进可对比数；
 * 3. 工艺条件的值可能是对象，直接拼字符串会渲染成 [object Object]。
 */

function record(patch: Partial<ExperimentRecord> = {}): ExperimentRecord {
  return {
    id: "r1",
    owner_id: "u1",
    title: "实验一",
    topic_plan_id: null,
    status: "finished",
    conditions: {},
    metrics: [],
    metrics_key: {},
    figure_refs: [],
    notes: null,
    created_at: "2026-11-12T10:00:00Z",
    updated_at: "2026-11-12T10:00:00Z",
    ...patch,
  };
}

describe("STATUS_META", () => {
  it("四个状态都有中文名，不露英文", () => {
    expect(STATUS_META.map((s) => s.value)).toEqual([
      "planning",
      "running",
      "finished",
      "failed",
    ]);
    expect(STATUS_META.map((s) => s.label)).toEqual(["计划中", "进行中", "已完成", "失败"]);
  });

  it("每个状态的标签颜色互不相同（便于快速区分）", () => {
    const types = STATUS_META.map((s) => s.type);
    expect(new Set(types).size).toBe(types.length);
  });
});

describe("statusBadge", () => {
  it("已知状态返回对应中文与颜色", () => {
    expect(statusBadge("finished")).toMatchObject({ label: "已完成", type: "success" });
    expect(statusBadge("failed")).toMatchObject({ label: "失败", type: "danger" });
  });

  it("未知状态按计划中显示，不抛错（后端加新状态时页面不白屏）", () => {
    expect(statusBadge("new_status").label).toBe("计划中");
    expect(statusBadge(null).label).toBe("计划中");
    expect(statusBadge(undefined).label).toBe("计划中");
  });
});

describe("isNumericValue", () => {
  it("数字与数字字符串算可对比", () => {
    expect(isNumericValue(99.2)).toBe(true);
    expect(isNumericValue("420")).toBe(true);
  });

  it("文本、空值不算可对比", () => {
    expect(isNumericValue("未测")).toBe(false);
    expect(isNumericValue("")).toBe(false);
    expect(isNumericValue(null)).toBe(false);
    expect(isNumericValue(undefined)).toBe(false);
    expect(isNumericValue("1.2.3")).toBe(false);
  });
});

describe("formatMetric", () => {
  it("数值 + 单位", () => {
    expect(formatMetric({ name: "抗拉强度", value: 420, unit: "MPa" })).toBe("抗拉强度 420 MPa");
  });

  it("整数不补小数位，小数保留原值", () => {
    expect(formatMetric({ name: "致密度", value: 99.2, unit: "%" })).toBe("致密度 99.2 %");
    expect(formatMetric({ name: "样本数", value: 3, unit: null })).toBe("样本数 3");
  });

  it("文本值原样展示，不当数字格式化", () => {
    expect(formatMetric({ name: "表面粗糙度", value: "未测", unit: null })).toBe(
      "表面粗糙度 未测"
    );
  });

  it("单位为空时不产生尾随空格", () => {
    const out = formatMetric({ name: "数量", value: 5, unit: null });
    expect(out).toBe("数量 5");
    expect(out.endsWith(" ")).toBe(false);
  });

  it("单位存在但值为空时，只显示名称和单位，不显示 undefined", () => {
    const out = formatMetric({ name: "抗拉强度", value: "", unit: "MPa" });
    expect(out).toBe("抗拉强度 MPa");
    expect(out).not.toContain("undefined");
  });
});

describe("comparableMetricCount", () => {
  it("只数能转数字的指标", () => {
    const r = record({
      metrics: [
        { name: "致密度", value: 99.2, unit: "%" },
        { name: "抗拉强度", value: "420", unit: "MPa" },
        { name: "表面粗糙度", value: "未测", unit: null },
      ],
    });
    expect(comparableMetricCount(r)).toBe(2);
  });

  it("没有指标时返回 0", () => {
    expect(comparableMetricCount(record())).toBe(0);
  });
});

describe("conditionRows", () => {
  it("普通键值直接展开", () => {
    expect(conditionRows({ 激光功率: "200 W", 扫描速度: "800 mm/s" })).toEqual([
      { label: "激光功率", value: "200 W" },
      { label: "扫描速度", value: "800 mm/s" },
    ]);
  });

  it("值为对象时序列化，不渲染成 [object Object]", () => {
    const rows = conditionRows({ 保护气体: { 类型: "Ar", 流量: 15 } });
    expect(rows[0].value).not.toContain("[object Object]");
    expect(rows[0].value).toContain("Ar");
  });

  it("空值显示破折号", () => {
    expect(conditionRows({ 备注: null })[0].value).toBe("—");
    expect(conditionRows({ 备注: "" })[0].value).toBe("—");
  });

  it("空条件与 null 返回空数组", () => {
    expect(conditionRows({})).toEqual([]);
    expect(conditionRows(null)).toEqual([]);
    expect(conditionRows(undefined)).toEqual([]);
  });

  it("空白键被过滤掉", () => {
    expect(conditionRows({ "  ": "值" })).toEqual([]);
  });
});

describe("statusCounts", () => {
  it("按状态统计数量", () => {
    const counts = statusCounts([
      record({ status: "finished" }),
      record({ status: "finished" }),
      record({ status: "planning" }),
    ]);
    expect(counts).toEqual({ finished: 2, planning: 1 });
  });

  it("空列表返回空对象", () => {
    expect(statusCounts([])).toEqual({});
  });
});
