/**
 * 「正文命中」标记的判定（B3-10）。
 *
 * 这个标签存在的原因只有一个：检索扩到正文之后，用户会搜到「标题/作者/期刊
 * 都不含这个词」的行。不解释的话他只会认为「搜出来的东西不对」。
 *
 * 所以下面每一条都在钉「什么时候**不该**标」 —— 误标比不标更坏：
 * 一个把普通标题命中也标成「正文命中」的实现，会让人彻底不再看这个标签。
 */
import { describe, expect, it } from "vitest";

import { isBodyOnlyMatch, metadataMatches } from "@/utils/documentSearch";

const base = {
  title: "激光选区熔化工艺参数优化",
  authors: ["张三", "李四"],
  abstract: "研究了激光功率与扫描速度对致密度的影响",
  venue: "中国激光",
  doi: "10.3788/cjl2024.0102001",
  keywords: ["增材制造", "工艺参数"],
};

describe("metadataMatches", () => {
  it("标题命中", () => {
    expect(metadataMatches(base, "选区熔化")).toBe(true);
  });

  it("作者命中（只给姓）", () => {
    expect(metadataMatches({ ...base, title: "某篇英文文献", authors: ["John Smith"] }, "Smith")).toBe(
      true,
    );
  });

  it("期刊命中", () => {
    expect(metadataMatches(base, "中国激光")).toBe(true);
  });

  it("DOI 命中", () => {
    expect(metadataMatches(base, "10.3788")).toBe(true);
  });

  it("原作者关键词命中", () => {
    expect(metadataMatches(base, "缺陷")).toBe(false);
    expect(metadataMatches(base, "增材制造")).toBe(true);
  });

  it("摘要命中（摘要不在列表里显示，但仍是元数据命中）", () => {
    // 这一条最容易做错：如果只比对「界面上看得见的列」，
    // 摘要命中会被误标成「正文命中」
    expect(metadataMatches(base, "扫描速度")).toBe(true);
  });

  it("大小写不敏感", () => {
    const doc = { ...base, title: "LPBF Process Windows" };
    expect(metadataMatches(doc, "lpbf")).toBe(true);
    expect(metadataMatches(doc, "Lpbf")).toBe(true);
  });

  it("空白差异不算不同（从 PDF 复制来的词常带多余换行）", () => {
    const doc = { ...base, title: "Melt pool monitoring" };
    expect(metadataMatches(doc, "Melt  pool")).toBe(true);
    expect(metadataMatches(doc, "Melt\npool")).toBe(true);
  });

  it("空关键词不算命中", () => {
    expect(metadataMatches(base, "")).toBe(false);
    expect(metadataMatches(base, "   ")).toBe(false);
  });

  it("可空字段缺失时不崩（DOI / 摘要 / 关键词都可以没有）", () => {
    const sparse = { title: "只有标题", authors: [] };
    expect(metadataMatches(sparse, "只有")).toBe(true);
    expect(metadataMatches(sparse, "别的")).toBe(false);
  });
});

describe("isBodyOnlyMatch", () => {
  it("元数据里都没有 → 是正文命中", () => {
    expect(isBodyOnlyMatch(base, "balling")).toBe(true);
  });

  it("标题命中 → 不是正文命中", () => {
    expect(isBodyOnlyMatch(base, "选区熔化")).toBe(false);
  });

  it("作者命中 → 不是正文命中", () => {
    expect(isBodyOnlyMatch(base, "张三")).toBe(false);
  });

  it("摘要命中 → 不是正文命中（否则「摘要」这一类会被误标）", () => {
    expect(isBodyOnlyMatch(base, "致密度")).toBe(false);
  });

  it("空关键词 → 不标（没有搜索时整列挂满标签比不标更糟）", () => {
    expect(isBodyOnlyMatch(base, "")).toBe(false);
    expect(isBodyOnlyMatch(base, "  ")).toBe(false);
  });

  it("关键词只有空格差异时不算正文命中", () => {
    const doc = { ...base, title: "Melt pool monitoring" };
    expect(isBodyOnlyMatch(doc, "Melt pool")).toBe(false);
  });
});

describe("suggestKeyword", () => {
  it("1 个字不查（返回 null）", async () => {
    const { suggestKeyword } = await import("@/utils/documentSearch");
    expect(suggestKeyword("激")).toBeNull();
  });

  it("2 个字开始查，且去掉首尾空白", async () => {
    const { suggestKeyword } = await import("@/utils/documentSearch");
    expect(suggestKeyword("  激光 ")).toBe("激光");
  });

  it("只有空白不查", async () => {
    const { suggestKeyword } = await import("@/utils/documentSearch");
    expect(suggestKeyword("   ")).toBeNull();
    expect(suggestKeyword("")).toBeNull();
  });

  it("英文两个字符就查（不比中文字数更严）", async () => {
    const { suggestKeyword } = await import("@/utils/documentSearch");
    expect(suggestKeyword("LP")).toBe("LP");
  });
});
