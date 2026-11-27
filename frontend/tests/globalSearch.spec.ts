/**
 * 全局搜索面板的纯逻辑（C1）。
 *
 * 这些用例的重心是三个"错了不会报错、只会让面板不能用"的地方：
 * ① 中文输入法（回车是选词不是跳转）；② 请求乱序；③ 键盘导航边界。
 * 另外还有一处安全相关：高亮必须是**切片段**而不是拼 HTML（标题是用户数据）。
 */
import { describe, expect, it } from "vitest";

import type { GlobalSearchHit } from "@/types/api";
import {
  emptyHint,
  flatten,
  groupHits,
  isComposing,
  isStale,
  moveIndex,
  noResultHint,
  shouldSearch,
  splitHighlight,
  truncationHint,
} from "@/utils/globalSearch";

function hit(overrides: Partial<GlobalSearchHit> = {}): GlobalSearchHit {
  return {
    kind: "document",
    id: "d1",
    title: "激光熔覆工艺参数优化",
    subtitle: "2024 · Materials & Design",
    status: null,
    route: "/library",
    tier: 2,
    ...overrides,
  };
}

describe("splitHighlight 高亮切片", () => {
  it("命中在开头：切成「命中 + 剩余」", () => {
    expect(splitHighlight("激光熔覆工艺", "激光")).toEqual([
      { text: "激光", hit: true },
      { text: "熔覆工艺", hit: false },
    ]);
  });

  it("命中在中间：三段", () => {
    expect(splitHighlight("选区激光熔化", "激光")).toEqual([
      { text: "选区", hit: false },
      { text: "激光", hit: true },
      { text: "熔化", hit: false },
    ]);
  });

  it("多处命中：每处都切出来", () => {
    const parts = splitHighlight("激光与激光", "激光");
    expect(parts.filter((p) => p.hit)).toHaveLength(2);
    expect(parts.map((p) => p.text).join("")).toBe("激光与激光");
  });

  it("大小写不敏感，但保留原文大小写（不能把 LPBF 显示成 lpbf）", () => {
    const parts = splitHighlight("LPBF 成形件", "lpbf");
    expect(parts[0]).toEqual({ text: "LPBF", hit: true });
    expect(parts.map((p) => p.text).join("")).toBe("LPBF 成形件");
  });

  it("没命中时整段返回，不丢字", () => {
    expect(splitHighlight("完全无关", "激光")).toEqual([{ text: "完全无关", hit: false }]);
  });

  it("空查询返回整段（不然面板一打开标题就没了）", () => {
    expect(splitHighlight("激光熔覆", "")).toEqual([{ text: "激光熔覆", hit: false }]);
  });

  it("空标题返回空数组", () => {
    expect(splitHighlight("", "激光")).toEqual([]);
  });

  it("切片拼回去必须等于原标题 —— 高亮不能改用户的数据", () => {
    const titles = ["激光熔覆工艺参数优化", "LPBF 成形件", "选区激光熔化", "a激光b激光c"];
    for (const title of titles) {
      const joined = splitHighlight(title, "激光").map((p) => p.text).join("");
      expect(joined).toBe(title);
    }
  });

  it("标题里带尖括号也不会被当成 HTML —— 这是用切片而不是 v-html 的理由", () => {
    const parts = splitHighlight("<script>alert(1)</script>", "script");
    // 结果只是纯文本片段，不含任何标签语义
    expect(parts.every((p) => typeof p.text === "string")).toBe(true);
    expect(parts.map((p) => p.text).join("")).toBe("<script>alert(1)</script>");
  });
});

describe("groupHits 分组", () => {
  const labels = { document: "文献", idea: "IDR", paper: "论文草稿" };

  it("按 kind 分组，保持后端给的顺序", () => {
    const groups = groupHits(
      [hit({ kind: "document" }), hit({ kind: "idea" }), hit({ kind: "document", id: "d2" })],
      labels,
      "激光",
    );
    expect(groups.map((g) => g.kind)).toEqual(["document", "idea"]);
    expect(groups[0]?.rows).toHaveLength(2);
  });

  it("用后端给的 labels，缺映射时退回 kind 原文（一眼看出漏了）", () => {
    const groups = groupHits([hit({ kind: "brand_new" })], labels, "激光");
    expect(groups[0]?.label).toBe("brand_new");
  });

  it("每行都预算好高亮片段（模板不该做字符串切分）", () => {
    const groups = groupHits([hit()], labels, "激光");
    expect(groups[0]?.rows[0]?.parts[0]).toEqual({ text: "激光", hit: true });
  });

  it("空结果返回空数组", () => {
    expect(groupHits([], labels, "激光")).toEqual([]);
  });
});

describe("flatten 拍平", () => {
  it("视觉分组、操作一条线", () => {
    const groups = groupHits(
      [hit({ id: "a" }), hit({ id: "b", kind: "idea" }), hit({ id: "c" })],
      { document: "文献", idea: "IDR" },
      "激光",
    );
    expect(flatten(groups).map((row) => row.id)).toEqual(["a", "c", "b"]);
  });
});

describe("moveIndex 键盘导航", () => {
  it("向下加一、向上减一", () => {
    expect(moveIndex(0, 1, 3)).toBe(1);
    expect(moveIndex(2, -1, 3)).toBe(1);
  });

  it("到底再按向下回绕到 0（停住会让用户以为键盘失灵）", () => {
    expect(moveIndex(2, 1, 3)).toBe(0);
  });

  it("在第一条按向上回绕到最后", () => {
    expect(moveIndex(0, -1, 3)).toBe(2);
  });

  it("当前无选中（-1）时：向下选第一条、向上选最后一条", () => {
    expect(moveIndex(-1, 1, 5)).toBe(0);
    expect(moveIndex(-1, -1, 5)).toBe(4);
  });

  it("没有结果时返回 -1（不能返回 0，否则会去访问不存在的项）", () => {
    expect(moveIndex(-1, 1, 0)).toBe(-1);
    expect(moveIndex(0, 1, 0)).toBe(-1);
  });

  it("只有一条时上下都停在它上面", () => {
    expect(moveIndex(0, 1, 1)).toBe(0);
    expect(moveIndex(0, -1, 1)).toBe(0);
  });
});

describe("isComposing 中文输入法", () => {
  it("组合中返回 true —— 回车是选词，不是跳转", () => {
    const event = { isComposing: true, keyCode: 13 } as KeyboardEvent;
    expect(isComposing(event, false)).toBe(true);
  });

  it("自身标志为 true 时也拦（Safari 的 compositionend 与 keydown 顺序不同）", () => {
    const event = { isComposing: false, keyCode: 13 } as KeyboardEvent;
    expect(isComposing(event, true)).toBe(true);
  });

  it("keyCode 229 是部分浏览器在组合态给的哨兵值", () => {
    const event = { isComposing: false, keyCode: 229 } as KeyboardEvent;
    expect(isComposing(event, false)).toBe(true);
  });

  it("普通按键不拦（否则回车永远跳不了）", () => {
    const event = { isComposing: false, keyCode: 13 } as KeyboardEvent;
    expect(isComposing(event, false)).toBe(false);
  });
});

describe("shouldSearch 该不该发请求", () => {
  it("达到最小长度才搜", () => {
    expect(shouldSearch("激光", 2)).toBe(true);
    expect(shouldSearch("激", 2)).toBe(false);
  });

  it("空白不算长度（纯空格不该触发全库扫描）", () => {
    expect(shouldSearch("   ", 2)).toBe(false);
  });

  it("首尾空白不参与计数", () => {
    expect(shouldSearch("  激光  ", 2)).toBe(true);
  });

  it("minLength 传 0 也不会变成什么都搜（下限锁在 1）", () => {
    expect(shouldSearch("", 0)).toBe(false);
    expect(shouldSearch("a", 0)).toBe(true);
  });
});

describe("isStale 丢弃过期响应", () => {
  it("响应 query 与当前输入不一致 → 过期", () => {
    expect(isStale("激", "激光")).toBe(true);
  });

  it("一致 → 不过期", () => {
    expect(isStale("激光", "激光")).toBe(false);
  });

  it("当前输入带空格时也判为一致（后端是 strip 过的值）", () => {
    expect(isStale("激光", "  激光  ")).toBe(false);
  });
});

describe("提示文案", () => {
  it("空输入时说清能搜什么，而不是「请输入关键词」", () => {
    expect(emptyHint(2)).toContain("2");
    expect(emptyHint(2)).toContain("文献");
  });

  it("没结果时把「没找到」与「搜错地方」分开", () => {
    const text = noResultHint("激光");
    expect(text).toContain("激光");
    expect(text).toContain("只匹配标题");
  });

  it("截断提示说清上限", () => {
    expect(truncationHint()).toContain("5");
  });
});
