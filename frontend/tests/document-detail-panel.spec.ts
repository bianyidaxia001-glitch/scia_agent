/**
 * 右详情面板的表单逻辑（B3-1）。
 *
 * ## 为什么这些断言值得写
 *
 * 面板是「失焦即存」，没有「保存」按钮兜底。三个地方写错都**不报错**：
 *
 * 1. **年份**：`Number("")` 是 0、`Number(" ")` 也是 0。用 `Number(x) || null`
 *    会把「输入 0」静默当成「清空」，而界面提示的是「已保存」；
 * 2. **作者分隔**：`"张三, "` 尾部空串会多出一个空作者，列表里显示「张三、」；
 * 3. **「清空」与「没动」**：两者在表单里都是 `""`。判断错的结果是每次失焦都发
 *    全量 PATCH —— 用户改标题会把 DOI 一起清掉。
 *
 * 这三条在组件里也能写，但只有抽出来才能这么直接地锤。
 */
import { describe, expect, it } from "vitest";

import {
  buildFieldPatch,
  draftFrom,
  isFieldDirty,
  normalized,
  parseYear,
  splitAuthors,
  type DocumentDraft,
} from "@/utils/documentDraft";
import type { DocumentItem } from "@/types/api";

function doc(overrides: Partial<DocumentItem> = {}): DocumentItem {
  return {
    id: "doc-1",
    title: "激光选区熔化致密度研究",
    authors: ["张三", "李四"],
    year: 2024,
    venue: "材料工程",
    doi: "10.3788/CJL2024.0102001",
    abstract: "研究了激光功率与扫描速度对致密度的影响",
    keywords: ["增材制造"],
    url: null,
    source_type: "manual",
    source: "manual",
    volume: "12",
    issue: "3",
    pages: "45-52",
    publisher: null,
    metadata_confidence: 0.9,
    tags: ["激光"],
    is_starred: false,
    visibility: "private",
    owner_id: "user-1",
    file_name: null,
    file_size: null,
    has_file: false,
    created_at: "2026-12-04T10:00:00Z",
    updated_at: "2026-12-04T10:00:00Z",
    ...overrides,
  };
}

function draft(overrides: Partial<DocumentDraft> = {}): DocumentDraft {
  return { ...draftFrom(doc()), ...overrides };
}

describe("draftFrom", () => {
  it("null 文献给一份空草稿（面板不渲染，但不该抛错）", () => {
    const empty = draftFrom(null);
    expect(empty.title).toBe("");
    expect(empty.authors).toBe("");
    expect(empty.year).toBe("");
    expect(empty.tags).toEqual([]);
    expect(empty.visibility).toBe("private");
  });

  it("年份 null → 空串（不是「0」也不是「null」）", () => {
    expect(draftFrom(doc({ year: null })).year).toBe("");
  });

  it("作者用逗号+空格连接，便于阅读与再次解析", () => {
    expect(draftFrom(doc({ authors: ["张三", "李四", "王五"] })).authors).toBe("张三, 李四, 王五");
  });
});

describe("splitAuthors", () => {
  it("尾部逗号不产生空作者", () => {
    expect(splitAuthors("张三, 李四, ")).toEqual(["张三", "李四"]);
  });

  it("中英文逗号与分号都认", () => {
    expect(splitAuthors("张三，李四;王五；赵六")).toEqual(["张三", "李四", "王五", "赵六"]);
  });

  it("全是分隔符 → 空数组（清空作者是合法操作）", () => {
    expect(splitAuthors(" , ，")).toEqual([]);
  });
});

describe("parseYear", () => {
  it("空串是「清空」，不是错误", () => {
    expect(parseYear("")).toEqual({ ok: true, value: null });
    expect(parseYear("   ")).toEqual({ ok: true, value: null });
  });

  it("0 不会被当成「清空」", () => {
    // `Number("0") || null` 会得到 null —— 这正是不能用那个写法的原因
    const result = parseYear("0");
    expect(result.ok).toBe(false);
  });

  it("范围外拒绝", () => {
    expect(parseYear("1799").ok).toBe(false);
    expect(parseYear("2101").ok).toBe(false);
    expect(parseYear("1800")).toEqual({ ok: true, value: 1800 });
    expect(parseYear("2100")).toEqual({ ok: true, value: 2100 });
  });

  it("非数字拒绝（含小数点与负号）", () => {
    for (const raw of ["20x4", "2024.5", "-2024", "２０２４"]) {
      expect(parseYear(raw).ok).toBe(false);
    }
  });
});

describe("buildFieldPatch", () => {
  it("标题空 → 不提交，给出能读的原因", () => {
    const result = buildFieldPatch(draft({ title: "   " }), "title");
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.message).toContain("标题");
    }
  });

  it("标题去首尾空白", () => {
    const result = buildFieldPatch(draft({ title: "  新标题  " }), "title");
    expect(result).toEqual({ ok: true, payload: { title: "新标题" } });
  });

  it("payload 里**只有这一个字段**（全量提交会盖掉别处改动）", () => {
    const result = buildFieldPatch(draft({ venue: "新期刊" }), "venue");
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(Object.keys(result.payload)).toEqual(["venue"]);
    }
  });

  it("文本字段清空 → 发 null 而不是空串", () => {
    const result = buildFieldPatch(draft({ doi: "   " }), "doi");
    expect(result).toEqual({ ok: true, payload: { doi: null } });
  });

  it("卷/期/页各自独立成字段", () => {
    expect(buildFieldPatch(draft({ volume: "13" }), "volume")).toEqual({
      ok: true,
      payload: { volume: "13" },
    });
    expect(buildFieldPatch(draft({ issue: "S1" }), "issue")).toEqual({
      ok: true,
      payload: { issue: "S1" },
    });
    expect(buildFieldPatch(draft({ pages: "45-52" }), "pages")).toEqual({
      ok: true,
      payload: { pages: "45-52" },
    });
  });

  it("年份留空 → 提交 null（清空年份）", () => {
    expect(buildFieldPatch(draft({ year: "" }), "year")).toEqual({
      ok: true,
      payload: { year: null },
    });
  });

  it("年份非法 → 不提交", () => {
    expect(buildFieldPatch(draft({ year: "abc" }), "year").ok).toBe(false);
  });

  it("标签与可见范围原样提交", () => {
    expect(buildFieldPatch(draft({ tags: ["a", "b"] }), "tags")).toEqual({
      ok: true,
      payload: { tags: ["a", "b"] },
    });
    expect(buildFieldPatch(draft({ visibility: "team" }), "visibility")).toEqual({
      ok: true,
      payload: { visibility: "team" },
    });
  });
});

describe("isFieldDirty", () => {
  it("没动 → false（不发请求）", () => {
    const d = doc();
    expect(isFieldDirty(d, draftFrom(d), "title")).toBe(false);
    expect(isFieldDirty(d, draftFrom(d), "doi")).toBe(false);
    expect(isFieldDirty(d, draftFrom(d), "tags")).toBe(false);
  });

  it("作者只是分隔符写法不同 → 不算改动", () => {
    // "张三,李四" 与 "张三, 李四" 是同一个作者列表；按原串比会白发一次 PATCH
    const d = doc();
    const draftWithTightComma = { ...draftFrom(d), authors: "张三,李四" };
    expect(isFieldDirty(d, draftWithTightComma, "authors")).toBe(false);
  });

  it("标签顺序不同 → 不算改动", () => {
    const d = doc({ tags: ["激光", "增材制造"] });
    const reordered = { ...draftFrom(d), tags: ["增材制造", "激光"] };
    expect(isFieldDirty(d, reordered, "tags")).toBe(false);
  });

  it("真的改了 → true", () => {
    const d = doc();
    expect(isFieldDirty(d, { ...draftFrom(d), title: "另一篇" }, "title")).toBe(true);
    expect(isFieldDirty(d, { ...draftFrom(d), year: "2023" }, "year")).toBe(true);
    expect(isFieldDirty(d, { ...draftFrom(d), doi: "" }, "doi")).toBe(true);
  });

  it("文献为 null 时永远 false（面板没打开）", () => {
    expect(isFieldDirty(null, draft(), "title")).toBe(false);
  });
});

describe("normalized", () => {
  it("null 文献两侧都空，不抛错", () => {
    expect(normalized(null, draft(), "title")).toEqual({ saved: "", current: "" });
  });

  it("年份把 number 与 string 拉到同一形态", () => {
    const d = doc({ year: 2024 });
    expect(normalized(d, { ...draftFrom(d), year: "2024" }, "year")).toEqual({
      saved: "2024",
      current: "2024",
    });
  });
});
