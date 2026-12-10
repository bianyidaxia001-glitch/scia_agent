/**
 * 偏好层（G1）的单测。
 *
 * 这个模块存在的唯一理由就是「数据结构变了之后不要读到半个旧值」，
 * 所以测试的重点不在 happy path，在四条失败路径：
 * 版本不符 / JSON 坏了 / 裸值 / 校验不过 —— 每一条都必须回落默认且清掉。
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick } from "vue";

import {
  PREF_PREFIX,
  clearPreference,
  readPreference,
  usePreference,
  writePreference,
} from "@/composables/usePreference";

const SPEC = { key: "test.width", defaultValue: 360 } as const;

beforeEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe("readPreference / writePreference", () => {
  it("写进去能读出来", () => {
    writePreference(SPEC, 480);
    expect(readPreference(SPEC)).toBe(480);
  });

  it("key 带 scia.pref. 前缀（与凭据 scia_access_token 区分开）", () => {
    writePreference(SPEC, 1);
    expect(localStorage.getItem("scia.pref.test.width")).not.toBeNull();
    expect(PREF_PREFIX).toBe("scia.pref.");
  });

  it("没写过时返回默认值，不往存储里写东西", () => {
    expect(readPreference(SPEC)).toBe(360);
    expect(localStorage.length).toBe(0);
  });

  it("版本号不符 → 回落默认 + 清掉旧值", () => {
    writePreference({ ...SPEC, version: 1 }, 480);
    const upgraded = { ...SPEC, version: 2 };
    expect(readPreference(upgraded)).toBe(360);
    // 关键：不是「读到默认但旧值还在」，那样下次读还是旧的
    expect(localStorage.getItem("scia.pref.test.width")).toBeNull();
  });

  it("JSON 解析失败 → 回落默认 + 清掉", () => {
    localStorage.setItem("scia.pref.test.width", "{不是 json");
    expect(readPreference(SPEC)).toBe(360);
    expect(localStorage.getItem("scia.pref.test.width")).toBeNull();
  });

  it("裸值（老版本直接存的数字）→ 回落默认 + 清掉", () => {
    // 一个能 JSON.parse、但没有 v 字段的值。若判据写成「能取到 value」，
    // `{}` 会被当成合法的空值信封而放过。
    localStorage.setItem("scia.pref.test.width", "480");
    expect(readPreference(SPEC)).toBe(360);
    expect(localStorage.getItem("scia.pref.test.width")).toBeNull();
  });

  it("validate 不过 → 回落默认 + 清掉", () => {
    const guarded = {
      ...SPEC,
      validate: (v: unknown) => typeof v === "number" && v > 0 && v < 2000,
    };
    writePreference(guarded, 99999);
    expect(readPreference(guarded)).toBe(360);
    expect(localStorage.getItem("scia.pref.test.width")).toBeNull();
  });

  it("存储不可用（隐私模式 getItem 抛错）时不崩，返回默认值", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("SecurityError");
    });
    expect(readPreference(SPEC)).toBe(360);
  });

  it("存储不可用（配额满）时写入静默失败，不抛错", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    expect(() => writePreference(SPEC, 1)).not.toThrow();
  });

  it("clearPreference 只清自己这一条", () => {
    writePreference(SPEC, 1);
    localStorage.setItem("scia_access_token", "keep-me");
    clearPreference(SPEC.key);
    expect(localStorage.getItem("scia.pref.test.width")).toBeNull();
    expect(localStorage.getItem("scia_access_token")).toBe("keep-me");
  });

  it("对象类型的偏好也能往返（列设置这类）", () => {
    const spec = {
      key: "test.columns",
      defaultValue: { width: 200, hidden: [] as string[] },
    };
    writePreference(spec, { width: 260, hidden: ["venue"] });
    expect(readPreference(spec)).toEqual({ width: 260, hidden: ["venue"] });
  });
});

describe("usePreference", () => {
  it("改动后自动写盘", async () => {
    const scope = effectScope();
    const state = scope.run(() =>
      usePreference({ key: "test.reactive", defaultValue: 100 }),
    )!;
    expect(state.value).toBe(100);
    state.value = 240;
    await nextTick();
    // watch 是异步的（默认 flush: pre），等一个 tick 才落盘
    await nextTick();
    const stored = localStorage.getItem("scia.pref.test.reactive");
    expect(stored).not.toBeNull();
    expect(JSON.parse(stored!).value).toBe(240);
    scope.stop();
  });

  it("初始值来自已有存储，不是永远的默认值", () => {
    writePreference({ key: "test.initial", defaultValue: 100 }, 320);
    const scope = effectScope();
    const state = scope.run(() =>
      usePreference({ key: "test.initial", defaultValue: 100 }),
    )!;
    expect(state.value).toBe(320);
    scope.stop();
  });

  it("深改对象内部字段也会落盘", async () => {
    const spec = {
      key: "test.deep",
      defaultValue: { a: 1, b: 2 },
    };
    const scope = effectScope();
    const state = scope.run(() => usePreference(spec))!;
    state.value.a = 9;
    await nextTick();
    await nextTick();
    expect(JSON.parse(localStorage.getItem("scia.pref.test.deep")!).value.a).toBe(9);
    scope.stop();
  });
});
