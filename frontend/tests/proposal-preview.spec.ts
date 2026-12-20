/**
 * 开题报告「整篇预览」的组装逻辑（I3-4，2026-12-20）。
 *
 * 钉住四件「错了不报错、只是看起来像一篇完整报告」的事：
 * 1. 7 章齐：6 个正文章按后端顺序 + 参考文献拼成最后一章（后端 sections 里没有它）；
 * 2. 空章（status=missing / 或 ok 但没内容 / 参考文献为空）要显形，不能消失；
 * 3. 字数只算有内容的文本章（不含参考文献、不含占位）；
 * 4. 段落拆分：多个空行不产空段，「说了 ok 但内容是空白」按缺章处理。
 */

import { describe, expect, it } from "vitest";

import {
  REFS_EMPTY_HINT,
  buildProposalPreview,
  chapterParagraphs,
  previewSourcesLine,
  previewStatsLine,
  type ProposalPreviewInput,
} from "@/utils/proposalPreview";

function input(patch: Partial<ProposalPreviewInput> = {}): ProposalPreviewInput {
  return {
    title: "开题报告：示例",
    topic_plan_title: "选题方案 A",
    idea_title: "研究方案 B",
    review_title: "综述 C",
    sections: [
      { key: "background", heading: "研究背景", status: "ok", content: "背景第一段。\n\n背景第二段。" },
      { key: "review", heading: "文献综述", status: "ok", content: "综述正文 [1]。" },
      { key: "question", heading: "研究问题", status: "ok", content: "问题正文。" },
      { key: "method", heading: "研究方法", status: "ok", content: "方法正文。" },
      { key: "innovation", heading: "创新点", status: "ok", content: "创新正文。" },
      { key: "schedule", heading: "进度安排", status: "ok", content: "第 1 学期：调研；第 2 学期：写作。" },
    ],
    references: [
      { document_id: "d1", text: "[1] 作者A. 题名A[J]. 刊名, 2024." },
      { document_id: "d2", text: "[2] 作者B. 题名B[J]. 刊名, 2025." },
    ],
    ...patch,
  };
}

describe("chapterParagraphs", () => {
  it("按空行拆段并去首尾空白", () => {
    expect(chapterParagraphs("第一段。\n\n第二段。")).toEqual(["第一段。", "第二段。"]);
  });

  it("多个空行 / 行尾空格不产生空段", () => {
    expect(chapterParagraphs("A\n\n\nB  \n  \n\n C")).toEqual(["A", "B", "C"]);
  });

  it("单个换行不拆段（段内换行保留）", () => {
    expect(chapterParagraphs("第一行\n第二行")).toEqual(["第一行\n第二行"]);
  });

  it("空 / null / 纯空白 → []", () => {
    expect(chapterParagraphs("")).toEqual([]);
    expect(chapterParagraphs(null)).toEqual([]);
    expect(chapterParagraphs("  \n\n \t ")).toEqual([]);
  });
});

describe("buildProposalPreview：章节齐全", () => {
  const model = buildProposalPreview(input());

  it("7 章：6 个正文章按顺序 + 参考文献最后一章", () => {
    expect(model.chapters.map((c) => c.heading)).toEqual([
      "研究背景",
      "文献综述",
      "研究问题",
      "研究方法",
      "创新点",
      "进度安排",
      "参考文献",
    ]);
    expect(model.chapters.map((c) => c.order)).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(model.totalSections).toBe(7);
  });

  it("参考文献是 kind=references，条目原样（已带 [n]）", () => {
    const refs = model.chapters[6];
    expect(refs.kind).toBe("references");
    expect(refs.items).toEqual(input().references.map((r) => r.text));
    expect(refs.missing).toBe(false);
    expect(refs.paragraphs).toEqual([]);
    expect(refs.chars).toBe(0);
  });

  it("段落拆好，字数只算文本章（不含参考文献）", () => {
    // 背景两段：4 + 6 = 10 字？按去空白字符计
    const bg = model.chapters[0];
    expect(bg.paragraphs).toEqual(["背景第一段。", "背景第二段。"]);
    expect(bg.chars).toBe("背景第一段。".length + "背景第二段。".length);
    expect(model.totalChars).toBeGreaterThan(0);
    expect(model.referenceCount).toBe(2);
  });

  it("齐全：filledCount=7、missingCount=0", () => {
    expect(model.filledCount).toBe(7);
    expect(model.missingCount).toBe(0);
  });

  it("statsLine：「7 / 7 章有内容 · 正文 N 字 · 参考文献 2 条」", () => {
    expect(previewStatsLine(model)).toBe(
      `7 / 7 章有内容 · 正文 ${model.totalChars.toLocaleString("en-US")} 字 · 参考文献 2 条`,
    );
  });
});

describe("buildProposalPreview：缺章要显形", () => {
  const model = buildProposalPreview(
    input({
      idea_title: null,
      review_title: null,
      sections: [
        { key: "background", heading: "研究背景", status: "ok", content: "背景正文。" },
        {
          key: "review",
          heading: "文献综述",
          status: "missing",
          content: "",
          hint: "去 写作→综述 生成一篇综述后回来重建",
        },
        {
          key: "question",
          heading: "研究问题",
          status: "missing",
          content: "（待补充）",
          hint: "去 构思→方案 生成或选一个研究方案",
        },
        { key: "method", heading: "研究方法", status: "missing", content: "", hint: "同上" },
        { key: "innovation", heading: "创新点", status: "missing", content: "", hint: "同上" },
        {
          key: "schedule",
          heading: "进度安排",
          status: "missing",
          content: "（还没填进度安排）",
          hint: "自己按季度写",
        },
      ],
      references: [],
    }),
  );

  it("缺章不消失：仍在原位、missing=true、带 hint 与占位文本", () => {
    expect(model.chapters).toHaveLength(7);
    const review = model.chapters[1];
    expect(review.missing).toBe(true);
    expect(review.hint).toContain("写作→综述");
    expect(review.paragraphs).toEqual([]);
    const question = model.chapters[2];
    expect(question.missing).toBe(true);
    expect(question.placeholder).toBe("（待补充）");
  });

  it("参考文献为空 → 第 7 章 missing=true，hint=REFS_EMPTY_HINT", () => {
    const refs = model.chapters[6];
    expect(refs.missing).toBe(true);
    expect(refs.items).toEqual([]);
    expect(refs.hint).toBe(REFS_EMPTY_HINT);
  });

  it("字数只算有内容的文本章（缺章占位不计）", () => {
    expect(model.totalChars).toBe("背景正文。".length);
  });

  it("filledCount=1、missingCount=6；statsLine 带「缺 6 章」", () => {
    expect(model.filledCount).toBe(1);
    expect(model.missingCount).toBe(6);
    const line = previewStatsLine(model);
    expect(line).toContain("1 / 7 章有内容");
    expect(line).toContain("缺 6 章");
    expect(line).not.toContain("参考文献"); // 0 条不显示
  });
});

describe("buildProposalPreview：说了 ok 但内容空白 → 按缺章处理", () => {
  it("空内容 / 纯空白内容算缺章（不能渲染只有标题的空章）", () => {
    const model = buildProposalPreview(
      input({
        sections: [
          { key: "background", heading: "研究背景", status: "ok", content: "   \n\n  " },
          { key: "review", heading: "文献综述", status: "ok", content: "正文。" },
        ],
        references: [{ document_id: "d1", text: "[1] 条目" }],
      }),
    );
    expect(model.chapters[0].missing).toBe(true);
    expect(model.chapters[0].paragraphs).toEqual([]);
    expect(model.chapters[1].missing).toBe(false);
    // 共 3 章（背景缺、文献综述有、参考文献有）→ 有内容 2 章
    expect(model.totalSections).toBe(3);
    expect(model.filledCount).toBe(2);
    expect(model.missingCount).toBe(1);
  });

  it("没有 sections 也没有 references → 仍出 1 章（参考文献，空）", () => {
    const model = buildProposalPreview({ title: "x", sections: [], references: [] });
    expect(model.chapters.map((c) => c.key)).toEqual(["references"]);
    expect(model.totalSections).toBe(1);
    expect(model.missingCount).toBe(1);
  });
});

describe("previewSourcesLine", () => {
  it("三项都在时用 ｜ 连接", () => {
    expect(previewSourcesLine(input())).toBe("选题方案：选题方案 A ｜ 研究方案：研究方案 B ｜ 综述：综述 C");
  });

  it("缺的跳过", () => {
    expect(previewSourcesLine(input({ idea_title: null, review_title: "" }))).toBe("选题方案：选题方案 A");
  });
});
