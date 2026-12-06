/**
 * 硬同 / 软同在导入结果里的文案（B3-9）。
 *
 * ## 这段为什么值得单测
 *
 * 两种重复在界面上长得几乎一样，但**用户要做的事完全不同**：
 *
 * | | 后端行为 | 用户要做什么 |
 * |---|---|---|
 * | 硬同（`doi` / `file_hash` / `title_year`） | 跳过新建 | 什么都不用做 |
 * | 软同（`title_overlap`） | **照常入库** | 可能要合并，也可能不用管 |
 *
 * 文案一旦退化成「都是疑似重复」，用户对软同会以为「这次没导进来」，
 * 回头再传一遍 —— 于是真的多出一条重复记录。这是静默的错误，
 * 只有靠断言钉住文案与分组。
 */
import { describe, expect, it } from "vitest";

import type { DuplicateInfo } from "@/types/api";
import { describeDuplicateItem } from "@/utils/dedup";

function item(overrides: Partial<DuplicateInfo> = {}): DuplicateInfo {
  return {
    id: "doc-1",
    title: "Laser powder bed fusion of Cu-Cr alloys",
    year: 2024,
    reason: "doi",
    score: null,
    owner_display_name: null,
    is_owned_by_requester: true,
    ...overrides,
  };
}

describe("describeDuplicateItem", () => {
  it("硬同只给原因，不带相似度", () => {
    expect(describeDuplicateItem(item({ reason: "doi" }))).toBe("DOI 相同");
    expect(describeDuplicateItem(item({ reason: "file_hash" }))).toBe("文件指纹相同");
    expect(describeDuplicateItem(item({ reason: "title_year" }))).toBe("标题与年份相同");
  });

  it("软同带整数百分比（0.985 → 99%）", () => {
    const text = describeDuplicateItem(item({ reason: "title_overlap", score: 0.985 }));
    expect(text).toContain("标题高度相似");
    expect(text).toContain("99%");
    // 不给小数：98.5% 会让用户以为是精确测量值
    expect(text).not.toContain("98.5");
  });

  it("软同的文案里必须出现「不同版本」这层意思", () => {
    // 这一条是「别把预印本当重复删掉」的最后一道提示
    const text = describeDuplicateItem(item({ reason: "title_overlap", score: 0.97 }));
    expect(text).toMatch(/不同版本|可能是同一篇/);
  });

  it("score 为 0 也要显示（0 是合法值，不能当假值吞掉）", () => {
    const text = describeDuplicateItem(item({ reason: "title_overlap", score: 0 }));
    expect(text).toContain("0%");
  });

  it("标题一字不差但年份不同：文案必须点出「年份不同」", () => {
    // 沿用 title_year（「标题与年份相同」）会让用户以为年份也一样，
    // 于是直接合并掉预印本或正刊其中一个版本。
    const text = describeDuplicateItem(item({ reason: "title_only" }));
    expect(text).toContain("年份不同");
    expect(text).toContain("预印本");
  });

  it("未知 reason 原样透出，不显示空白", () => {
    expect(describeDuplicateItem(item({ reason: "brand_new_rule" }))).toBe("brand_new_rule");
  });
});

/* ---------------- 复制引文时的文本整理（B3-3） ---------------- */

describe("singleReferenceText", () => {
  it("去掉行首编号（整表里的 [1] 粘到正文里会被当成引用标记）", async () => {
    const { singleReferenceText } = await import("@/utils/citation");
    expect(singleReferenceText("[1] 张三. 激光选区熔化[J]. 材料工程, 2024, 12(3): 45-52.")).toBe(
      "张三. 激光选区熔化[J]. 材料工程, 2024, 12(3): 45-52.",
    );
  });

  it("只剥行首：题名里的 [1] 不动", async () => {
    const { singleReferenceText } = await import("@/utils/citation");
    const text = "王五. 关于 [1] 号标准的讨论[J]. 标准科学, 2020.";
    expect(singleReferenceText(text)).toBe(text);
  });

  it("BOM 去掉（Word 里表现为前面有个删不掉的空格）", async () => {
    const { singleReferenceText } = await import("@/utils/citation");
    expect(singleReferenceText("\uFEFF[3] 李四. 题名[J]. 刊名, 2021.")).toBe(
      "李四. 题名[J]. 刊名, 2021.",
    );
  });

  it("两位数编号也认", async () => {
    const { singleReferenceText } = await import("@/utils/citation");
    expect(singleReferenceText("[12] 赵六. 题名[J].")).toBe("赵六. 题名[J].");
  });

  it("没有编号时原样返回", async () => {
    const { singleReferenceText } = await import("@/utils/citation");
    expect(singleReferenceText("张三. 题名[J].")).toBe("张三. 题名[J].");
  });
});
