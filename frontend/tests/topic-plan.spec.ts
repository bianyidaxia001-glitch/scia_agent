import { describe, expect, it } from "vitest";

import type { TopicPlanItem } from "@/api/topics";
import {
  DIMENSION_META,
  dimensionRows,
  docIdsLabel,
  shortBatchId,
  sourceBadge,
} from "@/utils/topic-plan";

/**
 * 选题方案的展示规则（B02 / B03）。
 *
 * 钉住三件「错了也不报错、只是骗人」的事：
 * 1. 模型漏维度时必须显式显示「未生成」，不能让用户以为只有两个维度；
 * 2. 来源标签只能二选一，且只有 `literature` 算文献支撑——
 *    把推演显示成「文献支撑」是这个菜单最严重的事故；
 * 3. 没有引用文献时必须说「暂无具体文献」，不能显示「0 篇文献」这种像坏了的文案。
 */

function plan(patch: Partial<TopicPlanItem> = {}): TopicPlanItem {
  return {
    id: "11111111-1111-1111-1111-111111111111",
    status: "generated",
    title: "示例方案",
    reason: "示例理由",
    tag: "激光选区熔化",
    year: 2024,
    doc_ids: [],
    dimensions: {},
    needs_verification: true,
    ...patch,
  };
}

describe("DIMENSION_META", () => {
  it("顺序固定为 政策 → 市场 → 社会痛点", () => {
    expect(DIMENSION_META.map((d) => d.key)).toEqual(["policy", "market", "pain_point"]);
  });

  it("中文名与三个 key 一一对应", () => {
    expect(DIMENSION_META.map((d) => d.label)).toEqual(["政策", "市场", "社会痛点"]);
  });
});

describe("dimensionRows", () => {
  it("三维度齐全时返回三行且有内容", () => {
    const rows = dimensionRows(
      plan({
        dimensions: {
          policy: { text: "政策内容", source: "model_inferred", document_id: null },
          market: { text: "市场内容", source: "model_inferred", document_id: null },
          pain_point: { text: "痛点内容", source: "literature", document_id: "doc-1" },
        },
      })
    );
    expect(rows).toHaveLength(3);
    expect(rows.map((r) => r.dimension?.text)).toEqual(["政策内容", "市场内容", "痛点内容"]);
  });

  it("模型漏掉某个维度时仍返回三行，缺的那行 dimension 为 null", () => {
    const rows = dimensionRows(
      plan({
        dimensions: {
          policy: { text: "只有政策", source: "model_inferred", document_id: null },
        },
      })
    );
    expect(rows).toHaveLength(3);
    expect(rows[0].dimension?.text).toBe("只有政策");
    expect(rows[1].dimension).toBeNull();
    expect(rows[2].dimension).toBeNull();
  });

  it("dimensions 为空对象时也是三行，全部为 null", () => {
    const rows = dimensionRows(plan({ dimensions: {} }));
    expect(rows).toHaveLength(3);
    expect(rows.every((r) => r.dimension === null)).toBe(true);
  });

  it("维度 key 与展示顺序绑定，不受对象插入顺序影响", () => {
    const rows = dimensionRows(
      plan({
        dimensions: {
          pain_point: { text: "痛点", source: "model_inferred", document_id: null },
          policy: { text: "政策", source: "model_inferred", document_id: null },
        },
      })
    );
    expect(rows[0].key).toBe("policy");
    expect(rows[0].dimension?.text).toBe("政策");
    expect(rows[2].key).toBe("pain_point");
    expect(rows[2].dimension?.text).toBe("痛点");
  });
});

describe("sourceBadge", () => {
  it("literature → 绿色「文献支撑」", () => {
    expect(sourceBadge("literature")).toEqual({ type: "success", text: "文献支撑" });
  });

  it("model_inferred → 琥珀色「模型推演」", () => {
    expect(sourceBadge("model_inferred")).toEqual({ type: "warning", text: "模型推演" });
  });

  it("未知取值一律按推演处理（宁保守不夸大）", () => {
    expect(sourceBadge("some_new_value").type).toBe("warning");
    expect(sourceBadge(null).type).toBe("warning");
    expect(sourceBadge(undefined).type).toBe("warning");
    expect(sourceBadge("").type).toBe("warning");
  });

  it("两种来源的标签类型必须不同，否则用户分不出来", () => {
    expect(sourceBadge("literature").type).not.toBe(sourceBadge("model_inferred").type);
  });
});

describe("docIdsLabel", () => {
  it("有引用时显示篇数", () => {
    expect(docIdsLabel(["a", "b"])).toBe("2 篇文献");
  });

  it("没有引用时说「暂无具体文献」，不说「0 篇文献」", () => {
    expect(docIdsLabel([])).toBe("暂无具体文献");
    expect(docIdsLabel(null)).toBe("暂无具体文献");
    expect(docIdsLabel(undefined)).toBe("暂无具体文献");
  });
});

describe("shortBatchId", () => {
  it("取前 8 位", () => {
    expect(shortBatchId("12cd458d-9f3e-4a1b-8c7d-000000000000")).toBe("12cd458d");
  });

  it("空值返回空串，不返回字符串 \"null\"", () => {
    expect(shortBatchId(null)).toBe("");
    expect(shortBatchId(undefined)).toBe("");
    expect(shortBatchId("")).toBe("");
  });
});
