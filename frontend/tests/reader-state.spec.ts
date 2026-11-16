import { describe, expect, it } from "vitest";

import { ApiRequestError } from "@/api/http";
import {
  pickInitialDocument,
  pickInitialMode,
  readDocumentIdFromSearch,
  stateFromError,
} from "@/utils/reader-state";

/**
 * 阅读器状态判定（A02）。
 *
 * 钉住三件容易静默出错的事：
 * 1. `FILE_NOT_AVAILABLE`（没传过）与 `FILE_MISSING`（传过但丢了）必须区分；
 * 2. 默认打开的那篇要优先选**有原文**的，否则用户一进来看到空态会以为坏了；
 * 3. `?document=` 带了不存在的 id 时不能把 currentId 设成空，否则整页空白。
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

  it("指定了 id 且存在时，尊重指定（即使它没原文）", () => {
    expect(pickInitialDocument(docs, "a")).toBe("a");
  });

  it("指定的 id 不存在时忽略它，退回默认策略", () => {
    expect(pickInitialDocument(docs, "not-exist")).toBe("b");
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
    expect(pickInitialDocument([], "any")).toBe("");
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
