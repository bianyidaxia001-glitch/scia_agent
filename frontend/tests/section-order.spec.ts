/**
 * 章节重排的纯逻辑单测（B2）。
 *
 * 重点不在 happy path，在四个边界：
 * 拖到自己身上（不该发请求）、拖过参考文献（要夹住）、
 * 越界索引（不能崩）、上下半区判定（手感）。
 */

import { describe, expect, it } from "vitest";

import { insertIndexFromPointer, moveSection } from "@/utils/sectionOrder";

const IDS = ["a", "b", "c", "d", "refs"];

describe("moveSection", () => {
  it("把第 3 项拖到第 1 位", () => {
    // fromIndex=2 (c)，插入位 0
    expect(moveSection(IDS, 2, 0).ids).toEqual(["c", "a", "b", "d", "refs"]);
  });

  it("拖到末尾（参考文献之前）", () => {
    const out = moveSection(IDS, 0, 5, "refs");
    // 插入位 5 被夹到 4，再左移一格 → 落在 d 后面
    expect(out.ids).toEqual(["b", "c", "d", "a", "refs"]);
  });

  it("原样放回不标记为变化（否则会白发一次请求，还会多一条审计）", () => {
    const same = moveSection(IDS, 1, 1);
    expect(same.changed).toBe(false);
    expect(same.ids).toEqual(IDS);

    // 插到自己后面一位（下半区）也是原地不动
    const alsoSame = moveSection(IDS, 1, 2);
    expect(alsoSame.changed).toBe(false);
    expect(alsoSame.ids).toEqual(IDS);
  });

  it("参考文献自己不能被拖", () => {
    const out = moveSection(IDS, 4, 0, "refs");
    expect(out.changed).toBe(false);
    expect(out.ids).toEqual(IDS);
  });

  it("插入位不能越过参考文献（夹到它前面）", () => {
    const out = moveSection(IDS, 0, 5, "refs");
    expect(out.ids[out.ids.length - 1]).toBe("refs");
    expect(out.changed).toBe(true);
  });

  it("索引越界不崩，返回原顺序", () => {
    expect(moveSection(IDS, -1, 0).changed).toBe(false);
    expect(moveSection(IDS, 9, 0).changed).toBe(false);
    expect(moveSection(IDS, 0, 99).ids[0]).toBe("b");
  });

  it("不改原数组（调用方可能还持有旧引用做回滚）", () => {
    const original = [...IDS];
    moveSection(original, 0, 3);
    expect(original).toEqual(IDS);
  });

  it("没有锁定时可以拖到最末", () => {
    const out = moveSection(["a", "b", "c"], 0, 3);
    expect(out.ids).toEqual(["b", "c", "a"]);
  });
});

describe("insertIndexFromPointer", () => {
  it("上半区插入到本行之前", () => {
    expect(insertIndexFromPointer(2, 105, 100, 40)).toBe(2);
  });

  it("下半区插入到本行之后", () => {
    expect(insertIndexFromPointer(2, 130, 100, 40)).toBe(3);
  });

  it("行高为 0 时退化成「本行之前」，不产生 NaN", () => {
    expect(insertIndexFromPointer(3, 0, 0, 0)).toBe(3);
  });

  it("恰好在中线算上半区（避免边界抖动）", () => {
    expect(insertIndexFromPointer(1, 120, 100, 40)).toBe(1);
  });
});
