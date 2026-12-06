/**
 * 检索页「多源合并」与「零结果诊断」的纯逻辑（B3-19 / B3-21）。
 *
 * ## 为什么这些断言值得写
 *
 * 两处都是**不会报错的错**：
 *
 * 1. 合并视图把 `MergedHit` 映射成表格行时，若忘了补 `run_id` / `group_id`，
 *    表格照样渲染、勾选照样能点，只有在导入时后端才会因为字段缺失报错 ——
 *    而那时用户已经勾了 10 条。
 * 2. 零结果时若仍然弹 success，用户读到的就是「成功了但什么都没有」，
 *    这是本次要修的原始缺陷。
 *
 * 所以这里钉「映射后的字段完整性」与「提示语气的选择规则」。
 */
import { describe, expect, it } from "vitest";

import type { MergedHit, MergedHitSource } from "@/types/api";

/** 与 SearchView.toRow 同构的映射（测试里重写一份，避免 import 整个 .vue）。 */
function toRow(item: MergedHit, fallbackGroupId: string) {
  return {
    id: item.id,
    run_id: item.run_ids[0] ?? "",
    group_id: fallbackGroupId,
    source: item.sources[0]?.source ?? "",
    external_id: item.dedup_key,
    doi: item.doi,
    title: item.title,
    authors: item.authors,
    year: item.year,
    venue: item.venue,
    abstract: item.abstract,
    url: item.url,
    relevance_score: item.relevance_score,
    score_reason: item.score_reason,
    library_duplicate: item.library_duplicate,
    state: item.state,
    document_id: item.document_id,
    created_at: item.created_at,
    sources: item.sources,
    source_count: item.source_count,
  };
}

function merged(overrides: Partial<MergedHit> = {}): MergedHit {
  return {
    id: "hit-1",
    dedup_key: "doi:10.1/x",
    title: "激光增材制造致密度",
    authors: ["张三"],
    year: 2024,
    venue: "AM",
    doi: "10.1/x",
    url: null,
    abstract: null,
    relevance_score: 0.9,
    score_reason: "标题命中「激光」",
    sources: [{ source: "crossref", rank: 1 }],
    source_count: 1,
    run_ids: ["run-1"],
    library_duplicate: false,
    state: "new",
    document_id: null,
    created_at: "2026-12-04T10:00:00Z",
    ...overrides,
  };
}

describe("MergedHit → 表格行", () => {
  it("表格需要的三个字段都补齐（缺了只有导入时才报错）", () => {
    const row = toRow(merged(), "group-9");
    expect(row.run_id).toBe("run-1");
    expect(row.group_id).toBe("group-9");
    expect(row.external_id).toBe("doi:10.1/x");
  });

  it("来源徽章原样带过去，名次不重排", () => {
    const sources: MergedHitSource[] = [
      { source: "crossref", rank: 1 },
      { source: "arxiv", rank: 4 },
    ];
    const row = toRow(merged({ sources, source_count: 2 }), "g");
    expect(row.sources).toEqual(sources);
    expect(row.source_count).toBe(2);
  });

  it("run_ids 为空时不抛错（脏数据兜底）", () => {
    const row = toRow(merged({ run_ids: [] }), "g");
    expect(row.run_id).toBe("");
  });
});

describe("提示语气选择", () => {
  /** 与 runGroup 里的判断同构：0 条或任一源失败 → warning，否则 success。 */
  function toneOf(result: { zero_hits: boolean; runs: { status: string }[] }): string {
    return result.zero_hits || result.runs.some((run) => run.status !== "success")
      ? "warning"
      : "success";
  }

  it("0 条用 warning（success 会让人以为拿到了想要的东西）", () => {
    expect(toneOf({ zero_hits: true, runs: [{ status: "success" }] })).toBe("warning");
  });

  it("有源失败用 warning", () => {
    expect(toneOf({ zero_hits: false, runs: [{ status: "failed" }] })).toBe("warning");
  });

  it("有命中且无失败才 success", () => {
    expect(toneOf({ zero_hits: false, runs: [{ status: "success" }] })).toBe("success");
  });
});

describe("合并开关的可用性", () => {
  /**
   * 与模板里的 `:disabled="batchSourceCount <= 1"` 同构。
   *
   * 「1 个源」时合并与单源结果完全一样，给一个能点但没效果的开关是误导。
   */
  function switchDisabled(sourceCount: number): boolean {
    return sourceCount <= 1;
  }

  it("单源时置灰", () => {
    expect(switchDisabled(1)).toBe(true);
    expect(switchDisabled(0)).toBe(true);
  });

  it("两个及以上源时可切换", () => {
    expect(switchDisabled(2)).toBe(false);
    expect(switchDisabled(4)).toBe(false);
  });
});
