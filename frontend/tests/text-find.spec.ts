/**
 * 正文查找（M1-6）的纯逻辑。
 *
 * 守三种「不报错但序号不对」：每条只数一次 / 跨段编号断 / 大小写敏感。
 */
import { describe, expect, it } from "vitest";

import {
  countPerSegment,
  firstHitNo,
  normalizeFindQuery,
  segmentOfHit,
  splitByQuery,
  totalMatches,
} from "@/utils/textFind";

describe("countPerSegment", () => {
  it("空查询一律 0", () => {
    expect(countPerSegment(["abc", "def"], "")).toEqual([0, 0]);
    expect(countPerSegment(["abc"], "   ")).toEqual([0]);
  });

  it("同一段里出现多次都算（不重叠）", () => {
    expect(countPerSegment(["aaaa"], "aa")).toEqual([2]);
    expect(countPerSegment(["the cat the dog the"], "the")).toEqual([3]);
  });

  it("★ 忽略大小写", () => {
    expect(countPerSegment(["The book", "THE end"], "the")).toEqual([1, 1]);
  });

  it("中文照常", () => {
    expect(countPerSegment(["企业违规与企业治理", "企业"], "企业")).toEqual([2, 1]);
  });
});

describe("totalMatches / firstHitNo", () => {
  const per = [2, 0, 1, 3];

  it("总数", () => {
    expect(totalMatches(per)).toBe(6);
  });

  it("★ 跨段编号连续（空段不占号）", () => {
    expect(firstHitNo(per, 0)).toBe(1);
    expect(firstHitNo(per, 1)).toBeNull();
    expect(firstHitNo(per, 2)).toBe(3);
    expect(firstHitNo(per, 3)).toBe(4);
  });
});

describe("splitByQuery", () => {
  it("切成交替片段，命中带全局号", () => {
    const parts = splitByQuery("a cat and a Cat", "cat", 5);
    expect(parts.map((p) => p.text)).toEqual(["a ", "cat", " and a ", "Cat", ""].slice(0, 4));
    expect(parts.filter((p) => p.hit).map((p) => p.no)).toEqual([5, 6]);
  });

  it("拼接回来与原文完全一致（不丢字）", () => {
    const text = "中文企业 企业 违规";
    const parts = splitByQuery(text, "企业", 1);
    expect(parts.map((p) => p.text).join("")).toBe(text);
  });

  it("没命中 → 原样一段", () => {
    expect(splitByQuery("hello", "zzz", 1)).toEqual([{ text: "hello", hit: false, no: null }]);
  });

  it("空查询 → 原样一段", () => {
    expect(splitByQuery("hello", "", 1)).toEqual([{ text: "hello", hit: false, no: null }]);
  });

  it("命中在开头 / 结尾都能切", () => {
    expect(splitByQuery("xxab", "xx", 1).filter((p) => p.hit).length).toBe(1);
    expect(splitByQuery("abxx", "xx", 1).filter((p) => p.hit).length).toBe(1);
  });
});

describe("segmentOfHit", () => {
  it("1 起编号 → 段下标", () => {
    const per = [2, 0, 1, 3];
    expect(segmentOfHit(per, 1)).toBe(0);
    expect(segmentOfHit(per, 2)).toBe(0);
    expect(segmentOfHit(per, 3)).toBe(2);
    expect(segmentOfHit(per, 4)).toBe(3);
    expect(segmentOfHit(per, 6)).toBe(3);
  });

  it("越界 / 非法返回 -1", () => {
    expect(segmentOfHit([1], 2)).toBe(-1);
    expect(segmentOfHit([1], 0)).toBe(-1);
  });
});

describe("normalizeFindQuery", () => {
  it("去首尾空白", () => {
    expect(normalizeFindQuery("  cat ")).toBe("cat");
  });
});
