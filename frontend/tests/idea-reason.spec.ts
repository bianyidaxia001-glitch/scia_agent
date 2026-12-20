/**
 * 四维评分可读化（I3-2，2026-12-20）。
 *
 * 钉住「错了不报错、只是骗人」的几类事：
 * 1. `score_reason` 为空 → 返回 null（不编造解释）；
 * 2. 扣分项必须逐条说清（重合率 / 哪条检查没过 / 没命中关键词 / 违规词），
 *    且分数不满却没有扣分项时必须有兜底句（不能显示「89% 且无扣分」）；
 * 3. 坏数据（类型不对、缺字段）不抛错、不把别的维度的数据串进来。
 */

import { describe, expect, it } from "vitest";

import type { Idea, IdeaScoreReason } from "@/types/api";
import {
  SCORE_KEYS,
  buildScoreReason,
  deductionCount,
  dimensionScores,
  weightPct,
} from "@/utils/ideaReason";

function idea(patch: Partial<Idea> = {}): Idea {
  return {
    id: "idea-1",
    owner_id: "u-1",
    owner_display_name: "组员A",
    title: "示例方案",
    summary: "示例概述",
    problem: null,
    method: null,
    innovation: null,
    feasibility: null,
    resources: null,
    risks: null,
    category: "金融",
    tags: ["ESG"],
    related_docs: [],
    score_novelty: 0.9,
    score_feasibility: 1,
    score_impact: 0.6667,
    score_compliance: 1,
    score_total: 0.89,
    score_reason: null,
    status: "draft",
    published_at: null,
    model: "m",
    prompt_version: "v",
    generation_ms: 1000,
    error: null,
    favorites_count: 0,
    comments_count: 0,
    rating_count: 0,
    rating_avg: null,
    created_at: "2026-12-08T07:00:00Z",
    updated_at: "2026-12-08T07:00:00Z",
    ...patch,
  };
}

/** 演示库里真实的一条（材料方向，影响面满分、新颖性有重合）。 */
const FULL_REASON: IdeaScoreReason = {
  weights: { novelty: 0.3, feasibility: 0.3, impact: 0.25, compliance: 0.15 },
  novelty: {
    score: 0.886,
    max_overlap: 0.114,
    most_similar_block: "K1",
    note: "新颖性 = 1 − 与最相似资料片段的关键词覆盖率（越不像既有片段越高）",
  },
  feasibility: {
    score: 1.0,
    checks: {
      有可溯源引用: true,
      "方法描述足够具体（≥60 字）": true,
      "含可测量线索（数字或参数/表征等关键词）": true,
    },
  },
  impact: { score: 1.0, matched_keywords: ["激光", "LPBF", "熔池", "缺陷", "孔隙"] },
  compliance: { score: 1.0, hit_terms: [], note: "仅筛查明显违规表述，不替代人工合规审查" },
  total_formula: "0.3*novelty + 0.3*feasibility + 0.25*impact + 0.15*compliance",
  llm_self_score: { novelty: 0.85, feasibility: 0.75, impact: 0.8, compliance: 1.0 },
};

describe("buildScoreReason：正常数据", () => {
  const view = buildScoreReason(idea({ score_reason: FULL_REASON }));

  it("四维齐全、固定顺序、分数取 reason 里的值", () => {
    expect(view).not.toBeNull();
    expect(view!.dimensions.map((d) => d.key)).toEqual([...SCORE_KEYS]);
    expect(view!.dimensions.map((d) => d.label)).toEqual(["新颖性", "可行性", "影响面", "合规性"]);
    expect(view!.dimensions[0].score).toBe(0.886);
    expect(view!.dimensions[0].weight).toBe(0.3);
  });

  it("新颖性：扣分说清「与哪个片段重合了多少」，口径进 notes", () => {
    const nov = view!.dimensions[0];
    expect(nov.deductions).toEqual(["与最相似片段 K1 关键词重合 11%"]);
    expect(nov.passes).toEqual([]);
    expect(nov.notes[0]).toContain("新颖性 = 1 −");
  });

  it("可行性：三条检查全部通过进 passes，没有扣分", () => {
    const fea = view!.dimensions[1];
    expect(fea.deductions).toEqual([]);
    expect(fea.passes).toHaveLength(3);
    expect(fea.passes[0]).toBe("有可溯源引用");
  });

  it("影响面：满分时列出命中的关键词", () => {
    const imp = view!.dimensions[2];
    expect(imp.deductions).toEqual([]);
    expect(imp.passes[0]).toBe("命中领域关键词 5 个：激光、LPBF、熔池、缺陷、孔隙");
  });

  it("合规性：未命中违规词 + 口径说明", () => {
    const com = view!.dimensions[3];
    expect(com.deductions).toEqual([]);
    expect(com.passes).toEqual(["未命中违规表述"]);
    expect(com.notes).toEqual(["仅筛查明显违规表述，不替代人工合规审查"]);
  });

  it("扣分总数 = 各维扣分条数之和（这条 1 处）", () => {
    expect(view!.deductionCount).toBe(1);
    expect(deductionCount(view)).toBe(1);
  });

  it("加权算式把四维和权重写全", () => {
    expect(view!.formula).toBe(
      "新颖性 89% × 30% + 可行性 100% × 30% + 影响面 100% × 25% + 合规性 100% × 15%",
    );
  });

  it("模型自评：按四维顺序、只取数字", () => {
    expect(view!.llmSelf).toEqual([
      { key: "novelty", label: "新颖性", value: 0.85 },
      { key: "feasibility", label: "可行性", value: 0.75 },
      { key: "impact", label: "影响面", value: 0.8 },
      { key: "compliance", label: "合规性", value: 1.0 },
    ]);
  });
});

describe("buildScoreReason：扣分场景", () => {
  it("影响面 0（未命中领域关键词）→ 扣分句点名「未命中」", () => {
    const reason: IdeaScoreReason = {
      weights: { novelty: 0.3, feasibility: 0.3, impact: 0.25, compliance: 0.15 },
      novelty: { score: 0.9743, max_overlap: 0.0257, most_similar_block: "K3" },
      feasibility: { score: 1, checks: { 有可溯源引用: true } },
      impact: { score: 0, matched_keywords: [] },
      compliance: { score: 1, hit_terms: [] },
    };
    const view = buildScoreReason(idea({ score_reason: reason }))!;
    const imp = view.dimensions[2];
    expect(imp.deductions).toEqual(["未命中领域关键词（影响面 0%）"]);
    expect(imp.passes).toEqual([]);
    // 新颖性 1 处 + 影响面 1 处
    expect(view.deductionCount).toBe(2);
  });

  it("影响面部分命中 → 列出命中的词并说明折算后分数", () => {
    const reason: IdeaScoreReason = {
      weights: { novelty: 0.3, feasibility: 0.3, impact: 0.25, compliance: 0.15 },
      novelty: { score: 0.9039, max_overlap: 0.0961, most_similar_block: "K3" },
      feasibility: { score: 1, checks: { 有可溯源引用: true } },
      impact: { score: 0.6667, matched_keywords: ["激光", "熔池"] },
      compliance: { score: 1, hit_terms: [] },
    };
    const view = buildScoreReason(idea({ score_reason: reason }))!;
    const imp = view.dimensions[2];
    expect(imp.passes).toEqual([]);
    expect(imp.deductions).toEqual([
      "只命中 2 个领域关键词：激光、熔池 → 影响面 67%",
    ]);
  });

  it("可行性：未通过的检查项进扣分，通过的进达标", () => {
    const reason: IdeaScoreReason = {
      weights: { novelty: 0.3, feasibility: 0.3, impact: 0.25, compliance: 0.15 },
      novelty: { score: 1, max_overlap: 0, most_similar_block: "" },
      feasibility: {
        score: 0.4,
        checks: {
          有可溯源引用: true,
          "方法描述足够具体（≥60 字）": false,
          "含可测量线索（数字或参数/表征等关键词）": false,
        },
      },
      impact: { score: 1, matched_keywords: ["激光"] },
      compliance: { score: 1, hit_terms: [] },
    };
    const view = buildScoreReason(idea({ score_reason: reason }))!;
    const fea = view.dimensions[1];
    expect(fea.passes).toEqual(["有可溯源引用"]);
    expect(fea.deductions).toEqual([
      "未通过：方法描述足够具体（≥60 字）",
      "未通过：含可测量线索（数字或参数/表征等关键词）",
    ]);
  });

  it("合规命中违规词 → 扣分列出词", () => {
    const reason: IdeaScoreReason = {
      weights: { novelty: 0.3, feasibility: 0.3, impact: 0.25, compliance: 0.15 },
      novelty: { score: 1, max_overlap: 0, most_similar_block: "" },
      feasibility: { score: 1, checks: { 有可溯源引用: true } },
      impact: { score: 1, matched_keywords: ["激光"] },
      compliance: { score: 0, hit_terms: ["代写", "包过"], note: "仅筛查明显违规表述" },
    };
    const view = buildScoreReason(idea({ score_reason: reason }))!;
    const com = view.dimensions[3];
    expect(com.deductions).toEqual(["命中违规表述：代写、包过"]);
    expect(com.passes).toEqual([]);
  });

  it("全部满分 → 扣分数 0", () => {
    const reason: IdeaScoreReason = {
      weights: { novelty: 0.3, feasibility: 0.3, impact: 0.25, compliance: 0.15 },
      novelty: { score: 1, max_overlap: 0, most_similar_block: "" },
      feasibility: { score: 1, checks: { 有可溯源引用: true } },
      impact: { score: 1, matched_keywords: ["激光"] },
      compliance: { score: 1, hit_terms: [] },
    };
    const view = buildScoreReason(idea({ score_reason: reason }))!;
    expect(view.deductionCount).toBe(0);
    expect(view.dimensions[0].passes).toEqual(["与库内片段无关键词重合"]);
  });
});

describe("buildScoreReason：空数据与坏数据", () => {
  it("score_reason 为 null → null（不编解释）", () => {
    expect(buildScoreReason(idea({ score_reason: null }))).toBeNull();
    expect(deductionCount(null)).toBe(0);
  });

  it("score_reason 里缺 weights → weight / formula 为 null，其余照常", () => {
    const view = buildScoreReason(
      idea({ score_reason: { novelty: { score: 0.8, max_overlap: 0.2, most_similar_block: "K2" } } }),
    )!;
    expect(view.dimensions[0].weight).toBeNull();
    expect(view.formula).toBeNull();
    expect(view.dimensions[0].deductions).toEqual(["与最相似片段 K2 关键词重合 20%"]);
  });

  it("分数不满但明细里没有任何扣分项 → 兜底扣分句（不能显示「89% 且无扣分」）", () => {
    const view = buildScoreReason(
      idea({
        score_reason: { novelty: { score: 0.6 } },
        score_feasibility: 1,
        score_impact: 1,
        score_compliance: 0.5,
      }),
    )!;
    expect(view.dimensions[0].deductions).toEqual(["新颖性 60%（明细未记录具体扣分项）"]);
    expect(view.dimensions[3].deductions).toEqual(["合规性 50%（没有记录明细）"]);
    expect(view.deductionCount).toBe(2);
  });

  it("字段类型不对（checks 是数组、matched_keywords 是字符串）不抛错、不串数据", () => {
    const reason = {
      weights: { novelty: 0.3, feasibility: 0.3, impact: 0.25, compliance: 0.15 },
      novelty: { score: 0.7, max_overlap: "bad" },
      feasibility: { score: 1, checks: ["有可溯源引用"] },
      impact: { score: 1, matched_keywords: "激光" },
      compliance: { score: 1, hit_terms: [123, "代写"] },
    } as unknown as IdeaScoreReason;
    const view = buildScoreReason(idea({ score_reason: reason }))!;
    expect(view.dimensions[0].deductions).toEqual(["新颖性 70%（明细未记录具体扣分项）"]);
    expect(view.dimensions[1].passes).toEqual([]);
    expect(view.dimensions[1].deductions).toEqual([]);
    expect(view.dimensions[2].passes).toEqual(["影响面满分"]);
    expect(view.dimensions[3].deductions).toEqual(["命中违规表述：代写"]);
  });

  it("reason 里的分数缺省时回退到 idea.score_*", () => {
    const view = buildScoreReason(
      idea({ score_novelty: 0.55, score_reason: { novelty: { max_overlap: 0.45, most_similar_block: "K9" } } }),
    )!;
    expect(view.dimensions[0].score).toBe(0.55);
    expect(view.dimensions[0].deductions).toEqual(["与最相似片段 K9 关键词重合 45%"]);
  });
});

describe("dimensionScores / weightPct", () => {
  it("dimensionScores 永远 4 行、固定顺序、值来自 idea.score_*", () => {
    const rows = dimensionScores(idea());
    expect(rows.map((r) => r.key)).toEqual(["novelty", "feasibility", "impact", "compliance"]);
    expect(rows.map((r) => r.value)).toEqual([0.9, 1, 0.6667, 1]);
    expect(rows.map((r) => r.label)).toEqual(["新颖性", "可行性", "影响面", "合规性"]);
  });

  it("weightPct：整数不带小数点，非整数保留一位", () => {
    expect(weightPct(0.3)).toBe("30%");
    expect(weightPct(0.15)).toBe("15%");
    expect(weightPct(0.3333)).toBe("33.3%");
  });
});
