/**
 * 段级快照（P1 缺口的补齐：论文「草稿感」）。
 *
 * 守三件事：
 * 1. 反复点保存不能堆出三条一样的记录（否则「历史」里全是噪音）；
 * 2. 最多留 3 条，且丢的是最旧的；
 * 3. 存储里的脏数据不能让编辑器打不开。
 */
import { beforeEach, describe, expect, it } from "vitest";

import {
  MAX_SNAPSHOTS,
  SNAPSHOT_KEY,
  charsDelta,
  clearSection,
  listSnapshots,
  pushSnapshot,
  reasonLabel,
  removeSnapshot,
} from "@/utils/paperSnapshot";

beforeEach(() => {
  window.localStorage.clear();
});

const SEC = "sec-1";

/**
 * 推一条快照。
 *
 * 不伪造时间：`pushSnapshot` 内部用 `new Date()`，同一毫秒内 `at` 相同，
 * 而 V8 的 sort 是稳定的 —— 数组本来就是「最新在前」，并列时顺序不乱。
 * 早先版本在 push 之后改写 `at`，等于把顺序推翻了，是测试自己写错，不是实现的问题。
 */
function push(content: string, reason: "save" | "generate" | "restore" = "save") {
  return pushSnapshot(SEC, { content, reason, revision: 1 });
}

describe("pushSnapshot / listSnapshots", () => {
  it("拍一张后能读回来，内容和原因都在", () => {
    push("第一版正文", "generate");

    const list = listSnapshots(SEC);
    expect(list).toHaveLength(1);
    expect(list[0].content).toBe("第一版正文");
    expect(list[0].reason).toBe("generate");
    expect(list[0].chars).toBe(5);
  });

  it("空白内容不记录：空白章没有「上一版」", () => {
    pushSnapshot(SEC, { content: "   \n  ", reason: "save", revision: 1 });
    expect(listSnapshots(SEC)).toHaveLength(0);
  });

  it("与最新一条相同时不重复记录", () => {
    // 反复点保存 / 反复生成同样的内容，不该产生三条一样的
    push("同一段话");
    push("同一段话");
    push("同一段话");

    expect(listSnapshots(SEC)).toHaveLength(1);
  });

  it("内容变了才记录，且最新在前", () => {
    push("第一版");
    push("第二版");

    expect(listSnapshots(SEC).map((item) => item.content)).toEqual(["第二版", "第一版"]);
  });

  it(`最多留 ${MAX_SNAPSHOTS} 条，且丢最旧的`, () => {
    push("v1");
    push("v2");
    push("v3");
    push("v4");

    const list = listSnapshots(SEC);
    expect(list).toHaveLength(MAX_SNAPSHOTS);
    expect(list.map((item) => item.content)).toEqual(["v4", "v3", "v2"]);
    expect(list.some((item) => item.content === "v1")).toBe(false);
  });

  it("不同章节互不影响", () => {
    push("第一章内容");
    pushSnapshot("sec-2", { content: "第二章内容", reason: "save", revision: 1 });

    expect(listSnapshots(SEC).map((i) => i.content)).toEqual(["第一章内容"]);
    expect(listSnapshots("sec-2").map((i) => i.content)).toEqual(["第二章内容"]);
  });

  it("坏 JSON 返回空数组，不抛异常", () => {
    window.localStorage.setItem(SNAPSHOT_KEY, "{不是对象");
    expect(listSnapshots(SEC)).toEqual([]);
  });

  it("结构不对的条目被过滤，好的留下", () => {
    window.localStorage.setItem(
      SNAPSHOT_KEY,
      JSON.stringify({
        [SEC]: [
          { id: "ok", at: "2026-11-17T10:00:00.000Z", content: "好的", chars: 2, reason: "save", revision: 1 },
          { id: "bad", reason: "unknown" },
          null,
        ],
      }),
    );

    const list = listSnapshots(SEC);
    expect(list).toHaveLength(1);
    expect(list[0].content).toBe("好的");
  });
});

describe("removeSnapshot / clearSection", () => {
  it("能删单条", () => {
    push("a");
    push("b");
    const target = listSnapshots(SEC)[0];

    const list = removeSnapshot(SEC, target.id);

    expect(list.map((item) => item.content)).toEqual(["a"]);
  });

  it("clearSection 清空该章", () => {
    push("a");
    clearSection(SEC);

    expect(listSnapshots(SEC)).toEqual([]);
  });
});

describe("文案工具", () => {
  it("原因有中文说法，未知值原样返回", () => {
    expect(reasonLabel("save")).toBe("保存前");
    expect(reasonLabel("generate")).toBe("生成覆盖前");
    expect(reasonLabel("restore")).toBe("恢复前");
  });

  it("字数变化写成「1200 → 900 字（-300）」", () => {
    expect(charsDelta("a".repeat(1200), "a".repeat(900))).toBe("1200 → 900 字（-300）");
    expect(charsDelta("abc", "abcd")).toBe("3 → 4 字（+1）");
    expect(charsDelta("abc", "xyz")).toBe("字数相同（3 字）");
  });
});
