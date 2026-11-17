/**
 * 手改译文的存储层（3.2）。
 *
 * 守四条：
 * 1. 清空等于删除（否则会出现「既不算已译也不算未译」的中间态）；
 * 2. 人改的优先于机器译文，机器译文没了也要能顶上来；
 * 3. 段号只在一篇文献内有意义，不能串；
 * 4. 坏数据不能让翻译页打不开。
 */
import { beforeEach, describe, expect, it } from "vitest";

import {
  MAX_OVERRIDE,
  OVERRIDE_KEY,
  clearDocument,
  clearOverride,
  countOverrides,
  effectiveText,
  loadOverrides,
  setOverride,
} from "@/utils/translationOverride";

const DOC = "doc-1";

beforeEach(() => {
  window.localStorage.clear();
});

describe("setOverride / loadOverrides", () => {
  it("写入后能读回来", () => {
    expect(setOverride(DOC, 3, "  改过的译文  ")).toBe(true);

    expect(loadOverrides(DOC)).toEqual({ 3: "改过的译文" });
  });

  it("清空内容等于删除这一段的覆盖", () => {
    setOverride(DOC, 3, "改过的译文");
    setOverride(DOC, 3, "   ");

    expect(loadOverrides(DOC)).toEqual({});
    // 整篇空了就把 doc 这一层也删掉，不在存储里留空壳
    expect(window.localStorage.getItem(OVERRIDE_KEY)).toBe("{}");
  });

  it("clearOverride 与 setOverride 空串等价", () => {
    setOverride(DOC, 1, "A");
    clearOverride(DOC, 1);

    expect(loadOverrides(DOC)).toEqual({});
  });

  it("不同文献互不影响", () => {
    setOverride(DOC, 1, "A");
    setOverride("doc-2", 1, "B");

    expect(loadOverrides(DOC)).toEqual({ 1: "A" });
    expect(loadOverrides("doc-2")).toEqual({ 1: "B" });
  });

  it("countOverrides 只数有内容的段", () => {
    setOverride(DOC, 1, "A");
    setOverride(DOC, 2, "B");
    setOverride(DOC, 2, "");

    expect(countOverrides(DOC)).toBe(1);
  });

  it("超长内容按上限截断，不整段丢弃", () => {
    setOverride(DOC, 1, "字".repeat(MAX_OVERRIDE + 50));

    expect(loadOverrides(DOC)[1].length).toBe(MAX_OVERRIDE);
  });

  it("clearDocument 只清这篇", () => {
    setOverride(DOC, 1, "A");
    setOverride("doc-2", 1, "B");
    clearDocument(DOC);

    expect(loadOverrides(DOC)).toEqual({});
    expect(loadOverrides("doc-2")).toEqual({ 1: "B" });
  });

  it("空 documentId 不写入", () => {
    expect(setOverride("", 1, "A")).toBe(false);
    expect(loadOverrides("")).toEqual({});
  });

  it("坏 JSON 返回空对象，不抛异常", () => {
    window.localStorage.setItem(OVERRIDE_KEY, "{不是对象");
    expect(loadOverrides(DOC)).toEqual({});
  });

  it("非字符串 / 空白 / 非法段号被过滤", () => {
    window.localStorage.setItem(
      OVERRIDE_KEY,
      JSON.stringify({
        [DOC]: { "1": "好的", "2": "", "3": 123, "x": "段号不是数字", "-1": "负数" },
      }),
    );

    expect(loadOverrides(DOC)).toEqual({ 1: "好的" });
  });
});

describe("effectiveText", () => {
  it("人改的优先于机器译文", () => {
    expect(effectiveText({ 1: "我改的" }, 1, "机器翻的")).toBe("我改的");
  });

  it("没改过就用机器译文", () => {
    expect(effectiveText({}, 1, "机器翻的")).toBe("机器翻的");
  });

  it("机器译文没了，覆盖值仍然顶上来（刷新后靠这个）", () => {
    expect(effectiveText({ 1: "我改的" }, 1, undefined)).toBe("我改的");
  });

  it("两边都没有返回 undefined，而不是空串", () => {
    // 调用处要靠它区分「没翻」和「模型返回了空」
    expect(effectiveText({}, 1, undefined)).toBeUndefined();
    expect(effectiveText({}, 1, "")).toBe("");
  });

  it("空白覆盖值当没有", () => {
    expect(effectiveText({ 1: "   " }, 1, "机器翻的")).toBe("机器翻的");
  });
});
