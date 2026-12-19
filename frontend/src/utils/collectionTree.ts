/**
 * 集合树的纯逻辑（M1-2，2026-12-19）。
 *
 * ## 为什么摊平而不是递归子组件
 *
 * 树的深度没有上限（后端允许任意层），递归子组件在 Vue 里要么反复自引用、
 * 要么拆成两个文件；摊平成行之后模板只有一个 `v-for`，缩进靠 `depth` 算 ——
 * 将来做键盘上下移动（M1-4）也只需要在行数组上走下标。
 *
 * ## 为什么用「折叠集」而不是「展开集」
 *
 * 默认全展开：新建/拖入的集合必须立刻看得见。用折叠集（记「谁被收起」）
 * 时默认是空集，新加的集合天然展开；用展开集则每加一个都要补一次 id。
 */
import type { CollectionNode } from "@/api/collections";

export interface CollectionRow {
  node: CollectionNode;
  /** 0 = 根；每深一层 +1（用来算左缩进） */
  depth: number;
  hasChildren: boolean;
  expanded: boolean;
}

/**
 * 把嵌套的集合树摊平成带层级的行。
 *
 * 收起的节点**自己还在**（带 `expanded: false`），只是子孙不出现 ——
 * 否则收起之后就找不到再展开它的入口了。
 */
export function flattenCollections(
  nodes: CollectionNode[],
  collapsed: ReadonlySet<string> = new Set(),
): CollectionRow[] {
  const rows: CollectionRow[] = [];
  const walk = (list: CollectionNode[], depth: number): void => {
    for (const node of list) {
      const children = node.children ?? [];
      const hasChildren = children.length > 0;
      const expanded = !collapsed.has(node.id);
      rows.push({ node, depth, hasChildren, expanded });
      if (hasChildren && expanded) walk(children, depth + 1);
    }
  };
  walk(nodes, 0);
  return rows;
}

/** 树上所有集合的 id（用于判断「当前选中的集合删掉后还在不在」）。 */
export function collectCollectionIds(nodes: CollectionNode[]): Set<string> {
  const ids = new Set<string>();
  const walk = (list: CollectionNode[]): void => {
    for (const node of list) {
      ids.add(node.id);
      walk(node.children ?? []);
    }
  };
  walk(nodes);
  return ids;
}

/* ---------------- 拖拽落点（M1-3，2026-12-19） ----------------
 *
 * 拖文献到集合树上，有两种完全不同的动作：
 *   - 拖到某个集合节点 → **加入**这个集合（Zotero 口径：加到新集合不退出旧集合）；
 *   - 在某个集合的视图里拖到「全部文献」→ **移出**当前集合。
 *
 * 第二条件是「当前正看着一个集合」—— 在「全部文献」视图里拖到「全部文献」没有含义
 * （它本来就是全集），必须给一句明确的无操作提示，否则用户会反复试。
 */

/** 落点：某个集合节点，或「全部文献」这个树根。 */
export type CollectionDropTarget =
  | { kind: "collection"; id: string; name: string }
  | { kind: "all" };

export type CollectionDropVerdict =
  | { kind: "add"; collectionId: string }
  | { kind: "remove"; collectionId: string }
  | { kind: "noop"; reason: string };

/**
 * 判断这次拖放该做什么。
 *
 * @param hasDrag 当前有没有在拖文献（`dragging !== null`）
 * @param target 落点
 * @param activeCollectionId 当前选中的集合（空串 = 全部文献视图）
 */
export function judgeCollectionDrop(
  hasDrag: boolean,
  target: CollectionDropTarget,
  activeCollectionId: string,
): CollectionDropVerdict {
  if (!hasDrag) return { kind: "noop", reason: "没有正在拖动的文献" };
  if (target.kind === "collection") {
    return { kind: "add", collectionId: target.id };
  }
  if (activeCollectionId === "") {
    return {
      kind: "noop",
      reason: "先在左边选一个集合；在集合里把文献拖到「全部文献」才是移出集合",
    };
  }
  return { kind: "remove", collectionId: activeCollectionId };
}
