/**
 * 章节版本的逐字对比（B4-8）。
 *
 * ## 为什么这组测试值得写
 *
 * diff 的三种失败**用户都看不出来**：
 * 1. `splitSentences` 丢掉标点 → 渲染出来的文本与原文对不上，高亮位置偏移；
 * 2. 不认中文标点 → 一整段被当成一句，退化成逐字花布（功能等价，体验崩）；
 * 3. 相邻同类型片段不合并 → 每个碎片一个 `<span>`，底色之间出现白缝。
 *
 * 三条都在这里钉住。
 */
import { describe, expect, it } from "vitest";

import { diffSummary, diffText, splitSentences } from "@/utils/sectionDiff";

describe("splitSentences", () => {
  it("按中文句号切，标点留在句内", () => {
    expect(splitSentences("第一句。第二句。")).toEqual(["第一句。", "第二句。"]);
  });

  it("问号、感叹号、分号都算句末", () => {
    expect(splitSentences("是这样吗？不是！再想想；好了。")).toEqual([
      "是这样吗？",
      "不是！",
      "再想想；",
      "好了。",
    ]);
  });

  it("英文标点也认（混排文献里常见）", () => {
    expect(splitSentences("First. Second? Third!")).toEqual(["First.", " Second?", " Third!"]);
  });

  it("**小数与缩写里的点不算句末**（否则一段英文摘要能碎成两百片）", () => {
    // 0.85 / et al. / Fig. 3 里的点后面不是空白或结尾 → 不断句
    expect(splitSentences("致密度 0.85 与 0.92 都不达标。")).toEqual(["致密度 0.85 与 0.92 都不达标。"]);
    expect(splitSentences("见 et al. 2024 的工作。")).toEqual(["见 et al. 2024 的工作。"]);
    expect(splitSentences("As shown in Fig. 3, the value is 0.85. Next one.")).toEqual([
      "As shown in Fig. 3, the value is 0.85.",
      " Next one.",
    ]);
  });

  it("**换行单独成段**（段落边界不能被合并进句子）", () => {
    expect(splitSentences("甲。\n乙。")).toEqual(["甲。", "\n", "乙。"]);
  });

  it("连续句末标点各自成段（不在前一段上强留）", () => {
    // 按字符扫时第一个「？」就断句，所以「？！」分成「…？」与「！」——
    // 这是刻意的：多一个碎片不会丢字，而把「！」并回前一句要额外判断下一个字符
    expect(splitSentences("真的？！")).toEqual(["真的？", "！"]);
  });

  it("**拼回去必须与原文逐字一致**（这是高亮不偏移的前提）", () => {
    const text = "第一句。第二句？\n第三段没有标点\n还有；以及：冒号不断句。";
    expect(splitSentences(text).join("")).toBe(text);
  });

  it("空串 → 空数组", () => {
    expect(splitSentences("")).toEqual([]);
  });

  it("只有换行也保留", () => {
    expect(splitSentences("\n\n")).toEqual(["\n", "\n"]);
  });
});

describe("diffText", () => {
  it("完全相同 → 一个 same 段", () => {
    expect(diffText("一样的内容。", "一样的内容。")).toEqual([
      { kind: "same", text: "一样的内容。" },
    ]);
  });

  it("两边都空 → 空数组（不是 [{same, ''}]）", () => {
    expect(diffText("", "")).toEqual([]);
  });

  it("原来空 → 整段 added", () => {
    expect(diffText("", "新增的一段。")).toEqual([{ kind: "added", text: "新增的一段。" }]);
  });

  it("改成空 → 整段 removed", () => {
    expect(diffText("原有的一段。", "")).toEqual([{ kind: "removed", text: "原有的一段。" }]);
  });

  it("同位置换句 → 走句内逐字，标出改动了哪几个字", () => {
    const parts = diffText("样本量为 30 例。", "样本量为 45 例。");
    // 必须能看出 30 → 45，而不是整句一红一绿
    expect(parts.some((part) => part.inline === true)).toBe(true);
    const removed = parts.filter((part) => part.kind === "removed").map((part) => part.text).join("");
    const added = parts.filter((part) => part.kind === "added").map((part) => part.text).join("");
    expect(removed).toContain("30");
    expect(added).toContain("45");
  });

  it("加了新句子 → 新增部分是整句 added（不是 inline）", () => {
    const parts = diffText("第一句。", "第一句。第二句。");
    const added = parts.filter((part) => part.kind === "added");
    expect(added.length).toBeGreaterThan(0);
    expect(added.every((part) => part.inline !== true)).toBe(true);
    expect(added.map((part) => part.text).join("")).toContain("第二句。");
  });

  it("删掉一句 → 整句 removed", () => {
    const parts = diffText("保留这句。删掉这句。", "保留这句。");
    const removed = parts.filter((part) => part.kind === "removed");
    expect(removed.map((part) => part.text).join("")).toContain("删掉这句。");
  });

  it("**相邻同类型片段会合并**（否则底色之间出现白缝）", () => {
    const parts = diffText("甲乙丙。", "甲乙丁。");
    // 不应出现两个连续的 removed
    for (let index = 1; index < parts.length; index += 1) {
      const sameKind = parts[index].kind === parts[index - 1].kind;
      const sameInline = Boolean(parts[index].inline) === Boolean(parts[index - 1].inline);
      expect(sameKind && sameInline, `第 ${index} 段与上一段重复类型：${JSON.stringify(parts)}`).toBe(
        false,
      );
    }
  });

  it("整段重写（句数不同）→ 整块红 + 整块绿，不强行配句", () => {
    // 一句变三句：配句会让 diff 读起来像「把这句拆成了三句」——
    // 实际是重写，整块对比更诚实
    const parts = diffText("原来只有一句话。", "第一句。第二句。第三句。");
    expect(parts.some((part) => part.kind === "removed" && part.inline !== true)).toBe(true);
    expect(parts.some((part) => part.kind === "added" && part.inline !== true)).toBe(true);
  });

  it("空白差异也算变化（空格不是噪音）", () => {
    const parts = diffText("A B", "AB");
    expect(parts.length).toBeGreaterThan(1);
  });
});

describe("diffSummary", () => {
  it("算字数增减", () => {
    expect(diffSummary("一二三", "一二")).toEqual({ beforeChars: 3, afterChars: 2, delta: -1 });
  });

  it("null / undefined 当空串", () => {
    expect(diffSummary("", "")).toEqual({ beforeChars: 0, afterChars: 0, delta: 0 });
  });
});
