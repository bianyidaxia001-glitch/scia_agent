import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import {
  DEFAULT_COMPOSITE_OPTIONS,
  useCompositeStore,
} from "@/stores/composite";

/**
 * 拼图子图暂存（B5-14）。
 *
 * 这个 store 有两个「不报错但会丢东西」的风险，正是这里要钉住的：
 *
 * 1. **持久化失败静默**：子图几 MB，localStorage 只有 5MB。写不进去时若
 *    不置 `persisted = false`，用户会以为存上了，刷新后全没。
 * 2. **排版参数与子图混存**：图太大导致整体写入失败时，参数会跟着一起丢 ——
 *    表现为「因为一张图太大，所以刚写好的图注也没了」。
 */

const KEY = "scia.composite.panels";
const OPTIONS_KEY = "scia.composite.options";

function makePanel(id: string, src: string, name = `图${id}`) {
  return { id, src, name };
}

describe("useCompositeStore：子图增删", () => {
  beforeEach(() => {
    window.localStorage.clear();
    setActivePinia(createPinia());
  });

  it("空启动", () => {
    const store = useCompositeStore();
    expect(store.panels).toEqual([]);
    expect(store.persisted).toBe(false);
  });

  it("加入一张会写进 localStorage", () => {
    const store = useCompositeStore();
    expect(store.add(makePanel("a", "data:image/png;base64,AAA"))).toBe(true);
    expect(store.panels).toHaveLength(1);
    expect(store.persisted).toBe(true);
    const raw = JSON.parse(window.localStorage.getItem(KEY) ?? "[]");
    expect(raw).toHaveLength(1);
  });

  it("同一张图加两次只留一份", () => {
    // 从绘图页连点两次「加入拼图」拿到两个新 id 但同一张图；
    // 按 id 判重会加出两份一模一样的子图
    const store = useCompositeStore();
    store.add(makePanel("a", "data:image/png;base64,AAA"));
    expect(store.add(makePanel("b", "data:image/png;base64,AAA"))).toBe(false);
    expect(store.panels).toHaveLength(1);
  });

  it("移除按 id", () => {
    const store = useCompositeStore();
    store.add(makePanel("a", "x"));
    store.add(makePanel("b", "y"));
    store.remove("a");
    expect(store.panels.map((item) => item.id)).toEqual(["b"]);
  });

  it("上移 / 下移改变顺序（标号按位置分配）", () => {
    const store = useCompositeStore();
    store.add(makePanel("a", "x"));
    store.add(makePanel("b", "y"));
    store.move("b", -1);
    expect(store.panels.map((item) => item.id)).toEqual(["b", "a"]);
    store.move("b", 1);
    expect(store.panels.map((item) => item.id)).toEqual(["a", "b"]);
  });

  it("越界的移动是空操作", () => {
    const store = useCompositeStore();
    store.add(makePanel("a", "x"));
    store.move("a", -1);
    store.move("a", 1);
    expect(store.panels.map((item) => item.id)).toEqual(["a"]);
  });

  it("清空会删掉存储键（不是存空数组）", () => {
    const store = useCompositeStore();
    store.add(makePanel("a", "x"));
    store.clear();
    expect(store.panels).toEqual([]);
    expect(window.localStorage.getItem(KEY)).toBeNull();
  });
});

describe("useCompositeStore：持久化与刷新", () => {
  beforeEach(() => {
    window.localStorage.clear();
    setActivePinia(createPinia());
  });

  it("新实例能读回上次的子图", () => {
    const first = useCompositeStore();
    first.add(makePanel("a", "data:image/png;base64,AAA", "甲图"));
    // 模拟刷新：换一个 pinia 实例
    setActivePinia(createPinia());
    const second = useCompositeStore();
    expect(second.panels).toHaveLength(1);
    expect(second.panels[0].name).toBe("甲图");
    expect(second.persisted).toBe(true);
  });

  it("超过上限时不写入，并把原因说清（不静默截断）", () => {
    const store = useCompositeStore();
    // 造一张 2MB 的假 dataURL（MAX_PERSIST_BYTES 是 3MB）
    store.add(makePanel("a", `data:image/png;base64,${"A".repeat(2 * 1024 * 1024)}`));
    // 2M 字符 × 2 字节 = 4MB > 3MB
    expect(store.persisted).toBe(false);
    expect(store.persistReason).toContain("刷新后会清空");
    // **但不能因此丢掉内存里的**：用户还能继续导出
    expect(store.panels).toHaveLength(1);
    expect(window.localStorage.getItem(KEY)).toBeNull();
  });

  it("localStorage 写失败时降级为内存态", () => {
    const store = useCompositeStore();
    const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    store.add(makePanel("a", "x"));
    expect(store.persisted).toBe(false);
    expect(store.persistReason).toContain("写入失败");
    expect(store.panels).toHaveLength(1);
    spy.mockRestore();
  });

  it("存储里的坏 JSON 不影响启动", () => {
    // 拼图是附加功能，读不出来不该让页面打不开
    window.localStorage.setItem(KEY, "{不是 JSON");
    const store = useCompositeStore();
    expect(store.panels).toEqual([]);
  });

  it("存储里单条坏数据只跳过它自己", () => {
    window.localStorage.setItem(
      KEY,
      JSON.stringify([{ id: "a", src: "x", name: "好的" }, "不是对象", { src: "y" }]),
    );
    const store = useCompositeStore();
    expect(store.panels).toHaveLength(2);
    expect(store.panels[0].name).toBe("好的");
    // 缺 name / id 的项给兜底值，避免列表显示 undefined
    expect(store.panels[1].name).toBe("子图 2");
    expect(store.panels[1].id).not.toBe("");
  });
});

describe("useCompositeStore：排版参数", () => {
  beforeEach(() => {
    window.localStorage.clear();
    setActivePinia(createPinia());
  });

  it("默认值来自 DEFAULT_COMPOSITE_OPTIONS", () => {
    const store = useCompositeStore();
    expect(store.options).toEqual(DEFAULT_COMPOSITE_OPTIONS);
  });

  it("改一项会写盘，另起实例能读回", () => {
    const store = useCompositeStore();
    store.setOptions({ columns: 3, caption: "统一图注" });
    setActivePinia(createPinia());
    const again = useCompositeStore();
    expect(again.options.columns).toBe(3);
    expect(again.options.caption).toBe("统一图注");
    // 没改的字段保持默认
    expect(again.options.labelPt).toBe(DEFAULT_COMPOSITE_OPTIONS.labelPt);
  });

  it("**清空子图不清参数**（拿图重拼不该重置版式）", () => {
    const store = useCompositeStore();
    store.add(makePanel("a", "x"));
    store.setOptions({ columns: 1, caption: "我的图注" });
    store.clear();
    expect(store.options.columns).toBe(1);
    expect(store.options.caption).toBe("我的图注");
  });

  it("参数写盘与子图写盘互不影响（图太大不该带走图注）", () => {
    const store = useCompositeStore();
    store.setOptions({ caption: "重要图注" });
    // 加一张超限的图 → 子图写不进去
    store.add(makePanel("big", `data:image/png;base64,${"A".repeat(2 * 1024 * 1024)}`));
    expect(store.persisted).toBe(false);
    // 但参数仍在
    expect(JSON.parse(window.localStorage.getItem(OPTIONS_KEY) ?? "{}").caption).toBe("重要图注");
  });

  it("读到类型不对的参数时逐字段回落默认值", () => {
    // localStorage 是旧版本 / 用户能改的地方；`columns: "三"` 直接写进滑块会让图变 1 列
    window.localStorage.setItem(
      OPTIONS_KEY,
      JSON.stringify({ columns: "三", captionPt: 99, caption: "正常" }),
    );
    const store = useCompositeStore();
    expect(store.options.columns).toBe(DEFAULT_COMPOSITE_OPTIONS.columns);
    expect(store.options.captionPt).toBe(99); // 数字类型合法，保留（范围由界面拦）
    expect(store.options.caption).toBe("正常");
  });

  it("坏 JSON 回落全套默认值", () => {
    window.localStorage.setItem(OPTIONS_KEY, "not json");
    const store = useCompositeStore();
    expect(store.options).toEqual(DEFAULT_COMPOSITE_OPTIONS);
  });
});
