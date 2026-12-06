/**
 * 标签编辑的纯逻辑（B3-3）。
 *
 * ## 为什么换掉 el-select 的 allow-create
 *
 * 它的提示是「输入后回车创建」，但**回车不生效** —— 实测：`selectOption()`
 * 依赖 `states.hoveringIndex`，纯 allow-create（没有静态选项）时它不会被设置，
 * 只有「↓ 再回车」或鼠标点候选才行。这四个标签输入框全是这个配置，
 * 等于四处都在承诺一个做不到的操作。
 *
 * 换成自己的 TagInput 后，逻辑挪到这里，下面每条都是原来做不到 / 会错的地方。
 */
import { describe, expect, it } from "vitest";

import { addTags, MAX_TAGS, normalizeTag, removeTag } from "@/utils/tagInput";

describe("normalizeTag", () => {
  it("去首尾空白、压内部连续空白", () => {
    expect(normalizeTag("  金融   经济 ")).toBe("金融 经济");
  });

  it("截断到 32 字（与后端 MAX_TAG_LENGTH 一致）", () => {
    expect(normalizeTag("x".repeat(50))).toHaveLength(32);
  });
});

describe("addTags", () => {
  it("单个标签：加进去", () => {
    const result = addTags(["金融"], "材料");
    expect(result.ok).toBe(true);
    expect(result.tags).toEqual(["金融", "材料"]);
  });

  it("一次粘贴多个：按中英文逗号/分号/顿号拆开", () => {
    const result = addTags([], "金融，材料;工艺；设备、缺陷");
    expect(result.ok).toBe(true);
    expect(result.tags).toEqual(["金融", "材料", "工艺", "设备", "缺陷"]);
  });

  it("重复（大小写不同）不重复添加，且保留用户原来的写法", () => {
    const result = addTags(["Python"], "python");
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.reason).toBe("duplicate");
    expect(result.tags).toEqual(["Python"]);
  });

  it("批量粘贴时部分重复：重复的跳过，其余照常加", () => {
    const result = addTags(["金融"], "金融, 材料");
    expect(result.ok).toBe(true);
    expect(result.tags).toEqual(["金融", "材料"]);
  });

  it("空串 / 只有分隔符 → 不加，理由 empty", () => {
    expect(addTags(["金融"], "  ").ok).toBe(false);
    expect(addTags(["金融"], "，，；").ok).toBe(false);
    expect(addTags(["金融"], "，，；")).toMatchObject({ reason: "empty" });
  });

  it("超过上限 → 拒绝并说明 full", () => {
    const full = Array.from({ length: MAX_TAGS }, (_, i) => `t${i}`);
    const result = addTags(full, "overflow");
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.reason).toBe("full");
  });
});

describe("removeTag", () => {
  it("按值删除，不按下标（列表重排后下标会指错）", () => {
    expect(removeTag(["a", "b", "c"], "b")).toEqual(["a", "c"]);
  });

  it("删不存在的值：原样返回，不抛错", () => {
    expect(removeTag(["a"], "z")).toEqual(["a"]);
  });
});
