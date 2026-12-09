import { describe, expect, it } from "vitest";

import { ApiRequestError } from "@/api/http";
import {
  pickInitialDocument,
  pickInitialMode,
  readDocumentIdFromSearch,
  resolveInitialSelection,
  shouldShowAbstractBlock,
  stateFromError,
} from "@/utils/reader-state";

/**
 * 阅读器状态判定（A02 / B3-17）。
 *
 * 钉住三件容易静默出错的事：
 * 1. `FILE_NOT_AVAILABLE`（没传过）与 `FILE_MISSING`（传过但丢了）必须区分；
 * 2. 默认打开的那篇要优先选**有原文**的，否则用户一进来看到空态会以为坏了；
 * 3. `?document=` 点了第 101 篇（不在首屏 100 篇里）时**不能悄悄换成别篇** ——
 *    那是「读的是别人的论文而界面完全正常」的静默错误。
 */

describe("stateFromError", () => {
  it("没挂原文 → no-fulltext（引导用户上传）", () => {
    const error = new ApiRequestError("该文献尚无原文文件", "FILE_NOT_AVAILABLE", 404);
    expect(stateFromError(error)).toBe("no-fulltext");
  });

  it("文件丢失 → file-missing（与没传过区分开）", () => {
    const error = new ApiRequestError("原文文件已丢失", "FILE_MISSING", 404);
    expect(stateFromError(error)).toBe("file-missing");
  });

  it("未知错误码退回 no-fulltext，保证页面上有上传入口", () => {
    const error = new ApiRequestError("服务异常", "HTTP_500", 500);
    expect(stateFromError(error)).toBe("no-fulltext");
  });

  it("非 ApiRequestError（网络中断等）也退回 no-fulltext", () => {
    expect(stateFromError(new Error("Network Error"))).toBe("no-fulltext");
    expect(stateFromError(undefined)).toBe("no-fulltext");
  });
});

describe("pickInitialDocument", () => {
  const docs = [
    { id: "a", file_name: null },
    { id: "b", file_name: "b.pdf" },
    { id: "c", file_name: "c.pdf" },
  ];

  it("优先选第一篇有原文的，而不是第一篇", () => {
    expect(pickInitialDocument(docs)).toBe("b");
  });

  it("全都没有原文时退回第一篇，让用户看到上传引导", () => {
    const onlyMeta = [
      { id: "x", file_name: null },
      { id: "y", file_name: null },
    ];
    expect(pickInitialDocument(onlyMeta)).toBe("x");
  });

  it("空列表返回空串", () => {
    expect(pickInitialDocument([])).toBe("");
  });
});

/**
 * 进入阅读器时的选择（B3-17）。
 *
 * ## 这条用例守的是什么
 *
 * 改之前：`?document=` 指的 id 不在列表里 → 静默返回「第一篇有原文的」。
 * 症状是点开第 150 篇、读到的是别人的论文，而标题栏、目录、按钮全都正常。
 * 用户不会怀疑系统，只会以为自己记错了文献。
 */
describe("resolveInitialSelection", () => {
  const docs = [
    { id: "a", file_name: null },
    { id: "b", file_name: "b.pdf" },
  ];

  it("没指定 id → 按默认策略挑第一篇有原文的，不需要额外请求", () => {
    expect(resolveInitialSelection(docs)).toEqual({ id: "b", needsFetch: false });
  });

  it("指定了且列表里有 → 用它（即使它没原文）", () => {
    expect(resolveInitialSelection(docs, "a")).toEqual({ id: "a", needsFetch: false });
  });

  it("**指定了但列表里没有 → 留空 + needsFetch，绝不回落到别篇**", () => {
    // 这是「第 101 篇不在这 100 篇里」的正常路径：调用方按 id 单独取
    expect(resolveInitialSelection(docs, "doc-101")).toEqual({ id: "", needsFetch: true });
  });

  it("列表为空但指定了 id → 仍然去取，列表空不代表那篇不存在", () => {
    // 空库不可能带 ?document=，但「搜索过滤后列表为空」是可能的
    expect(resolveInitialSelection([], "doc-101")).toEqual({ id: "", needsFetch: true });
  });

  it("列表为空且没指定 → 空 id，进「还没有文献」空态", () => {
    expect(resolveInitialSelection([])).toEqual({ id: "", needsFetch: false });
  });

  it("指定的那篇在列表里时不会被当成 needsFetch（重复取一次是多余请求）", () => {
    const selection = resolveInitialSelection(docs, "b");
    expect(selection.needsFetch).toBe(false);
  });
});

describe("readDocumentIdFromSearch", () => {
  it("能取出 document 参数", () => {
    expect(readDocumentIdFromSearch("?document=abc-123")).toBe("abc-123");
  });

  it("没有参数时返回空串", () => {
    expect(readDocumentIdFromSearch("")).toBe("");
    expect(readDocumentIdFromSearch("?foo=bar")).toBe("");
  });
});

/**
 * 初始阅读模式（H3）。
 *
 * 学长 11.13 两次点名对标「小绿鲸」，而小绿鲸的默认呈现就是「左原文右译文逐段对齐」。
 * 之前默认是 PDF 原文，逐段对照是第二个选项 —— 等于默认给用户的是「调了个翻译 API」。
 */
describe("pickInitialMode", () => {
  it("有原文 → 默认逐段对照（对标小绿鲸的呈现方式）", () => {
    expect(pickInitialMode(true)).toBe("segments");
  });

  it("没有原文 → 落到 PDF 模式，好给出上传原文的引导", () => {
    expect(pickInitialMode(false)).toBe("pdf");
  });
});


describe("shouldShowAbstractBlock", () => {
  it("有原文时显示顶部摘要", () => {
    // 有 PDF 的文献，段落里是正文，摘要不在其中 —— 必须单独给一块
    expect(shouldShowAbstractBlock("pdf", "这是一段摘要")).toBe(true);
  });

  it("没有原文时不显示", () => {
    // 后端会把摘要拼进段落，顶部再显示一遍就是同一段文字出现两次
    expect(shouldShowAbstractBlock("metadata", "这是一段摘要")).toBe(false);
  });

  it("摘要为空时不显示空标题", () => {
    expect(shouldShowAbstractBlock("pdf", "")).toBe(false);
    expect(shouldShowAbstractBlock("pdf", "   \n  ")).toBe(false);
  });

  it("source 未知时按「显示」处理", () => {
    // 只有明确是 metadata 才隐藏。将来后端加了新的 source 取值，
    // 宁可多显示一块摘要，也不要让用户完全看不到摘要。
    expect(shouldShowAbstractBlock("", "摘要")).toBe(true);
    expect(shouldShowAbstractBlock("other", "摘要")).toBe(true);
  });
});
