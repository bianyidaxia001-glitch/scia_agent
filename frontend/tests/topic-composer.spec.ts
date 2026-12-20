/**
 * 选题页「对话式输入」的纯逻辑（I3-1，2026-12-20）。
 *
 * 钉住两件「错了不报错、只是不好用」的事：
 * 1. 示例 chips 的 label 短、direction 完整、互不重复（点下去真的能提交）；
 * 2. Ctrl/Cmd+Enter 才提交，输入法组合中的回车绝不提交。
 */

import { describe, expect, it } from "vitest";

import {
  TOPIC_EXAMPLES,
  canSubmit,
  isSubmitShortcut,
  type SubmitKeyLike,
} from "@/utils/topicComposer";

function key(patch: Partial<SubmitKeyLike> = {}): SubmitKeyLike {
  return { key: "Enter", ...patch };
}

describe("TOPIC_EXAMPLES", () => {
  it("至少 3 条示例（一行放得下又不至于只剩一条）", () => {
    expect(TOPIC_EXAMPLES.length).toBeGreaterThanOrEqual(3);
  });

  it("label 互不重复，且每条 ≤ 12 字（芯片不折行）", () => {
    const labels = TOPIC_EXAMPLES.map((x) => x.label);
    expect(new Set(labels).size).toBe(labels.length);
    for (const label of labels) {
      expect(label.trim()).toBe(label);
      expect(label.length).toBeLessThanOrEqual(12);
    }
  });

  it("direction 互不重复、非空、≤ 60 字（与上游带入方向时的截断口径一致）", () => {
    const directions = TOPIC_EXAMPLES.map((x) => x.direction);
    expect(new Set(directions).size).toBe(directions.length);
    for (const d of directions) {
      expect(d.trim()).toBe(d);
      expect(d.length).toBeGreaterThan(6);
      expect(d.length).toBeLessThanOrEqual(60);
    }
  });

  it("direction 是完整方向而不是 label 本身（否则生成会泛）", () => {
    for (const ex of TOPIC_EXAMPLES) {
      expect(ex.direction).not.toBe(ex.label);
      expect(ex.direction.length).toBeGreaterThan(ex.label.length);
    }
  });
});

describe("isSubmitShortcut", () => {
  it("Ctrl+Enter 提交", () => {
    expect(isSubmitShortcut(key({ ctrlKey: true }))).toBe(true);
  });

  it("Cmd(Meta)+Enter 提交（macOS）", () => {
    expect(isSubmitShortcut(key({ metaKey: true }))).toBe(true);
  });

  it("单独的 Enter 不提交（大输入框里 Enter 是换行）", () => {
    expect(isSubmitShortcut(key())).toBe(false);
  });

  it("Ctrl 配其他键不提交", () => {
    expect(isSubmitShortcut(key({ key: "a", ctrlKey: true }))).toBe(false);
    expect(isSubmitShortcut(key({ key: "F", ctrlKey: true }))).toBe(false);
  });

  it("输入法组合中的 Ctrl+Enter 不提交（isComposing）", () => {
    expect(isSubmitShortcut(key({ ctrlKey: true, isComposing: true }))).toBe(false);
  });

  it("输入法组合中（keyCode 229）的 Ctrl+Enter 也不提交", () => {
    expect(isSubmitShortcut(key({ ctrlKey: true, keyCode: 229 }))).toBe(false);
  });
});

describe("canSubmit", () => {
  it("空串 / 纯空白不能提交", () => {
    expect(canSubmit("", false)).toBe(false);
    expect(canSubmit("   ", false)).toBe(false);
    expect(canSubmit("\n\t", false)).toBe(false);
  });

  it("有内容且不忙时可以提交", () => {
    expect(canSubmit("数字金融与融资约束", false)).toBe(true);
  });

  it("生成 / 上传中（busy）不能提交", () => {
    expect(canSubmit("数字金融与融资约束", true)).toBe(false);
  });
});
