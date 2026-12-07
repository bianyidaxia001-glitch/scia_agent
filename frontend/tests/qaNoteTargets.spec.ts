/**
 * 「存为笔记」的可选文献（B4-18）。
 *
 * 这个判据有三个静默的错法（都不报错、只是行为不对），所以单独测：
 *
 * 1. 放进附件 / 网页引用 → 请求一个不存在的 document_id，后端 404，
 *    用户看到「保存失败」却猜不到是「这段引用不是文献」；
 * 2. 不按 document_id 去重 → 同一篇引了 3 个片段，弹窗里三个同名条目；
 * 3. 不判空 document_id → 请求体里是空串，422。
 */
import { describe, expect, it } from "vitest";

import type { QACitation } from "@/types/api";
import { qaNoteTargetsOf } from "@/utils/qaNoteTargets";

function cite(over: Partial<QACitation> = {}): QACitation {
  return {
    key: "K1",
    origin: "library",
    chunk_id: "chunk-1",
    document_id: "doc-1",
    document_title: "激光选区熔化工艺参数优化",
    attachment_id: null,
    attachment_name: null,
    authors: [],
    year: null,
    venue: null,
    url: null,
    doi: null,
    source: null,
    chunk_index: 0,
    char_start: null,
    char_end: null,
    snippet: null,
    ...over,
  };
}

describe("qaNoteTargetsOf", () => {
  it("文献库引用可以存", () => {
    const targets = qaNoteTargetsOf([cite()]);
    expect(targets).toEqual([
      { documentId: "doc-1", title: "激光选区熔化工艺参数优化" },
    ]);
  });

  it("附件引用排除（它不是文献库条目，存了会 404）", () => {
    const targets = qaNoteTargetsOf([
      cite({ key: "K1" }),
      cite({
        key: "K2",
        origin: "attachment",
        document_id: null,
        attachment_id: "att-1",
        attachment_name: "本轮上传的 PDF",
      }),
    ]);
    expect(targets.map((t) => t.documentId)).toEqual(["doc-1"]);
  });

  it("网页引用排除（没有 document_id）", () => {
    const targets = qaNoteTargetsOf([
      cite({ key: "K1", origin: "web", document_id: null, url: "https://x.example" }),
    ]);
    expect(targets).toEqual([]);
  });

  it("同一篇引了多个片段只出一条（按 document_id 去重）", () => {
    const targets = qaNoteTargetsOf([
      cite({ key: "K1", chunk_id: "c-1", chunk_index: 1 }),
      cite({ key: "K2", chunk_id: "c-2", chunk_index: 5 }),
      cite({ key: "K3", chunk_id: "c-3", chunk_index: 9 }),
    ]);
    expect(targets).toHaveLength(1);
    expect(targets[0].documentId).toBe("doc-1");
  });

  it("顺序与引用首次出现一致（与正文角标顺序对得上）", () => {
    const targets = qaNoteTargetsOf([
      cite({ key: "K1", document_id: "doc-b", document_title: "乙" }),
      cite({ key: "K2", document_id: "doc-a", document_title: "甲" }),
      cite({ key: "K3", document_id: "doc-b", document_title: "乙" }),
    ]);
    expect(targets.map((t) => t.documentId)).toEqual(["doc-b", "doc-a"]);
  });

  it("document_id 是空串或全空白 → 排除（不是真 id）", () => {
    const targets = qaNoteTargetsOf([
      cite({ key: "K1", document_id: "" }),
      cite({ key: "K2", document_id: "   " }),
      cite({ key: "K3", document_id: "doc-ok" }),
    ]);
    expect(targets.map((t) => t.documentId)).toEqual(["doc-ok"]);
  });

  it("标题缺失时给「未命名文献」，不显示空白条目", () => {
    const targets = qaNoteTargetsOf([cite({ document_title: "" })]);
    expect(targets[0].title).toBe("未命名文献");
  });

  it("标题两端空白被裁掉", () => {
    const targets = qaNoteTargetsOf([cite({ document_title: "  熔池形貌  " })]);
    expect(targets[0].title).toBe("熔池形貌");
  });

  it("没有引用时返回空数组（调用方据此提示「存不成」）", () => {
    expect(qaNoteTargetsOf([])).toEqual([]);
  });
});
