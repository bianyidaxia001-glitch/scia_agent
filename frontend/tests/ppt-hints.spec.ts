/**
 * PPT 提示头的解析（B5-27 / A 类修复）。
 *
 * ## 为什么值得单测
 *
 * 后端把「有 2 张图没找到对应条目」「缺了模板的某节」放在 `X-Ppt-Hints` 头里
 * （响应体是二进制，塞不进 JSON）。这段解析错了只有两种表现：
 *
 * 1. **提示消失** —— 用户少挂了一张图却毫无察觉，以为导出正常；
 * 2. **提示乱码** —— 中文变成 `%E6%9C%89` 这种，等于没说。
 *
 * 两种都不抛异常、单测之外极难发现（要真去点一次导出、并且恰好有缺图）。
 */

import { describe, expect, it } from "vitest";

import { parsePptHints } from "@/api/achievements";

describe("parsePptHints", () => {
  it("解析 URL 编码的中文提示", () => {
    const header = encodeURIComponent("有 2 张图没找到对应的「图N」条目，已跳过");
    expect(parsePptHints({ "x-ppt-hints": header })).toEqual([
      "有 2 张图没找到对应的「图N」条目，已跳过",
    ]);
  });

  it("按 | 拆成多条并去掉空白", () => {
    const a = encodeURIComponent("提示一");
    const b = encodeURIComponent("提示二");
    expect(parsePptHints({ "x-ppt-hints": `${a} | ${b}` })).toEqual([
      "提示一",
      "提示二",
    ]);
  });

  it("没有这个头时返回空数组，不抛错", () => {
    expect(parsePptHints({})).toEqual([]);
    expect(parsePptHints({ "x-ppt-hints": "" })).toEqual([]);
    expect(parsePptHints({ "x-ppt-hints": "   " })).toEqual([]);
  });

  it("头不是字符串时返回空数组（axios 可能给数组）", () => {
    expect(parsePptHints({ "x-ppt-hints": ["a"] })).toEqual([]);
  });

  it("编码坏掉时原样返回，不静默丢弃", () => {
    // `%E6` 是不完整的多字节序列，decodeURIComponent 会抛 URIError。
    // **宁可显示一串怪字符，也不要让用户以为一切正常** —— 少挂一张图是事实，
    // 提示坏掉只是显示问题；吞掉提示就变成误导。
    expect(parsePptHints({ "x-ppt-hints": "%E6%ZZ" })).toEqual(["%E6%ZZ"]);
  });

  it("单条提示没有分隔符也正常", () => {
    expect(parsePptHints({ "x-ppt-hints": encodeURIComponent("只有一条") })).toEqual([
      "只有一条",
    ]);
  });
});
