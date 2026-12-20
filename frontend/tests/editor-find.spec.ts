/**
 * 编辑器查找的纯逻辑（W2-2）。
 *
 * 守四种「不报错但结果不对」：
 * 1. 跨文本节点（加粗边界）的命中被漏掉 → 显示无匹配；
 * 2. `aaaa` 找 `aa` 数出 3 处（重叠）；
 * 3. 大小写敏感 → 搜 `the` 找不到 `The`；
 * 4. 替换后总数变小，current 还挂在越界值上 → 「第 5 / 共 3 条」。
 */
import { describe, expect, it } from "vitest";

import {
  clampFindCurrent,
  findCountLabel,
  findMatchesInSegments,
  normalizeFindQuery,
  stepFindCurrent,
  type FindSegment,
} from "@/utils/editorFind";

/** 把一整段文字当作一个节点：pos 给一个起点，方便验证位置换算。 */
function one(text: string, pos = 1): FindSegment[] {
  return [{ text, pos }];
}

describe("findMatchesInSegments · 基本", () => {
  it("空查询 / 空段一律 0 处", () => {
    expect(findMatchesInSegments(one("abc"), "")).toEqual([]);
    expect(findMatchesInSegments(one("abc"), "  ")).toEqual([]);
    expect(findMatchesInSegments([], "a")).toEqual([]);
  });

  it("同一节点里多次出现、不重叠", () => {
    const hits = findMatchesInSegments(one("aaaa", 1), "aa");
    expect(hits).toEqual([
      { from: 1, to: 3 },
      { from: 3, to: 5 },
    ]);
  });

  it("★ 忽略大小写", () => {
    const hits = findMatchesInSegments(one("The book", 1), "the");
    expect(hits).toHaveLength(1);
    expect(hits[0]).toEqual({ from: 1, to: 4 });
    // 「theory」里也含 the —— 大小写无关是一回事，子串匹配是另一回事
    expect(findMatchesInSegments(one("The theory", 1), "the")).toHaveLength(2);
  });

  it("中文照常", () => {
    const hits = findMatchesInSegments(one("企业违规与企业治理", 10), "企业");
    expect(hits).toEqual([
      { from: 10, to: 12 },
      { from: 15, to: 17 },
    ]);
  });
});

describe("findMatchesInSegments · 跨节点", () => {
  it("★ 命中跨过加粗边界也能找到，位置映射回两个节点", () => {
    // 块内：「企业」（pos 1..3）+「违规行为」（pos 4..8，中间隔着标记边界）
    const segs: FindSegment[] = [
      { text: "企业", pos: 1 },
      { text: "违规行为", pos: 4 },
    ];
    const hits = findMatchesInSegments(segs, "企业违规");
    expect(hits).toEqual([{ from: 1, to: 6 }]);
  });

  it("命中起点在第二个节点里：from 取第二段的 pos + 偏移", () => {
    const segs: FindSegment[] = [
      { text: "本文考察", pos: 1 },
      { text: "企业合规", pos: 6 },
    ];
    const hits = findMatchesInSegments(segs, "合规");
    expect(hits).toEqual([{ from: 8, to: 10 }]);
  });

  it("命中在最后一个节点末尾收尾（to 是不含的右端）", () => {
    // b 在 2；c、d 在 4、5（3 被一个行内原子占了，比如引用标记）→ 右端 6
    const segs: FindSegment[] = [
      { text: "ab", pos: 1 },
      { text: "cd", pos: 4 },
    ];
    expect(findMatchesInSegments(segs, "bcd")).toEqual([{ from: 2, to: 6 }]);
  });
});

describe("clampFindCurrent", () => {
  it("无命中 → 0", () => {
    expect(clampFindCurrent(3, 0)).toBe(0);
  });

  it("范围内原样返回", () => {
    expect(clampFindCurrent(2, 5)).toBe(2);
  });

  it("★ 越界（替换后总数变小）→ 回 1", () => {
    expect(clampFindCurrent(5, 3)).toBe(1);
    expect(clampFindCurrent(0, 3)).toBe(1);
    expect(clampFindCurrent(Number.NaN, 3)).toBe(1);
  });
});

describe("stepFindCurrent", () => {
  it("下一处 / 上一处循环", () => {
    expect(stepFindCurrent(1, 3, 1)).toBe(2);
    expect(stepFindCurrent(3, 3, 1)).toBe(1);
    expect(stepFindCurrent(1, 3, -1)).toBe(3);
    expect(stepFindCurrent(2, 3, -1)).toBe(1);
  });

  it("无命中 → 0", () => {
    expect(stepFindCurrent(1, 0, 1)).toBe(0);
  });
});

describe("findCountLabel", () => {
  it("空词 → 输入要查的词", () => {
    expect(findCountLabel("", 0, 0)).toBe("输入要查的词");
  });

  it("无命中 → 无匹配", () => {
    expect(findCountLabel("zzz", 0, 0)).toBe("无匹配");
  });

  it("有命中 → 第 N / 共 M 条（越界夹回 1）", () => {
    expect(findCountLabel("企业", 2, 5)).toBe("第 2 / 共 5 条");
    expect(findCountLabel("企业", 9, 5)).toBe("第 1 / 共 5 条");
  });
});

describe("normalizeFindQuery", () => {
  it("只去首尾空白", () => {
    expect(normalizeFindQuery("  企业 违规 ")).toBe("企业 违规");
  });
});
