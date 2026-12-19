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
