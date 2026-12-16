/**
 * 默认本体的选择（N1-1，2026-12-16）。
 *
 * 依据数字（演示库 2026-12-16 实测）：
 * additive 16 · corporate_finance 149 · generic 1011；默认选 corporate_finance
 * 时子图只有 80 节点 / 12 边 / 60 孤立 → 画布剩 1–2 个点。
 */

import { describe, expect, it } from "vitest";

import {
  PREFERRED_DEFAULT_ONTOLOGY,
  ontologyEntityCount,
  pickDefaultOntology,
  type OntologyLike,
} from "@/utils/graphOntology";

const OPTIONS: OntologyLike[] = [
  { id: "additive", isFallback: false, types: [{ id: "material" }, { id: "process" }] },
  {
    id: "corporate_finance",
    isFallback: false,
    types: [{ id: "method" }, { id: "policy" }],
  },
  { id: "generic", isFallback: true, types: [{ id: "factor" }, { id: "metric" }] },
];

/** 演示库真实分布（2026-12-16 实测，只列用到的类型）。 */
const DEMO_COUNTS = {
  material: 13,
  process: 3,
  method: 145,
  policy: 0,
  factor: 257,
  metric: 247,
};

describe("ontologyEntityCount", () => {
  it("按本体声明的类型求和，没出现的类型当 0", () => {
    expect(ontologyEntityCount(OPTIONS[0], DEMO_COUNTS)).toBe(16);
    expect(ontologyEntityCount(OPTIONS[1], DEMO_COUNTS)).toBe(145);
    expect(ontologyEntityCount(OPTIONS[2], DEMO_COUNTS)).toBe(504);
  });

  it("stats 为 null / undefined 时是 0（不是抛错）", () => {
    expect(ontologyEntityCount(OPTIONS[0], null)).toBe(0);
    expect(ontologyEntityCount(OPTIONS[0], undefined)).toBe(0);
  });
});

describe("pickDefaultOntology", () => {
  it("【关键】按数据挑：generic 实体最多 → 选 generic（不是写死的 corporate_finance）", () => {
    /* 这是 N1-1 的核心：现在默认选 corporate_finance 只能画出 1–2 个点。
       数据最多的是 generic（504+ 实体）→ 默认应该是它。 */
    expect(pickDefaultOntology(OPTIONS, DEMO_COUNTS)).toBe("generic");
  });

  it("并列时偏好 PREFERRED_DEFAULT", () => {
    const counts = { material: 1, method: 100, policy: 0, factor: 100, metric: 0 };
    // additive 1 / corporate_finance 100 / generic 100 → 并列 100，偏好 corporate_finance
    expect(pickDefaultOntology(OPTIONS, counts)).toBe(PREFERRED_DEFAULT_ONTOLOGY);
  });

  it("并列且没有偏好项时，选非兜底的那个", () => {
    const options: OntologyLike[] = [
      { id: "generic", isFallback: true, types: [{ id: "factor" }] },
      { id: "additive", isFallback: false, types: [{ id: "material" }] },
    ];
    expect(pickDefaultOntology(options, { factor: 50, material: 50 })).toBe("additive");
  });

  it("全 0 / 没有 stats → 退回旧规则（偏好优先，其次第一个非兜底）", () => {
    expect(pickDefaultOntology(OPTIONS, null)).toBe("corporate_finance");
    expect(pickDefaultOntology(OPTIONS, {})).toBe("corporate_finance");
    expect(pickDefaultOntology(OPTIONS, { material: 0, method: 0, factor: 0 })).toBe(
      "corporate_finance",
    );
  });

  it("偏好项不存在时，旧规则退到第一个非兜底", () => {
    const options = OPTIONS.filter((o) => o.id !== "corporate_finance");
    expect(pickDefaultOntology(options, null)).toBe("additive");
  });

  it("空选项 → 空串（不是抛错）", () => {
    expect(pickDefaultOntology([], DEMO_COUNTS)).toBe("");
  });
});
