/**
 * 「问这篇」的展示工具（P4，2026-12-16）。
 *
 * 钉住三件：会话怎么认（scope.doc_ids 恰好只有这一篇）、段落号怎么算（chunk_index + 1）、
 * 引用摘录怎么截 —— 面板靠它们把「第几段」说对。
 */

import { describe, expect, it } from "vitest";

import { citeExcerpt, citeNumber, findCitationByKey, findDocSession, paragraphNo } from "@/utils/docAsk";
import type { QASession } from "@/types/api";

function session(id: string, docIds: string[]): QASession {
  return {
    id,
    title: id,
    title_source: "fallback",
    scope: { doc_ids: docIds },
    message_count: 0,
    created_at: "2026-12-16T10:00:00+08:00",
    updated_at: "2026-12-16T10:00:00+08:00",
  };
}

describe("findDocSession", () => {
  it("只认 scope.doc_ids 恰好一篇的会话", () => {
    const sessions = [session("a", ["doc-1"]), session("b", ["doc-1", "doc-2"])];
    expect(findDocSession(sessions, "doc-1")?.id).toBe("a");
  });

  it("多个命中取第一个（列表按 updated_at 倒序 = 最近用过的）", () => {
    const sessions = [session("new", ["doc-1"]), session("old", ["doc-1"])];
    expect(findDocSession(sessions, "doc-1")?.id).toBe("new");
  });

  it("多篇会话不算「就这一篇」", () => {
    const sessions = [session("multi", ["doc-1", "doc-2"])];
    expect(findDocSession(sessions, "doc-1")).toBeNull();
  });

  it("没有匹配 / 空 docId / 空列表", () => {
    expect(findDocSession([session("a", ["doc-2"])], "doc-1")).toBeNull();
    expect(findDocSession([session("a", ["doc-1"])], "")).toBeNull();
    expect(findDocSession([], "doc-1")).toBeNull();
  });
});

describe("paragraphNo", () => {
  it("chunk_index 从 0 起 → 第 N 段 = index + 1", () => {
    expect(paragraphNo({ chunk_index: 0 })).toBe("第 1 段");
    expect(paragraphNo({ chunk_index: 4 })).toBe("第 5 段");
  });

  it("没有 chunk（联网引用）→ 空串", () => {
    expect(paragraphNo({ chunk_index: null })).toBe("");
    expect(paragraphNo({ chunk_index: -1 })).toBe("");
    expect(paragraphNo({ chunk_index: Number.NaN })).toBe("");
  });
});

describe("citeExcerpt", () => {
  it("压掉换行、超长截断加省略号", () => {
    expect(citeExcerpt({ snippet: "a\n  b\tc" })).toBe("a b c");
    const long = "字".repeat(80);
    expect(citeExcerpt({ snippet: long }, 10)).toBe("字".repeat(10) + "…");
    expect(citeExcerpt({ snippet: null })).toBe("");
    expect(citeExcerpt({ snippet: "   " })).toBe("");
  });
});

describe("citeNumber", () => {
  it("K1 → 1，与正文上标对得上；认不出原样返回", () => {
    expect(citeNumber("K1")).toBe("1");
    expect(citeNumber("k12")).toBe("12");
    expect(citeNumber("X")).toBe("X");
    expect(citeNumber("")).toBe("");
  });
});

describe("findCitationByKey", () => {
  it("按 key 找引用；找不到返回 null（模型引了不存在的编号）", () => {
    const citations = [
      { key: "K1", snippet: "a" },
      { key: "K2", snippet: "b" },
    ];
    expect(findCitationByKey(citations, "K2")?.snippet).toBe("b");
    expect(findCitationByKey(citations, "K9")).toBeNull();
    expect(findCitationByKey([], "K1")).toBeNull();
  });
});
