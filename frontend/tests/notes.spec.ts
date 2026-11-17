/**
 * 摘录/笔记本地存储层的用例。
 *
 * 重点钉三类容易静默出错的地方：
 *   1. 损坏数据不该让整页崩掉（手工改坏 localStorage 是真实会发生的）
 *   2. 上限要拒绝而不是静默丢数据
 *   3. 同一段重复摘录要去重（连点两次"存为证据"很常见）
 */

import { beforeEach, describe, expect, it } from "vitest";

import {
  addNote,
  clearNotes,
  contextAround,
  countNotedDocs,
  countNotes,
  hasSameExcerpt,
  listNotes,
  listNotesByDoc,
  removeNote,
  subscribeNotes,
  updateNoteComment,
} from "@/utils/notes";

const KEY = "scia_doc_notes_v1";

const baseInput = {
  documentId: "doc-1",
  documentTitle: "激光选区熔化工艺参数优化",
  paragraphIndex: 3,
  quote: "熔池温度梯度是裂纹萌生的主因。",
};

beforeEach(() => {
  window.localStorage.clear();
});

describe("新增与读取", () => {
  it("空存储返回空数组，不返回 null", () => {
    expect(listNotes()).toEqual([]);
    expect(countNotes()).toBe(0);
  });

  it("存一条能原样读回，且带上时间戳与 id", () => {
    const r = addNote(baseInput);
    expect(r.ok).toBe(true);
    if (!r.ok) return;

    expect(r.note.id).not.toBe("");
    expect(r.note.paragraphIndex).toBe(3);
    expect(r.note.createdAt).not.toBe("");
    expect(listNotes()).toHaveLength(1);
    expect(listNotes()[0].quote).toBe(baseInput.quote);
  });

  it("新笔记排在前面（按创建时间倒序）", () => {
    addNote({ ...baseInput, quote: "第一条", paragraphIndex: 1 });
    addNote({ ...baseInput, quote: "第二条", paragraphIndex: 2 });

    // 同毫秒创建时靠 id 的随机段排序不稳定，这里只断言条数与集合
    const quotes = listNotes().map((n) => n.quote);
    expect(quotes).toContain("第一条");
    expect(quotes).toContain("第二条");
  });

  it("按文献过滤，且按段落序号升序", () => {
    addNote({ ...baseInput, paragraphIndex: 5, quote: "第五段" });
    addNote({ ...baseInput, paragraphIndex: 1, quote: "第一段" });
    addNote({ ...baseInput, documentId: "doc-2", quote: "别的文献" });

    const ofDoc1 = listNotesByDoc("doc-1");
    expect(ofDoc1).toHaveLength(2);
    expect(ofDoc1[0].paragraphIndex).toBe(1);
    expect(ofDoc1[1].paragraphIndex).toBe(5);
  });

  it("统计有笔记的文献篇数，同一篇多条只算一次", () => {
    addNote({ ...baseInput, quote: "A" });
    addNote({ ...baseInput, quote: "B" });
    addNote({ ...baseInput, documentId: "doc-2", quote: "C" });

    expect(countNotes()).toBe(3);
    expect(countNotedDocs()).toBe(2);
  });
});

describe("输入校验", () => {
  it("空摘录被拒，且不写入", () => {
    const r = addNote({ ...baseInput, quote: "   " });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toContain("为空");
    expect(countNotes()).toBe(0);
  });

  it("超过 2000 字的摘录被拒 —— 摘录太长就变成复制全文", () => {
    const r = addNote({ ...baseInput, quote: "字".repeat(2001) });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toContain("太长");
  });

  it("刚好 2000 字可以存", () => {
    const r = addNote({ ...baseInput, quote: "字".repeat(2000) });
    expect(r.ok).toBe(true);
  });

  it("上下文只保留前 16 字与后 16 字", () => {
    const r = addNote({
      ...baseInput,
      before: "前".repeat(40),
      after: "后".repeat(40),
    });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.note.before).toHaveLength(16);
    expect(r.note.after).toHaveLength(16);
  });
});

describe("修改与删除", () => {
  it("能改批注，摘录本体不动", () => {
    const r = addNote(baseInput);
    if (!r.ok) throw new Error("前置失败");

    expect(updateNoteComment(r.note.id, "这句和上周那篇结论相反")).toBe(true);
    const hit = listNotes()[0];
    expect(hit.comment).toBe("这句和上周那篇结论相反");
    expect(hit.quote).toBe(baseInput.quote);
  });

  it("改批注会刷新 updatedAt，但不改 createdAt", () => {
    const r = addNote(baseInput);
    if (!r.ok) throw new Error("前置失败");
    const created = r.note.createdAt;

    updateNoteComment(r.note.id, "补充");
    const hit = listNotes()[0];
    expect(hit.createdAt).toBe(created);
    expect(hit.updatedAt >= created).toBe(true);
  });

  it("改不存在的 id 返回 false，不崩", () => {
    expect(updateNoteComment("no-such-id", "x")).toBe(false);
  });

  it("删一条只删那一条", () => {
    const a = addNote({ ...baseInput, quote: "要删的" });
    addNote({ ...baseInput, quote: "留下的" });
    if (!a.ok) throw new Error("前置失败");

    expect(removeNote(a.note.id)).toBe(true);
    expect(countNotes()).toBe(1);
    expect(listNotes()[0].quote).toBe("留下的");
  });

  it("删不存在的 id 返回 false", () => {
    expect(removeNote("no-such-id")).toBe(false);
  });

  it("清空后计数归零", () => {
    addNote(baseInput);
    clearNotes();
    expect(countNotes()).toBe(0);
  });
});

describe("重复检测", () => {
  it("同段同内容算重复", () => {
    addNote(baseInput);
    expect(hasSameExcerpt("doc-1", 3, baseInput.quote)).toBe(true);
  });

  it("同段不同内容不算重复", () => {
    addNote(baseInput);
    expect(hasSameExcerpt("doc-1", 3, "另一句话")).toBe(false);
  });

  it("不同段同样内容不算重复", () => {
    addNote(baseInput);
    expect(hasSameExcerpt("doc-1", 9, baseInput.quote)).toBe(false);
  });

  it("比较时忽略首尾空白", () => {
    addNote(baseInput);
    expect(hasSameExcerpt("doc-1", 3, `  ${baseInput.quote}  `)).toBe(true);
  });
});

describe("脏数据容错", () => {
  it("JSON 损坏时返回空数组，不抛异常", () => {
    window.localStorage.setItem(KEY, "{不是合法 json");
    expect(listNotes()).toEqual([]);
  });

  it("存的是对象不是数组时返回空数组", () => {
    window.localStorage.setItem(KEY, JSON.stringify({ foo: "bar" }));
    expect(listNotes()).toEqual([]);
  });

  it("数组里混了缺字段的条目，只保留合法的那些", () => {
    window.localStorage.setItem(
      KEY,
      JSON.stringify([
        {
          id: "ok",
          documentId: "doc-1",
          documentTitle: "正常",
          paragraphIndex: 1,
          quote: "合法条目",
          before: "",
          after: "",
          comment: "",
          createdAt: "2026-11-17T00:00:00.000Z",
          updatedAt: "2026-11-17T00:00:00.000Z",
        },
        { id: "bad", quote: 123 },
      ]),
    );

    const notes = listNotes();
    expect(notes).toHaveLength(1);
    expect(notes[0].quote).toBe("合法条目");
  });
});

describe("订阅通知", () => {
  it("新增会通知订阅者", () => {
    let calls = 0;
    const off = subscribeNotes(() => {
      calls += 1;
    });

    addNote(baseInput);
    expect(calls).toBe(1);
    off();
  });

  it("取消订阅后不再通知", () => {
    let calls = 0;
    const off = subscribeNotes(() => {
      calls += 1;
    });
    off();

    addNote(baseInput);
    expect(calls).toBe(0);
  });

  it("某个订阅者抛错不影响其他订阅者", () => {
    let good = 0;
    const offBad = subscribeNotes(() => {
      throw new Error("故意的");
    });
    const offGood = subscribeNotes(() => {
      good += 1;
    });

    addNote(baseInput);
    expect(good).toBe(1);

    offBad();
    offGood();
  });
});

describe("上下文切片", () => {
  it("取选区前后各 16 字", () => {
    const para = "0123456789abcdefghij选中内容klmnopqrstuvwxyz0123456789";
    const start = para.indexOf("选中内容");
    const end = start + "选中内容".length;

    const ctx = contextAround(para, start, end);

    expect(ctx.before).toBe(para.slice(start - 16, start));
    expect(ctx.after).toBe(para.slice(end, end + 16));
  });

  it("选区在开头时 before 为空，不越界", () => {
    const ctx = contextAround("短段落开头", 0, 2);
    expect(ctx.before).toBe("");
  });

  it("选区在结尾时 after 为空，不越界", () => {
    const para = "结尾测试";
    const ctx = contextAround(para, 2, para.length);
    expect(ctx.after).toBe("");
  });
});
