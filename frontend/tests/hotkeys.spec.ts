/**
 * 快捷键注册表（G2）的单测。
 *
 * 三条必须钉死的口径：
 * 1. 输入框里默认不触发（否则打字中途会保存半截内容）
 * 2. `Ctrl+K` 例外（命令面板的标准行为）
 * 3. modifier 精确匹配（`Ctrl+Shift+S` 不能触发 `Ctrl+S`）
 *
 * 全部用真实 `KeyboardEvent` 打在 `document` 上，不走 DOM 模拟库 ——
 * jsdom 的 `dispatchEvent` 就是真实路径，而 `isTypingTarget` 的
 * contenteditable 判断正是最容易在「模拟 vs 真实」之间失真的地方。
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  __resetHotkeys,
  isTypingTarget,
  listHotkeys,
  parseCombo,
  registerHotkey,
} from "@/composables/useHotkeys";

beforeEach(() => {
  __resetHotkeys();
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

/** 造一个真实的 keydown 并派发到 document。 */
function press(
  key: string,
  modifiers: Partial<Pick<KeyboardEvent, "ctrlKey" | "metaKey" | "shiftKey" | "altKey">> = {},
  target: EventTarget = document.body,
): KeyboardEvent {
  const event = new KeyboardEvent("keydown", {
    key,
    bubbles: true,
    cancelable: true,
    ...modifiers,
  });
  target.dispatchEvent(event);
  return event;
}

function makeInput(tag = "input"): HTMLElement {
  const el = document.createElement(tag) as HTMLElement;
  document.body.appendChild(el);
  return el;
}

describe("parseCombo", () => {
  it("解析带修饰键的组合", () => {
    expect(parseCombo("Ctrl+Shift+K")).toEqual({
      ctrl: true,
      shift: true,
      alt: false,
      meta: false,
      key: "k",
    });
  });

  it("单个键没有修饰键", () => {
    expect(parseCombo("Escape")).toEqual({
      ctrl: false,
      shift: false,
      alt: false,
      meta: false,
      key: "escape",
    });
  });

  it("别名都认（cmd / control / option）", () => {
    expect(parseCombo("Cmd+S")?.meta).toBe(true);
    expect(parseCombo("Control+S")?.ctrl).toBe(true);
    expect(parseCombo("Alt+Enter")?.alt).toBe(true);
    expect(parseCombo("Option+Enter")?.alt).toBe(true);
  });

  it("非法写法返回 null 而不是猜一个", () => {
    expect(parseCombo("")).toBeNull();
    expect(parseCombo("Ctrl+")).toBeNull(); // 空段
    expect(parseCombo("Ctrl+A+B")).toBeNull(); // 两个键段
    expect(parseCombo("Ctrl")).toBeNull(); // 只有修饰键
  });

  it("大小写不敏感", () => {
    expect(parseCombo("ctrl+s")?.key).toBe("s");
    expect(parseCombo("CTRL+S")?.key).toBe("s");
  });
});

describe("isTypingTarget", () => {
  it("input / textarea / select 都算", () => {
    expect(isTypingTarget(makeInput("input"))).toBe(true);
    expect(isTypingTarget(makeInput("textarea"))).toBe(true);
    expect(isTypingTarget(makeInput("select"))).toBe(true);
  });

  it("contenteditable 的三种真值都算", () => {
    for (const value of ["", "true", "plaintext-only"]) {
      const div = document.createElement("div");
      div.setAttribute("contenteditable", value);
      expect(isTypingTarget(div)).toBe(true);
    }
  });

  it("contenteditable=false 不算（那是可点但不可编辑的标记）", () => {
    const div = document.createElement("div");
    div.setAttribute("contenteditable", "false");
    expect(isTypingTarget(div)).toBe(false);
  });

  it("普通 div / null 不算", () => {
    expect(isTypingTarget(document.createElement("div"))).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });
});

describe("registerHotkey", () => {
  it("按下注册过的组合触发 handler", () => {
    const handler = vi.fn();
    registerHotkey({ combo: "Ctrl+S", handler });
    press("s", { ctrlKey: true });
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("mac 上 Cmd 等价于 Ctrl", () => {
    const handler = vi.fn();
    registerHotkey({ combo: "Ctrl+S", handler });
    press("s", { metaKey: true });
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("modifier 必须精确匹配：Ctrl+Shift+S 不触发 Ctrl+S", () => {
    const save = vi.fn();
    registerHotkey({ combo: "Ctrl+S", handler: save });
    press("s", { ctrlKey: true, shiftKey: true });
    expect(save).not.toHaveBeenCalled();
  });

  it("不带修饰键的按键，按了 Ctrl 就不该匹配", () => {
    const handler = vi.fn();
    registerHotkey({ combo: "Escape", handler });
    press("Escape");
    expect(handler).toHaveBeenCalledTimes(1);
    press("Escape", { ctrlKey: true });
    // 仍然只有第一次那次
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("默认在输入框里不触发", () => {
    const handler = vi.fn();
    registerHotkey({ combo: "Ctrl+S", handler });
    press("s", { ctrlKey: true }, makeInput("textarea"));
    expect(handler).not.toHaveBeenCalled();
  });

  it("allowInInput 时在输入框里也触发（Ctrl+K 的情况）", () => {
    const handler = vi.fn();
    registerHotkey({ combo: "Ctrl+K", handler, allowInInput: true });
    press("k", { ctrlKey: true }, makeInput("textarea"));
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("allowInInput 对 contenteditable 同样生效（正文里按 Ctrl+S）", () => {
    const handler = vi.fn();
    const surface = document.createElement("div");
    surface.setAttribute("contenteditable", "true");
    document.body.appendChild(surface);
    registerHotkey({ combo: "Ctrl+S", handler, allowInInput: true });
    press("s", { ctrlKey: true }, surface);
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("默认阻止浏览器行为", () => {
    registerHotkey({ combo: "Ctrl+S", handler: () => {} });
    const event = press("s", { ctrlKey: true });
    expect(event.defaultPrevented).toBe(true);
  });

  it("preventDefault: false 时放行（Escape 不能抢 EP 对话框的关闭）", () => {
    registerHotkey({ combo: "Escape", handler: () => {}, preventDefault: false });
    const event = press("Escape");
    expect(event.defaultPrevented).toBe(false);
  });

  it("注销之后不再触发", () => {
    const handler = vi.fn();
    const off = registerHotkey({ combo: "Ctrl+S", handler });
    off();
    press("s", { ctrlKey: true });
    expect(handler).not.toHaveBeenCalled();
    expect(listHotkeys()).toHaveLength(0);
  });

  it("注销掉的是自己那一条，不影响同 combo 的另一个", () => {
    const first = vi.fn();
    const second = vi.fn();
    const offFirst = registerHotkey({ combo: "Escape", handler: first });
    registerHotkey({ combo: "Escape", handler: second });
    offFirst();
    press("Escape");
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });

  it("非法组合键在注册时就吵，且不进入注册表", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    registerHotkey({ combo: "Ctrl++", handler: () => {} });
    expect(warn).toHaveBeenCalled();
    expect(listHotkeys()).toHaveLength(0);
  });

  it("重复注册同一组合会警告（一次按键触发两次保存是最难查的 bug）", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    registerHotkey({ combo: "Ctrl+S", handler: () => {}, owner: "A" });
    registerHotkey({ combo: "Ctrl+S", handler: () => {}, owner: "B" });
    expect(warn).toHaveBeenCalled();
    expect(String(warn.mock.calls[0][0])).toContain("Ctrl+S");
  });

  it("命中即停：同 combo 只执行最先注册的那个", () => {
    const first = vi.fn();
    const second = vi.fn();
    vi.spyOn(console, "warn").mockImplementation(() => {});
    registerHotkey({ combo: "Escape", handler: first });
    registerHotkey({ combo: "Escape", handler: second });
    press("Escape");
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).not.toHaveBeenCalled();
  });

  it("Space 能注册（event.key 是空格字符而不是 'Space'）", () => {
    const handler = vi.fn();
    registerHotkey({ combo: "Ctrl+Space", handler });
    press(" ", { ctrlKey: true });
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("Alt 参与精确匹配", () => {
    const handler = vi.fn();
    registerHotkey({ combo: "Ctrl+S", handler });
    press("s", { ctrlKey: true, altKey: true });
    expect(handler).not.toHaveBeenCalled();
  });

  it("enabled 为假时该注册项不触发，也不 preventDefault", () => {
    const handler = vi.fn();
    registerHotkey({ combo: "Ctrl+H", handler, enabled: () => false });
    const event = press("h", { ctrlKey: true });
    expect(handler).not.toHaveBeenCalled();
    expect(event.defaultPrevented).toBe(false);
  });

  it("enabled 为假的项让位给后面同 combo 的注册项（论文页 Ctrl+H 替换）", () => {
    const global = vi.fn();
    const page = vi.fn();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    // 全局项先注册（真实场景里顺序可能反过来，这里两种都验）
    registerHotkey({ combo: "Ctrl+H", handler: global, enabled: () => false, owner: "全局" });
    registerHotkey({ combo: "Ctrl+H", handler: page, owner: "页面" });
    press("h", { ctrlKey: true });
    expect(page).toHaveBeenCalledTimes(1);
    expect(global).not.toHaveBeenCalled();
    // 让位的项不该被报成「重复注册」
    expect(warn).not.toHaveBeenCalled();
  });

  it("当前不生效的新注册项不算冲突（后注册的全局项在页面里让位）", () => {
    const page = vi.fn();
    const global = vi.fn();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    registerHotkey({ combo: "Ctrl+H", handler: page, owner: "页面" });
    registerHotkey({ combo: "Ctrl+H", handler: global, enabled: () => false, owner: "全局" });
    expect(warn).not.toHaveBeenCalled();
    press("h", { ctrlKey: true });
    expect(page).toHaveBeenCalledTimes(1);
  });

  it("enabled 是动态的：条件变真后立刻恢复触发", () => {
    let active = false;
    const handler = vi.fn();
    registerHotkey({ combo: "Ctrl+H", handler, enabled: () => active });
    press("h", { ctrlKey: true });
    expect(handler).not.toHaveBeenCalled();
    active = true;
    press("h", { ctrlKey: true });
    expect(handler).toHaveBeenCalledTimes(1);
  });
});
