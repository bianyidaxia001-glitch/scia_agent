/**
 * 摘录/笔记的缓存层 + 后端持久化（2026-12-02 重写）。
 *
 * ## 这一版测什么（和上一版的区别）
 *
 * 上一版测的是 localStorage 读写：数据损坏不崩、上限拒绝、去重。
 * 改造后**持久化归后端**，本地只剩内存缓存，所以那些用例大多失去意义
 * （没有 JSON 可损坏、没有配额可爆）。
 *
 * 现在最容易静默出错的是三类，全部钉在这里：
 *
 * 1. **乐观更新必须能回滚** —— 界面先变、请求后发，失败不回滚就会出现
 *    「界面有、库里没有」，用户下次进来发现摘录消失
 * 2. **非摘录的行不能混进摘录列表** —— 后端的问答沉淀笔记 `paragraph_index`
 *    为空，混进来会变成一条没有锚点的摘录
 * 3. **旧 localStorage 迁移是尽力而为** —— 推失败的条目要留在本地等下次重试，
 *    不能静默丢掉（那正是这次改造要解决的"摘录会丢"问题）
 *
 * 依赖 `@/api/notes` 的地方一律 mock：这里测的是缓存与状态机，
 * 不是 HTTP 客户端（那个由后端测试与 E2E 覆盖）。
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

/** mock 必须先于被测模块的 import 生效 —— vi.mock 自身会被提升，函数用变量持有。 */
const mockList = vi.fn();
const mockCreate = vi.fn();
const mockUpdate = vi.fn();
const mockDelete = vi.fn();
const mockFromMessage = vi.fn();
const mockListAll = vi.fn();

vi.mock("@/api/notes", () => ({
  apiListNotes: (...args: unknown[]) => mockList(...args),
  apiCreateNote: (...args: unknown[]) => mockCreate(...args),
  apiUpdateNote: (...args: unknown[]) => mockUpdate(...args),
  apiDeleteNote: (...args: unknown[]) => mockDelete(...args),
  // B4-18：问答沉淀走这条，不补 mock 会让 addQaNote 拿到 undefined
  apiCreateNoteFromMessage: (...args: unknown[]) => mockFromMessage(...args),
  apiListAllNotes: (...args: unknown[]) => mockListAll(...args),
}));

/** ElMessage 在 jsdom 里没有真实挂载，报迁移结果时会调用它 */
vi.mock("element-plus", () => ({
  ElMessage: { success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() },
}));

import type { ApiNote } from "@/api/notes";
import {
  addNote,
  addQaNote,
  contextAround,
  countNotedDocs,
  countNotes,
  ensureAllLoaded,
  ensureLoaded,
  hasSameExcerpt,
  listNotes,
  listNotesByDoc,
  migrateLegacyNotes,
  removeNote,
  resetCacheForTest,
  subscribeNotes,
  updateNoteComment,
} from "@/utils/notes";

const LEGACY_KEY = "scia_doc_notes_v1";
const MIGRATED_KEY = "scia_doc_notes_migrated_v1";

const baseInput = {
  documentId: "doc-1",
  documentTitle: "激光选区熔化工艺参数优化",
  paragraphIndex: 3,
  quote: "扫描速度超过 800 mm/s 时出现球化。",
};

/** 造一条后端返回的形状。默认是「摘录」。 */
function apiNote(over: Partial<ApiNote> = {}): ApiNote {
  return {
    id: "note-1",
    document_id: "doc-1",
    title: "激光选区熔化工艺参数优化 · 扫描速度超过",
    content: "扫描速度超过 800 mm/s 时出现球化。",
    citations: [],
    qa_session_id: null,
    qa_message_id: null,
    paragraph_index: 3,
    page: null,
    anchor_before: "在激光熔覆过程中，",
    anchor_after: "这与既有研究一致。",
    comment: null,
    created_at: "2026-12-02T10:00:00Z",
    updated_at: "2026-12-02T10:00:00Z",
    ...over,
  };
}

beforeEach(() => {
  resetCacheForTest();
  mockList.mockReset();
  mockCreate.mockReset();
  mockUpdate.mockReset();
  mockDelete.mockReset();
  mockFromMessage.mockReset();
  mockListAll.mockReset();
  window.localStorage.clear();
});

describe("读取（同步，读缓存）", () => {
  it("没加载过时返回空数组，不返回 null", () => {
    expect(listNotes()).toEqual([]);
    expect(countNotes()).toBe(0);
  });

  it("ensureLoaded 拉一次后能同步读到", async () => {
    mockList.mockResolvedValue([apiNote()]);

    await ensureLoaded("doc-1", "激光选区熔化工艺参数优化");

    expect(mockList).toHaveBeenCalledWith("doc-1");
    expect(listNotes()).toHaveLength(1);
    expect(countNotes()).toBe(1);
  });

  it("同一篇重复 ensureLoaded 只发一次请求", async () => {
    mockList.mockResolvedValue([apiNote()]);

    await ensureLoaded("doc-1");
    await ensureLoaded("doc-1");
    await ensureLoaded("doc-1");

    expect(mockList).toHaveBeenCalledTimes(1);
  });

  it("并发调用共享同一次请求", async () => {
    mockList.mockResolvedValue([apiNote()]);

    await Promise.all([ensureLoaded("doc-1"), ensureLoaded("doc-1"), ensureLoaded("doc-1")]);

    expect(mockList).toHaveBeenCalledTimes(1);
  });

  it("拉取失败时当空处理，不抛给调用方", async () => {
    mockList.mockRejectedValue(new Error("network down"));

    await expect(ensureLoaded("doc-1")).resolves.toBeUndefined();
    expect(listNotes()).toEqual([]);
  });

  it("问答沉淀的笔记**也进**列表，且标成 `kind: qa`（B4-18 改）", async () => {
    /* 旧行为是丢弃（`toDocNote` 返回 null），注释说「显示在痕迹条的另一个 tab」——
       而那个 tab 从来不存在。后果：`from-message` 返回 201，用户回头在
       「我的痕迹」里一条都找不到。现在收进来，靠 `kind` 区分显示。 */
    mockList.mockResolvedValue([
      apiNote({ id: "excerpt", paragraph_index: 3 }),
      apiNote({
        id: "qa-note",
        paragraph_index: null,
        page: null,
        content: "助手回答的一段结论",
        qa_session_id: "sess-1",
        qa_message_id: "msg-1",
      }),
    ]);

    await ensureLoaded("doc-1");

    const rows = listNotes();
    expect(rows).toHaveLength(2);
    const qaNote = rows.find((n) => n.id === "qa-note");
    expect(qaNote?.kind).toBe("qa");
    expect(qaNote?.qaSessionId).toBe("sess-1");
    expect(qaNote?.qaMessageId).toBe("msg-1");
    expect(rows.find((n) => n.id === "excerpt")?.kind).toBe("excerpt");
  });

  it("全部笔记按创建时间倒序", async () => {
    mockList.mockResolvedValue([
      apiNote({ id: "old", created_at: "2026-12-01T10:00:00Z" }),
      apiNote({ id: "new", created_at: "2026-12-02T10:00:00Z" }),
    ]);

    await ensureLoaded("doc-1");

    expect(listNotes().map((n) => n.id)).toEqual(["new", "old"]);
  });

  it("按文献取时按段落序号升序（跟正文顺序一致）", async () => {
    mockList.mockResolvedValue([
      apiNote({ id: "p9", paragraph_index: 9 }),
      apiNote({ id: "p2", paragraph_index: 2 }),
      apiNote({ id: "p5", paragraph_index: 5 }),
    ]);

    await ensureLoaded("doc-1");

    expect(listNotesByDoc("doc-1").map((n) => n.paragraphIndex)).toEqual([2, 5, 9]);
  });

  it("统计有笔记的文献篇数，同一篇多条只算一次", async () => {
    mockList.mockResolvedValue([apiNote({ id: "a" }), apiNote({ id: "b" })]);
    await ensureLoaded("doc-1");

    mockList.mockResolvedValue([apiNote({ id: "c", document_id: "doc-2" })]);
    await ensureLoaded("doc-2");

    expect(countNotes()).toBe(3);
    expect(countNotedDocs()).toBe(2);
  });
});

describe("新增", () => {
  it("空摘录被拒，且不发请求", async () => {
    const result = await addNote({ ...baseInput, quote: "   " });

    expect(result.ok).toBe(false);
    expect(mockCreate).not.toHaveBeenCalled();
  });

  it("超过 2000 字的摘录被拒 —— 摘录太长就变成复制全文", async () => {
    const result = await addNote({ ...baseInput, quote: "字".repeat(2001) });

    expect(result.ok).toBe(false);
    if (!result.ok) {
      // 提示里报的是实际字数（2001），不是上限 —— 用户看到"我选了多长"才改得动
      expect(result.reason).toContain("2001");
      expect(result.reason).toContain("太长");
    }
    expect(mockCreate).not.toHaveBeenCalled();
  });

  it("刚好 2000 字可以存", async () => {
    mockCreate.mockResolvedValue(apiNote());

    const result = await addNote({ ...baseInput, quote: "字".repeat(2000) });
    expect(result.ok).toBe(true);
  });

  it("成功后写进缓存，且锚点只留 16 字", async () => {
    mockCreate.mockResolvedValue(apiNote());

    const result = await addNote({
      ...baseInput,
      before: "一二三四五六七八九十".repeat(5),
      after: "一二三四五六七八九十".repeat(5),
    });

    expect(result.ok).toBe(true);
    expect(mockCreate).toHaveBeenCalledTimes(1);
    const [, payload] = mockCreate.mock.calls[0] as [string, Record<string, unknown>];
    expect(String(payload.anchor_before).length).toBe(16);
    expect(String(payload.anchor_after).length).toBe(16);
    expect(listNotes()).toHaveLength(1);
  });

  it("请求失败时返回原因，且不污染缓存", async () => {
    mockCreate.mockRejectedValue(new Error("文献已被删除"));

    const result = await addNote(baseInput);

    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.reason).toBe("文献已被删除");
    }
    // 关键：失败不能留下一条「界面有、库里没有」的幽灵记录
    expect(listNotes()).toEqual([]);
  });

  it("新增会通知订阅者", async () => {
    mockCreate.mockResolvedValue(apiNote());
    const listener = vi.fn();
    const off = subscribeNotes(listener);

    await addNote(baseInput);

    expect(listener).toHaveBeenCalled();
    off();
  });

  it("取消订阅后不再通知", async () => {
    mockCreate.mockResolvedValue(apiNote());
    const listener = vi.fn();
    const off = subscribeNotes(listener);
    off();

    await addNote(baseInput);

    expect(listener).not.toHaveBeenCalled();
  });

  it("某个订阅者抛错不影响其他订阅者", async () => {
    mockCreate.mockResolvedValue(apiNote());
    const boom = vi.fn(() => {
      throw new Error("listener boom");
    });
    const ok = vi.fn();
    const offBoom = subscribeNotes(boom);
    const offOk = subscribeNotes(ok);

    await addNote(baseInput);

    expect(ok).toHaveBeenCalled();
    offBoom();
    offOk();
  });
});

describe("去重", () => {
  beforeEach(async () => {
    mockList.mockResolvedValue([apiNote({ paragraph_index: 3, content: "同一句话" })]);
    await ensureLoaded("doc-1");
  });

  it("同段同内容算重复", () => {
    expect(hasSameExcerpt("doc-1", { paragraphIndex: 3 }, "同一句话")).toBe(true);
  });

  it("同段不同内容不算重复", () => {
    expect(hasSameExcerpt("doc-1", { paragraphIndex: 3 }, "另一句话")).toBe(false);
  });

  it("不同段同样内容不算重复", () => {
    expect(hasSameExcerpt("doc-1", { paragraphIndex: 9 }, "同一句话")).toBe(false);
  });

  it("比较时忽略首尾空白", () => {
    expect(hasSameExcerpt("doc-1", { paragraphIndex: 3 }, "  同一句话  ")).toBe(true);
  });

  it("**第 3 页与第 3 段不算同一处**（B3-18）", () => {
    // 只比数值不比种类的话，PDF 里摘过第 3 页的一句，再去逐段对照摘第 3 段
    // 同一句话会被判成「已经存过了」并静默不存
    expect(hasSameExcerpt("doc-1", { page: 3 }, "同一句话")).toBe(false);
  });
});

/**
 * PDF 摘录（B3-18）。
 *
 * ## 守什么
 *
 * PDF 原文模式下摘录只有页码、没有段落号。这一层有三处会静默丢数据：
 * 1. `toDocNote` 只认段落号 → PDF 摘录整条不显示（用户看到「已存为摘录」却找不到）；
 * 2. `addNote` 把 `page` 忘了传 → 后端存成问答沉淀，同样不显示；
 * 3. 列表排序把 `paragraphIndex` 当数字算 → `null` 参与减法得 NaN，顺序乱掉。
 */
describe("PDF 摘录", () => {
  it("只有页码的摘录也进摘录列表", async () => {
    mockList.mockResolvedValue([
      apiNote({ id: "pdf-1", paragraph_index: null, page: 7, content: "PDF 里的一句话" }),
    ]);
    await ensureLoaded("doc-1");

    const listed = listNotesByDoc("doc-1");
    expect(listed).toHaveLength(1);
    expect(listed[0].page).toBe(7);
    expect(listed[0].paragraphIndex).toBeNull();
  });

  it("段落号与页码都没有 → 是问答沉淀，**排在有位置的摘录之后**（B4-18）", async () => {
    mockList.mockResolvedValue([
      apiNote({
        id: "qa-new",
        paragraph_index: null,
        page: null,
        content: "助手回答",
        created_at: "2026-12-05T10:00:00Z",
      }),
      apiNote({ id: "p1", paragraph_index: 1 }),
      apiNote({ id: "pdf-9", paragraph_index: null, page: 9 }),
    ]);
    await ensureLoaded("doc-1");

    // 顺序：段落摘录 → 页码摘录 → 问答沉淀
    expect(listNotesByDoc("doc-1").map((n) => n.id)).toEqual(["p1", "pdf-9", "qa-new"]);
  });

  it("多条问答沉淀之间按创建时间**倒序**（新的在前）", async () => {
    mockList.mockResolvedValue([
      apiNote({
        id: "qa-old",
        paragraph_index: null,
        page: null,
        created_at: "2026-12-01T10:00:00Z",
      }),
      apiNote({
        id: "qa-new",
        paragraph_index: null,
        page: null,
        created_at: "2026-12-05T10:00:00Z",
      }),
    ]);
    await ensureLoaded("doc-1");

    // 旧版把「无段落号」一律归到页码档，value 取 0 → 问答沉淀反而排在最前面
    expect(listNotesByDoc("doc-1").map((n) => n.id)).toEqual(["qa-new", "qa-old"]);
  });

  it("新增 PDF 摘录时传 page，不传 paragraph_index", async () => {
    mockCreate.mockResolvedValue(
      apiNote({ id: "pdf-2", paragraph_index: null, page: 5, content: "选中的那句" }),
    );

    const result = await addNote({
      documentId: "doc-1",
      documentTitle: "某篇",
      page: 5,
      quote: "选中的那句",
    });

    expect(result.ok).toBe(true);
    const [, payload] = mockCreate.mock.calls[0] as [string, Record<string, unknown>];
    expect(payload.page).toBe(5);
    // 值必须是 `undefined` 而不是 `null`：axios 走 JSON.stringify，
    // `{a: undefined}` 序列化成 `{}`，而 `{a: null}` 会是 `{"a":null}` ——
    // 后端按「有没有这个键」判 422，传 null 等于"我给了段落号但没填"
    expect(payload.paragraph_index).toBeUndefined();
    expect(JSON.parse(JSON.stringify(payload))).not.toHaveProperty("paragraph_index");
  });

  it("段落号与页码同时给 → 本地拦下，不发请求", async () => {
    const result = await addNote({
      documentId: "doc-1",
      documentTitle: "某篇",
      paragraphIndex: 3,
      page: 5,
      quote: "一句话",
    });

    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.reason).toContain("只能给一个");
    }
    expect(mockCreate).not.toHaveBeenCalled();
  });

  it("混排顺序：段落摘录在前（按段号），PDF 摘录在后（按页号）", async () => {
    mockList.mockResolvedValue([
      apiNote({ id: "p7", paragraph_index: null, page: 7, content: "第七页" }),
      apiNote({ id: "s5", paragraph_index: 5, content: "第五段" }),
      apiNote({ id: "p2", paragraph_index: null, page: 2, content: "第二页" }),
      apiNote({ id: "s1", paragraph_index: 1, content: "第一段" }),
    ]);
    await ensureLoaded("doc-1");

    // 「第 3 段」与「第 3 页」是两个地方，不能按数值混排在一起
    expect(listNotesByDoc("doc-1").map((n) => n.id)).toEqual(["s1", "s5", "p2", "p7"]);
  });
});

describe("改批注", () => {
  beforeEach(async () => {
    mockList.mockResolvedValue([apiNote({ id: "n1" })]);
    await ensureLoaded("doc-1");
  });

  it("成功后缓存同步更新", async () => {
    mockUpdate.mockResolvedValue(apiNote({ id: "n1", comment: "新批注" }));

    const ok = await updateNoteComment("n1", "新批注");

    expect(ok).toBe(true);
    expect(listNotes()[0]?.comment).toBe("新批注");
  });

  it("改不存在的 id 返回 false，不发请求", async () => {
    expect(await updateNoteComment("nope", "x")).toBe(false);
    expect(mockUpdate).not.toHaveBeenCalled();
  });

  it("请求失败要回滚批注 —— 否则界面显示已保存、实际没写进库", async () => {
    mockUpdate.mockRejectedValue(new Error("boom"));

    const ok = await updateNoteComment("n1", "改了但没存上");

    expect(ok).toBe(false);
    expect(listNotes()[0]?.comment).toBe("");
  });
});

describe("删除", () => {
  beforeEach(async () => {
    mockList.mockResolvedValue([apiNote({ id: "n1" })]);
    await ensureLoaded("doc-1");
  });

  it("成功后从缓存移除", async () => {
    mockDelete.mockResolvedValue(undefined);

    expect(await removeNote("n1")).toBe(true);
    expect(listNotes()).toEqual([]);
  });

  it("删不存在的 id 返回 false，不发请求", async () => {
    expect(await removeNote("nope")).toBe(false);
    expect(mockDelete).not.toHaveBeenCalled();
  });

  it("请求失败要把它放回缓存 —— 否则用户以为删了，刷新又出现", async () => {
    mockDelete.mockRejectedValue(new Error("boom"));

    expect(await removeNote("n1")).toBe(false);
    expect(listNotes()).toHaveLength(1);
    expect(listNotes()[0]?.id).toBe("n1");
  });
});

describe("旧 localStorage 迁移", () => {
  function legacyRow(over: Record<string, unknown> = {}): Record<string, unknown> {
    return {
      id: "legacy-1",
      documentId: "doc-1",
      documentTitle: "老文献",
      paragraphIndex: 5,
      quote: "旧版存下的一句原文",
      before: "前文",
      after: "后文",
      comment: "旧批注",
      createdAt: "2026-11-20T10:00:00Z",
      updatedAt: "2026-11-20T10:00:00Z",
      ...over,
    };
  }

  it("没有旧数据时直接标记完成", async () => {
    const result = await migrateLegacyNotes();

    expect(result).toEqual({ migrated: 0, failed: 0 });
    expect(window.localStorage.getItem(MIGRATED_KEY)).toBe("1");
  });

  it("把旧数据逐条推到后端，推完清本地", async () => {
    window.localStorage.setItem(
      LEGACY_KEY,
      JSON.stringify([legacyRow(), legacyRow({ id: "legacy-2" })]),
    );
    mockCreate.mockResolvedValue(apiNote());

    const result = await migrateLegacyNotes();

    expect(result.migrated).toBe(2);
    expect(result.failed).toBe(0);
    expect(mockCreate).toHaveBeenCalledTimes(2);
    expect(window.localStorage.getItem(LEGACY_KEY)).toBeNull();
    expect(window.localStorage.getItem(MIGRATED_KEY)).toBe("1");
  });

  it("已有迁移标记时不再重复推", async () => {
    window.localStorage.setItem(MIGRATED_KEY, "1");
    window.localStorage.setItem(LEGACY_KEY, JSON.stringify([legacyRow()]));

    const result = await migrateLegacyNotes();

    expect(result.migrated).toBe(0);
    expect(mockCreate).not.toHaveBeenCalled();
  });

  it("推失败的条目留在本地，下次启动还能重试", async () => {
    window.localStorage.setItem(
      LEGACY_KEY,
      JSON.stringify([legacyRow({ id: "ok-1" }), legacyRow({ id: "bad-1" })]),
    );
    mockCreate.mockResolvedValueOnce(apiNote()).mockRejectedValueOnce(new Error("文献已删"));

    const result = await migrateLegacyNotes();

    expect(result).toEqual({ migrated: 1, failed: 1 });
    // 只留失败的那条
    const left = JSON.parse(window.localStorage.getItem(LEGACY_KEY) ?? "[]") as { id: string }[];
    expect(left.map((r) => r.id)).toEqual(["bad-1"]);
    // 有失败就不写标记，下次启动继续重试
    expect(window.localStorage.getItem(MIGRATED_KEY)).toBeNull();
  });

  it("本地数据是坏 JSON 时放弃并标记，不每次启动都白跑", async () => {
    window.localStorage.setItem(LEGACY_KEY, "{not json");

    const result = await migrateLegacyNotes();

    expect(result).toEqual({ migrated: 0, failed: 0 });
    expect(window.localStorage.getItem(MIGRATED_KEY)).toBe("1");
  });

  it("缺字段的旧记录直接跳过，不当成失败", async () => {
    window.localStorage.setItem(
      LEGACY_KEY,
      JSON.stringify([legacyRow(), { id: "broken" }, null, 42]),
    );
    mockCreate.mockResolvedValue(apiNote());

    const result = await migrateLegacyNotes();

    expect(result).toEqual({ migrated: 1, failed: 0 });
  });
});

describe("contextAround（纯函数）", () => {
  it("取选区前后各 16 字", () => {
    const paragraph = "A".repeat(20) + "TARGET" + "B".repeat(20);
    const { before, after } = contextAround(paragraph, 20, 26);

    expect(before).toBe("A".repeat(16));
    expect(after).toBe("B".repeat(16));
  });

  it("选区在开头时 before 为空，不越界", () => {
    const { before, after } = contextAround("TARGET" + "B".repeat(20), 0, 6);

    expect(before).toBe("");
    expect(after).toBe("B".repeat(16));
  });

  it("选区在结尾时 after 为空，不越界", () => {
    const paragraph = "A".repeat(20) + "TARGET";
    const { before, after } = contextAround(paragraph, 20, 26);

    expect(before).toBe("A".repeat(16));
    expect(after).toBe("");
  });
});


describe("问答沉淀（B4-18）", () => {
  it("addQaNote 调 from-message 并写进缓存", async () => {
    mockFromMessage.mockResolvedValue(
      apiNote({
        id: "qa-1",
        paragraph_index: null,
        page: null,
        content: "助手回答全文",
        qa_session_id: "sess-9",
        qa_message_id: "msg-9",
      }),
    );

    const result = await addQaNote({
      documentId: "doc-1",
      documentTitle: "激光选区熔化",
      messageId: "msg-9",
    });

    expect(mockFromMessage).toHaveBeenCalledWith("msg-9", "doc-1", undefined);
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.note.kind).toBe("qa");
      expect(result.note.qaMessageId).toBe("msg-9");
    }
    expect(listNotes()).toHaveLength(1);
  });

  it("写进缓存后订阅者被通知（痕迹条数字要跟着变）", async () => {
    const listener = vi.fn();
    const unsubscribe = subscribeNotes(listener);
    mockFromMessage.mockResolvedValue(
      apiNote({ id: "qa-2", paragraph_index: null, page: null }),
    );

    await addQaNote({ documentId: "doc-1", documentTitle: "x", messageId: "m" });

    expect(listener).toHaveBeenCalled();
    unsubscribe();
  });

  it("失败时回 reason 而不抛（调用方要的是提示文案）", async () => {
    mockFromMessage.mockRejectedValue(new Error("这篇文献不存在"));

    const result = await addQaNote({
      documentId: "doc-x",
      documentTitle: "别人的文献",
      messageId: "m",
    });

    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.reason).toContain("这篇文献不存在");
    }
    expect(listNotes()).toEqual([]);
  });

  it("同一篇重复存不拦（用户可能想改标题再存一条）", async () => {
    mockFromMessage.mockImplementation(async () => apiNote({ id: `qa-${Math.random()}`, paragraph_index: null, page: null }));

    await addQaNote({ documentId: "doc-1", documentTitle: "x", messageId: "m" });
    await addQaNote({ documentId: "doc-1", documentTitle: "x", messageId: "m" });

    expect(listNotes()).toHaveLength(2);
  });
});


describe("全局加载（B4-18：无指定文献的痕迹条）", () => {
  it("一次拉全部，按文献拆回缓存，并带出文献标题", async () => {
    mockListAll.mockResolvedValue([
      { ...apiNote({ id: "n1", document_id: "doc-1", paragraph_index: null, page: null }), document_title: "文献甲" },
      { ...apiNote({ id: "n2", document_id: "doc-2", paragraph_index: 2 }), document_title: "文献乙" },
    ]);

    await ensureAllLoaded();

    expect(countNotes()).toBe(2);
    expect(countNotedDocs()).toBe(2);
    // 标题来自全局接口，不是从「文献名 · 首句」反推的
    const doc2 = listNotesByDoc("doc-2");
    expect(doc2[0].documentTitle).toBe("文献乙");
  });

  it("拉过之后不再重复请求（幂等）", async () => {
    mockListAll.mockResolvedValue([]);
    await ensureAllLoaded();
    await ensureAllLoaded();
    await ensureAllLoaded();
    expect(mockListAll).toHaveBeenCalledTimes(1);
  });

  it("并发调用共享同一次请求", async () => {
    mockListAll.mockResolvedValue([]);
    await Promise.all([ensureAllLoaded(), ensureAllLoaded(), ensureAllLoaded()]);
    expect(mockListAll).toHaveBeenCalledTimes(1);
  });

  it("失败不抛，且下次还能重试（不把 allLoaded 置真）", async () => {
    mockListAll.mockRejectedValueOnce(new Error("network"));
    await expect(ensureAllLoaded()).resolves.toBeUndefined();
    expect(countNotes()).toBe(0);

    mockListAll.mockResolvedValue([{ ...apiNote(), document_title: "文献甲" }]);
    await ensureAllLoaded();
    expect(countNotes()).toBe(1);
  });

  it("全局加载过的篇目，再按篇加载不重复请求", async () => {
    mockListAll.mockResolvedValue([{ ...apiNote(), document_title: "文献甲" }]);
    await ensureAllLoaded();

    await ensureLoaded("doc-1");

    // 全局接口已覆盖 doc-1，按篇那次应当被 loaded 挡住
    expect(mockList).not.toHaveBeenCalled();
  });
});
