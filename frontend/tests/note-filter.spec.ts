/**
 * 笔记列表筛选的纯逻辑单测（F1）。
 *
 * 三个重点，都是「实现看起来对、但用户实际用不了」的类型：
 * 1. 搜批注要能命中（用户记得的是自己写的那句，不是原文）；
 * 2. PDF 摘录只有页码，不能因为「没有段落号」被判成问答沉淀；
 * 3. 按「最近更新」排序时，改过批注的要浮上来。
 */

import { describe, expect, it } from "vitest";

import {
  filterNotes,
  groupByDocument,
  isExcerpt,
  isFiltering,
  locatorOf,
  noteTitle,
} from "@/utils/noteFilter";
import type { ApiNoteWithDoc } from "@/api/notes";

function makeNote(over: Partial<ApiNoteWithDoc> = {}): ApiNoteWithDoc {
  return {
    id: over.id ?? "n1",
    document_id: over.document_id ?? "d1",
    document_title: over.document_title ?? "某篇文献",
    title: over.title ?? "标题",
    content: over.content ?? "正文",
    citations: over.citations ?? [],
    qa_session_id: over.qa_session_id ?? null,
    qa_message_id: over.qa_message_id ?? null,
    paragraph_index: over.paragraph_index ?? null,
    page: over.page ?? null,
    anchor_before: over.anchor_before ?? null,
    anchor_after: over.anchor_after ?? null,
    comment: over.comment ?? null,
    created_at: over.created_at ?? "2026-12-01T00:00:00+00:00",
    updated_at: over.updated_at ?? "2026-12-01T00:00:00+00:00",
  };
}

const EXCERPT = makeNote({
  id: "a",
  paragraph_index: 3,
  content: "能量密度不足时出现未熔合孔。",
  comment: "和我自己的试样对不上，可能是粉末批次差异。",
  title: "未熔合孔",
  created_at: "2026-12-01T00:00:00+00:00",
  updated_at: "2026-12-01T00:00:00+00:00",
});

const PDF_EXCERPT = makeNote({
  id: "b",
  page: 7,
  content: "样本期 2012—2020。",
  title: "样本与数据",
  created_at: "2026-12-02T00:00:00+00:00",
  updated_at: "2026-12-02T00:00:00+00:00",
});

const QA = makeNote({
  id: "c",
  content: "问：监管距离怎么度量？答：三种做法……",
  title: "问答：监管距离的度量",
  created_at: "2026-12-03T00:00:00+00:00",
  updated_at: "2026-12-03T00:00:00+00:00",
});

const ALL = [EXCERPT, PDF_EXCERPT, QA];

describe("isExcerpt", () => {
  it("段落摘录算摘录", () => {
    expect(isExcerpt(EXCERPT)).toBe(true);
  });

  it("只有页码的 PDF 摘录也算摘录", () => {
    /* 这一条守的是一个真 bug：只判 `paragraph_index !== null` 会把所有
       PDF 摘录当成问答沉淀，列表上全标「问答」、轴里的计数也全错。 */
    expect(isExcerpt(PDF_EXCERPT)).toBe(true);
  });

  it("两个锚点都没有才是问答沉淀", () => {
    expect(isExcerpt(QA)).toBe(false);
  });
});

describe("noteTitle / locatorOf", () => {
  it("标题为空时给占位，不显示空白", () => {
    expect(noteTitle(makeNote({ title: "" }))).toBe("（无标题笔记）");
    expect(noteTitle(makeNote({ title: "   " }))).toBe("（无标题笔记）");
  });

  it("段落号显示成 1 起（与阅读顺序一致）", () => {
    // 库里存 0 起（与 segments 的 index 对齐），显示要 1 起
    expect(locatorOf(makeNote({ paragraph_index: 0 }))).toBe("第 1 段");
    expect(locatorOf(makeNote({ paragraph_index: 12 }))).toBe("第 13 段");
  });

  it("页码原样显示，且与段落号不混", () => {
    expect(locatorOf(makeNote({ page: 7 }))).toBe("第 7 页");
    expect(locatorOf(QA)).toBe("问答沉淀");
  });
});

describe("filterNotes", () => {
  it("不传条件时按最近更新倒序", () => {
    expect(filterNotes(ALL).map((n) => n.id)).toEqual(["c", "b", "a"]);
  });

  it("按创建时间排序", () => {
    expect(filterNotes(ALL, { sort: "created" }).map((n) => n.id)).toEqual([
      "c",
      "b",
      "a",
    ]);
  });

  it("改过批注的笔记在「最近更新」里浮上来", () => {
    /* 这条是「改了批注回去看还是第 20 条」那个坑的守门人。
       用 `created_at` 排序时它永远沉在底下。 */
    const touched = { ...EXCERPT, updated_at: "2026-12-09T00:00:00+00:00" };
    const rows = filterNotes([touched, PDF_EXCERPT, QA]);
    expect(rows[0].id).toBe("a");
  });

  it("搜正文", () => {
    expect(filterNotes(ALL, { keyword: "未熔合" }).map((n) => n.id)).toEqual(["a"]);
  });

  it("搜批注（用户记得的往往是这句）", () => {
    const rows = filterNotes(ALL, { keyword: "粉末批次" });
    expect(rows.map((n) => n.id)).toEqual(["a"]);
  });

  it("搜文献标题", () => {
    const rows = filterNotes(
      [makeNote({ id: "x", document_title: "监管距离与企业创新" })],
      { keyword: "监管距离" },
    );
    expect(rows.map((n) => n.id)).toEqual(["x"]);
  });

  it("关键词大小写不敏感", () => {
    const rows = filterNotes(
      [makeNote({ id: "y", content: "Laser Powder Bed Fusion" })],
      { keyword: "powder bed" },
    );
    expect(rows.map((n) => n.id)).toEqual(["y"]);
  });

  it("首尾空格不影响匹配", () => {
    expect(filterNotes(ALL, { keyword: "  未熔合  " }).map((n) => n.id)).toEqual(["a"]);
  });

  it("按类型筛：摘录不含问答沉淀", () => {
    expect(filterNotes(ALL, { kind: "excerpt" }).map((n) => n.id)).toEqual(["b", "a"]);
  });

  it("按类型筛：问答沉淀不含摘录", () => {
    expect(filterNotes(ALL, { kind: "qa" }).map((n) => n.id)).toEqual(["c"]);
  });

  it("按文献筛", () => {
    const rows = filterNotes(
      [
        makeNote({ id: "p", document_id: "d1" }),
        makeNote({ id: "q", document_id: "d2" }),
      ],
      { documentId: "d2" },
    );
    expect(rows.map((n) => n.id)).toEqual(["q"]);
  });

  it("多条件同时生效（类型 + 关键词）", () => {
    const rows = filterNotes(ALL, { kind: "excerpt", keyword: "未熔合" });
    expect(rows.map((n) => n.id)).toEqual(["a"]);
  });

  it("不改动入参数组的顺序", () => {
    const input = [QA, EXCERPT, PDF_EXCERPT];
    const snapshot = input.map((n) => n.id);
    filterNotes(input);
    expect(input.map((n) => n.id)).toEqual(snapshot);
  });

  it("空列表返回空列表", () => {
    expect(filterNotes([], { keyword: "任意" })).toEqual([]);
  });
});

describe("isFiltering", () => {
  it("什么都不传 = 没在筛", () => {
    expect(isFiltering()).toBe(false);
    expect(isFiltering({ keyword: "  ", kind: "all", documentId: "" })).toBe(false);
  });

  it("任一条件生效 = 在筛", () => {
    expect(isFiltering({ keyword: "x" })).toBe(true);
    expect(isFiltering({ kind: "qa" })).toBe(true);
    expect(isFiltering({ documentId: "d1" })).toBe(true);
  });
});

describe("groupByDocument", () => {
  it("按条数降序，标题取文献标题", () => {
    const rows = groupByDocument([
      makeNote({ id: "1", document_id: "d1", document_title: "甲" }),
      makeNote({ id: "2", document_id: "d2", document_title: "乙" }),
      makeNote({ id: "3", document_id: "d2", document_title: "乙" }),
    ]);
    expect(rows.map((r) => [r.title, r.count])).toEqual([
      ["乙", 2],
      ["甲", 1],
    ]);
  });

  it("文献标题为空时给占位，不显示空白", () => {
    const rows = groupByDocument([makeNote({ document_title: "" })]);
    expect(rows[0].title).toBe("（未知文献）");
  });

  it("空列表返回空数组", () => {
    expect(groupByDocument([])).toEqual([]);
  });
});
