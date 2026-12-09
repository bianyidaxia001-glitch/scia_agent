/**
 * 学科列表 composable（B9-10）。
 *
 * ## 守什么
 *
 * 改造前两个页面各写死一份 `["金融经济", "材料科学"]`，注释写着「保持一致」——
 * 靠注释维持一致性就是会不一致。这组用例锁住：
 *
 * 1. 列表真的来自接口（不写死）
 * 2. 多个组件共用一次请求（模块级缓存）
 * 3. **接口失败时返回空数组，不回退硬编码**
 *    —— 回退会让「加学科」在接口挂掉时静默失效，且看起来像「本来就没这个学科」
 * 4. 兜底本体（generic，`subject_tags` 为空）不出现在学科列表里
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { OntologySummary } from "@/api/domain";

const apiGetOntologyList = vi.fn();

vi.mock("@/api/domain", () => ({
  apiGetOntologyList: () => apiGetOntologyList(),
}));

/** 造一个本体的最小形态。默认给齐必填字段，用例只覆盖关心的部分。 */
function makeOntology(over: Partial<OntologySummary> = {}): OntologySummary {
  return {
    id: "additive",
    name: "增材制造",
    extractor_kind: "lexicon",
    subject_tags: ["材料科学"],
    term_count: 302,
    is_fallback: false,
    notes: "",
    entity_types: [],
    predicates: [],
    ...over,
  };
}

async function freshComposable() {
  const mod = await import("@/composables/useSubjects");
  mod.__resetSubjectsCache();
  return mod.useSubjects();
}

describe("useSubjects", () => {
  beforeEach(() => {
    apiGetOntologyList.mockReset();
  });

  it("学科列表来自接口的 subject_tags", async () => {
    apiGetOntologyList.mockResolvedValue([
      makeOntology({ id: "additive", subject_tags: ["材料科学", "增材制造"] }),
      makeOntology({ id: "corporate_finance", subject_tags: ["金融经济"] }),
    ]);
    const { subjects, ensureLoaded } = await freshComposable();
    await ensureLoaded();
    expect(subjects.value).toEqual(["材料科学", "增材制造", "金融经济"]);
  });

  it("兜底本体的空 subject_tags 不会产生空字符串选项", async () => {
    apiGetOntologyList.mockResolvedValue([
      makeOntology({ id: "additive", subject_tags: ["材料科学"] }),
      makeOntology({
        id: "generic",
        name: "通用",
        extractor_kind: "llm",
        subject_tags: [],
        is_fallback: true,
        term_count: 0,
      }),
    ]);
    const { subjects, ensureLoaded } = await freshComposable();
    await ensureLoaded();
    // generic 是「认不出学科时的兜底」，不是学科本身 —— 不能进下拉
    expect(subjects.value).toEqual(["材料科学"]);
    expect(subjects.value).not.toContain("");
  });

  it("重复的学科词只出现一次", async () => {
    apiGetOntologyList.mockResolvedValue([
      makeOntology({ id: "a", subject_tags: ["材料科学"] }),
      makeOntology({ id: "b", subject_tags: ["材料科学", "金融经济"] }),
    ]);
    const { subjects, ensureLoaded } = await freshComposable();
    await ensureLoaded();
    expect(subjects.value).toEqual(["材料科学", "金融经济"]);
  });

  it("多次调用只请求一次（模块级缓存）", async () => {
    apiGetOntologyList.mockResolvedValue([makeOntology()]);
    const { ensureLoaded } = await freshComposable();
    await ensureLoaded();
    await ensureLoaded();
    await ensureLoaded();
    expect(apiGetOntologyList).toHaveBeenCalledTimes(1);
  });

  it("并发调用也只请求一次（共享同一个 promise）", async () => {
    apiGetOntologyList.mockResolvedValue([makeOntology()]);
    const { ensureLoaded } = await freshComposable();
    await Promise.all([ensureLoaded(), ensureLoaded(), ensureLoaded()]);
    expect(apiGetOntologyList).toHaveBeenCalledTimes(1);
  });

  it("refresh 强制重取", async () => {
    apiGetOntologyList.mockResolvedValue([makeOntology()]);
    const { ensureLoaded, refresh } = await freshComposable();
    await ensureLoaded();
    await refresh();
    expect(apiGetOntologyList).toHaveBeenCalledTimes(2);
  });

  it("接口失败时是空数组，**不回退硬编码**", async () => {
    apiGetOntologyList.mockRejectedValue(new Error("网络挂了"));
    const { subjects, ensureLoaded } = await freshComposable();
    await ensureLoaded();
    // 关键断言：不能是 ["金融经济","材料科学"] —— 那会让「加学科」静默失效
    expect(subjects.value).toEqual([]);
  });

  it("接口失败后不缓存成功状态，下次还会重试", async () => {
    apiGetOntologyList.mockRejectedValueOnce(new Error("第一次失败"));
    const { subjects, ensureLoaded } = await freshComposable();
    await ensureLoaded();
    expect(subjects.value).toEqual([]);

    apiGetOntologyList.mockResolvedValue([makeOntology()]);
    await ensureLoaded();
    expect(subjects.value).toEqual(["材料科学"]);
  });

  it("老接口没有 ontologies 字段时按空处理", async () => {
    apiGetOntologyList.mockResolvedValue([]);
    const { subjects, ensureLoaded } = await freshComposable();
    await ensureLoaded();
    expect(subjects.value).toEqual([]);
  });
});
