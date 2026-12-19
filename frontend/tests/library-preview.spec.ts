/**
 * 空格快速预览（C2）的键盘判定。
 *
 * ## 为什么这些判断值得单测
 *
 * 三种错法都不报错，只有真按才发现：
 *
 * 1. **在搜索框里按空格被吃掉** —— 用户打「增材 制造」变成「增材制造」，
 *    搜出来的结果变了而他不一定察觉。
 * 2. **浮层开着时按 Esc 关不掉**（或者反过来，没开时误关别的抽屉）。
 * 3. **用 `event.code === "Space"` 判** —— 那是 code，`key` 是 `" "`。
 *    混用的结果是「按空格永远没反应」，且没有任何报错。
 */

import { describe, expect, it } from "vitest";

import {
  focusedRowIdFrom,
  isTextEntry,
  judgeKey,
  ROW_ID_ATTR,
} from "@/utils/libraryPreview";

/** 造一个「输入框」元素。 */
function input(tag = "INPUT"): Element {
  return document.createElement(tag);
}

/** 造一个「表格行」。 */
function row(id: string): HTMLElement {
  const tr = document.createElement("tr");
  tr.setAttribute(ROW_ID_ATTR, id);
  return tr;
}

describe("isTextEntry", () => {
  it("input / textarea / select 都算输入", () => {
    expect(isTextEntry(input("INPUT"))).toBe(true);
    expect(isTextEntry(input("TEXTAREA"))).toBe(true);
    expect(isTextEntry(input("SELECT"))).toBe(true);
  });

  it("普通 div 不算", () => {
    expect(isTextEntry(input("DIV"))).toBe(false);
  });

  it("contenteditable 算（富文本编辑器就是个 div）", () => {
    const div = document.createElement("div");
    div.contentEditable = "true";
    // jsdom 里 isContentEditable 由 contentEditable 派生，部分实现不支持，兜一层
    Object.defineProperty(div, "isContentEditable", { value: true, configurable: true });
    expect(isTextEntry(div)).toBe(true);
  });

  it("null 不算", () => {
    expect(isTextEntry(null)).toBe(false);
  });
});

describe("judgeKey · 空格", () => {
  it("焦点在行上、浮层没开 → 预览", () => {
    const el = row("d1");
    expect(judgeKey(" ", el, false, "d1")).toEqual({ kind: "preview", rowId: "d1" });
  });

  it("【关键】焦点在搜索框里 → 不拦（否则打不了字）", () => {
    const result = judgeKey(" ", input("INPUT"), false, null);
    expect(result.kind).toBe("none");
  });

  it("焦点在搜索框里、且浮层开着 → 仍然不拦", () => {
    // 用户在浮层里编辑？此时 Esc 才是关浮层，空格必须能输入
    expect(judgeKey(" ", input("INPUT"), true, "d1").kind).toBe("none");
  });

  it("焦点不在行上 → 不拦（空格要能滚动页面）", () => {
    const result = judgeKey(" ", document.body, false, null);
    expect(result.kind).toBe("none");
    if (result.kind === "none") {
      expect(result.why).toContain("焦点不在行");
    }
  });

  it("浮层已开 → 不再开一层", () => {
    const result = judgeKey(" ", row("d1"), true, "d1");
    expect(result.kind).toBe("none");
    if (result.kind === "none") {
      expect(result.why).toContain("浮层已开");
    }
  });

  it('用 "Space" 判不出来（必须用 " "）', () => {
    /* 这条是防「有人把 key 改成 code」——写成 `"Space"` 会永远不命中，
       而且没有任何报错。所以这里显式断言它**不是** preview。 */
    expect(judgeKey("Space", row("d1"), false, "d1").kind).toBe("none");
  });
});

describe("judgeKey · Esc", () => {
  it("浮层开着 → 关闭", () => {
    expect(judgeKey("Escape", document.body, true, null)).toEqual({
      kind: "close-preview",
    });
  });

  it("浮层没开 → 不拦（可能是别的抽屉在用）", () => {
    const result = judgeKey("Escape", document.body, false, null);
    expect(result.kind).toBe("none");
    if (result.kind === "none") {
      expect(result.why).toContain("没有浮层");
    }
  });

  it("【关键】输入框里的 Esc 不关浮层", () => {
    /* 用户在搜索框里按 Esc 通常是想放弃输入。若同时关掉背后那个浮层，
       他刚看的那篇文献就没了 —— 而他没想关它。 */
    expect(judgeKey("Escape", input("INPUT"), true, "d1").kind).toBe("none");
  });
});

describe("judgeKey · 其它键", () => {
  it("字母键一律放行", () => {
    expect(judgeKey("a", row("d1"), false, "d1").kind).toBe("none");
  });
});

/* ---- M1-4（2026-12-19）：行键盘 ---- */
describe("judgeKey · 行键盘", () => {
  it("★ 焦点在行上按 Enter → 打开阅读", () => {
    expect(judgeKey("Enter", row("d1"), false, "d1")).toEqual({
      kind: "open-reader",
      rowId: "d1",
    });
  });

  it("焦点不在行上按 Enter → 放行", () => {
    expect(judgeKey("Enter", document.body, false, null).kind).toBe("none");
  });

  it("输入框里的 Enter 不拦（要能提交/换行）", () => {
    expect(judgeKey("Enter", input("INPUT"), false, "d1").kind).toBe("none");
  });

  it("行上按 Delete → 删除这一行", () => {
    expect(judgeKey("Delete", row("d2"), false, "d2")).toEqual({
      kind: "delete-row",
      rowId: "d2",
    });
  });

  it("焦点不在行上按 Delete → 放行", () => {
    expect(judgeKey("Delete", document.body, false, null).kind).toBe("none");
  });

  it("↑ / ↓ 在行上 → 换选中行（delta ±1）", () => {
    expect(judgeKey("ArrowDown", row("d1"), false, "d1")).toEqual({ kind: "move-row", delta: 1 });
    expect(judgeKey("ArrowUp", row("d1"), false, "d1")).toEqual({ kind: "move-row", delta: -1 });
  });

  it("焦点不在行上时 ↑↓ 不拦（要能滚页面）", () => {
    expect(judgeKey("ArrowDown", document.body, false, null).kind).toBe("none");
  });

  it("浮层开着时 Enter 不触发打开（先看摘要）", () => {
    // 浮层开着且焦点仍在行上：回车不该把用户正在看的摘要冲掉
    expect(judgeKey("Enter", row("d1"), true, "d1").kind).toBe("none");
  });

  it("★ Esc：没浮层但有选中 → 清选中", () => {
    expect(judgeKey("Escape", document.body, false, null, true)).toEqual({
      kind: "clear-selection",
    });
  });

  it("Esc 优先级：浮层开着先关浮层（即使有选中）", () => {
    expect(judgeKey("Escape", document.body, true, null, true)).toEqual({
      kind: "close-preview",
    });
  });
});

describe("focusedRowIdFrom", () => {
  it("从行内的子元素往上找到行", () => {
    const tr = row("d9");
    const span = document.createElement("span");
    tr.appendChild(span);
    document.body.appendChild(tr);
    expect(focusedRowIdFrom(span)).toBe("d9");
    tr.remove();
  });

  it("行自己 → 自己的 id", () => {
    const tr = row("d8");
    expect(focusedRowIdFrom(tr)).toBe("d8");
  });

  it("不在行里 → null", () => {
    expect(focusedRowIdFrom(document.body)).toBeNull();
    expect(focusedRowIdFrom(null)).toBeNull();
  });

  it("行没有 id 属性 → null（不是空串）", () => {
    const tr = document.createElement("tr");
    expect(focusedRowIdFrom(tr)).toBeNull();
  });
});
