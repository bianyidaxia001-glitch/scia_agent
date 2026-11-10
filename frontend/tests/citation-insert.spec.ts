import { describe, expect, it } from "vitest";

import { insertAtSelection, summarizeRenumber } from "@/utils/citation";
import type { CitationRenumberResult } from "@/types/research";

/**
 * 光标插入与重编号回执（C04）。
 *
 * 为什么只测纯函数、不测 DOM：`PaperView` 那段「读 textarea → 插 token → 还原光标」
 * 依赖 `el-input` 的 autosize（jsdom 里 `offsetHeight` 恒为 0），测出来是假绿。
 * 真正容易出错的是**光标算术**，把它拆出来就能钉死边界：
 * 插在开头、插在中间、替换选区、旧光标超出新文本长度。
 */

describe("insertAtSelection", () => {
  it("在中间插入，光标落在标记之后", () => {
    // 「熔池温度显著升高。」共 9 字：下标 6 落在「显」之后、示之前
    const r = insertAtSelection("熔池温度显著升高。", 6, 6, "[1]");
    expect(r.text).toBe("熔池温度显著[1]升高。");
    expect(r.caret).toBe(9);
  });

  it("在开头插入", () => {
    // start=end=0 是合法选区，不能被当成「没有选区」而追加到末尾
    const r = insertAtSelection("已有正文", 0, 0, "[3]");
    expect(r.text).toBe("[3]已有正文");
    expect(r.caret).toBe(3);
  });

  it("在末尾插入", () => {
    const r = insertAtSelection("已有正文", 4, 4, "[2]");
    expect(r.text).toBe("已有正文[2]");
    expect(r.caret).toBe(7);
  });

  it("有选区时整段替换，不是插在选区前面", () => {
    const r = insertAtSelection("前面[9]后面", 2, 5, "[1]");
    expect(r.text).toBe("前面[1]后面");
    expect(r.caret).toBe(5);
  });

  it("空文本插入", () => {
    const r = insertAtSelection("", 0, 0, "[1]");
    expect(r.text).toBe("[1]");
    expect(r.caret).toBe(3);
  });

  it("光标越界时钳到末尾，不抛错", () => {
    // 切章后 savedSelection 还是旧章的值，就会走到这条
    const r = insertAtSelection("短文本", 999, 1000, "[1]");
    expect(r.text).toBe("短文本[1]");
    expect(r.caret).toBe(6);
  });

  it("end 小于 start 时按 start 处理，不产生乱序切片", () => {
    const r = insertAtSelection("abcdef", 4, 1, "[1]");
    expect(r.text).toBe("abcd[1]ef");
    expect(r.caret).toBe(7);
  });

  it("负下标钳到 0", () => {
    const r = insertAtSelection("abcdef", -3, -1, "[1]");
    expect(r.text).toBe("[1]abcdef");
    expect(r.caret).toBe(3);
  });
});

describe("summarizeRenumber", () => {
  const base: CitationRenumberResult = {
    citations: 3,
    changed_sections: [],
    orphans: [],
    warnings: [],
    draft: null as never,
  };

  it("只有基本数量时只报这一句", () => {
    expect(summarizeRenumber(base)).toBe("已按正文出现顺序重排 3 条引用");
  });

  it("改写了章节时带上章节数", () => {
    const r = summarizeRenumber({ ...base, changed_sections: ["a", "b"] });
    expect(r).toContain("改写了 2 个章节");
  });

  it("有未引用文献时说明留在池末尾", () => {
    const r = summarizeRenumber({
      ...base,
      orphans: [{ document_id: "doc1", index: 1 }],
    });
    expect(r).toContain("1 篇文献尚未在正文中引用，已留在引用池末尾");
  });

  it("后端 warnings 原样拼上，不吞掉", () => {
    const r = summarizeRenumber({ ...base, warnings: ["第 3 章有失效标记 [7]"] });
    expect(r).toContain("第 3 章有失效标记 [7]");
  });

  it("多个部分用中文分号连接", () => {
    const r = summarizeRenumber({
      ...base,
      changed_sections: ["a"],
      orphans: [
        { document_id: "x", index: 1 },
        { document_id: "y", index: 2 },
      ],
      warnings: ["注意"],
    });
    expect(r.split("；")).toHaveLength(4);
  });
});
