import { describe, expect, it } from "vitest";

import {
  EXPERIMENT_STATUS_LABELS,
  EXPERIMENT_STATUS_TAG_TYPES,
} from "@/constants/labels";

/**
 * 前后端状态枚举必须逐字对齐。
 *
 * 11-13 前这里写的是 draft/completed/adopted/rolled_back，而后端
 * ExperimentRecordStatus 是 planning/running/finished/failed，
 * FeedbackView.vue:798 取不到值会显示空白。编译和类型检查都发现不了，
 * 所以固定成用例。
 */
describe("实验状态标签", () => {
  const backendStates = ["planning", "running", "finished", "failed"];

  it.each(backendStates)("后端状态 %s 有中文标签", (state) => {
    expect(EXPERIMENT_STATUS_LABELS[state]).toBeTruthy();
  });

  it.each(backendStates)("后端状态 %s 有标签颜色", (state) => {
    expect(EXPERIMENT_STATUS_TAG_TYPES[state]).toBeTruthy();
  });

  it("没有后端不存在、前端独有的旧状态", () => {
    const extras = Object.keys(EXPERIMENT_STATUS_LABELS).filter(
      (k) => !backendStates.includes(k),
    );
    expect(extras).toEqual([]);
  });
});
