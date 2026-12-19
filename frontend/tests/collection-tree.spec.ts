/**
 * 集合树摊平（M1-2）的纯逻辑。
 *
 * 守的是三种「不报错但界面不对」：
 * 1. 收起的节点连自己都不见了 → 用户找不到再展开它的入口；
 * 2. 收起父节点后子孙还在（或者兄弟被连带收掉）→ 缩进/层级乱了；
 * 3. 删掉当前选中的集合后 activeId 还挂在一个不存在的 id 上。
 */
import { describe, expect, it } from "vitest";

import type { CollectionNode } from "@/api/collections";
import {
  collectCollectionIds,
  flattenCollections,
  judgeCollectionDrop,
} from "@/utils/collectionTree";

function node(id: string, name: string, children: CollectionNode[] = []): CollectionNode {
  return {
    id,
    parent_id: null,
    name,
    sort_order: 0,
    document_count: 0,
    created_at: "2026-12-19T00:00:00",
    updated_at: "2026-12-19T00:00:00",
    children,
  };
}

const TREE: CollectionNode[] = [
  node("a", "票据市场一体化", [
    node("a1", "监管距离"),
    node("a2", "违规", [node("a2x", "深层")]),
  ]),
  node("b", "ESG"),
];

describe("flattenCollections", () => {
  it("空树返回空数组", () => {
    expect(flattenCollections([])).toEqual([]);
  });

  it("默认全展开，depth 逐层 +1", () => {
    const rows = flattenCollections(TREE);
    expect(rows.map((r) => [r.node.id, r.depth])).toEqual([
      ["a", 0],
      ["a1", 1],
      ["a2", 1],
      ["a2x", 2],
      ["b", 0],
    ]);
  });

  it("★ 收起的节点自己还在（expanded=false），子孙不出现", () => {
    const rows = flattenCollections(TREE, new Set(["a"]));
    expect(rows.map((r) => r.node.id)).toEqual(["a", "b"]);
    const a = rows.find((r) => r.node.id === "a")!;
    expect(a.hasChildren).toBe(true);
    expect(a.expanded).toBe(false);
  });

  it("收起中间层只影响它自己的子树，兄弟不受影响", () => {
    const rows = flattenCollections(TREE, new Set(["a2"]));
    expect(rows.map((r) => r.node.id)).toEqual(["a", "a1", "a2", "b"]);
    expect(rows.find((r) => r.node.id === "a2")!.expanded).toBe(false);
  });

  it("叶子节点 hasChildren=false（不画折叠箭头）", () => {
    const rows = flattenCollections(TREE);
    const leaf = rows.find((r) => r.node.id === "a1")!;
    expect(leaf.hasChildren).toBe(false);
  });
});

describe("collectCollectionIds", () => {
  it("收齐每一层的 id（含深层）", () => {
    expect([...collectCollectionIds(TREE)].sort()).toEqual(["a", "a1", "a2", "a2x", "b"]);
  });

  it("空树得到空集合", () => {
    expect(collectCollectionIds([]).size).toBe(0);
  });
});

describe("judgeCollectionDrop", () => {
  it("没在拖文献时一律 noop", () => {
    const v = judgeCollectionDrop(false, { kind: "collection", id: "a", name: "A" }, "");
    expect(v.kind).toBe("noop");
  });

  it("拖到集合节点 → 加入这个集合", () => {
    expect(judgeCollectionDrop(true, { kind: "collection", id: "a", name: "A" }, "")).toEqual({
      kind: "add",
      collectionId: "a",
    });
  });

  it("在集合视图里拖到「全部文献」→ 从当前集合移出", () => {
    expect(judgeCollectionDrop(true, { kind: "all" }, "a")).toEqual({
      kind: "remove",
      collectionId: "a",
    });
  });

  it("★ 在「全部文献」视图拖到「全部文献」→ noop（带原因，不静默）", () => {
    const v = judgeCollectionDrop(true, { kind: "all" }, "");
    expect(v.kind).toBe("noop");
    if (v.kind === "noop") expect(v.reason.length).toBeGreaterThan(0);
  });

  it("拖到集合节点时不看 active（加入了新集合，不退出旧的）", () => {
    expect(judgeCollectionDrop(true, { kind: "collection", id: "b", name: "B" }, "a")).toEqual({
      kind: "add",
      collectionId: "b",
    });
  });
});
