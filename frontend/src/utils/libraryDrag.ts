/**
 * 拖拽归类的纯逻辑（C4）。
 *
 * ## 为什么要抽出「能不能落到这里」的判断
 *
 * 三个判断错了都**不报错**，只是拖拽手感诡异：
 *
 * 1. **拖的是没选中的行** —— 用户拖第 3 行去「材料」，结果把之前选的 5 篇
 *    一起挪走了。这是最坏的：一次误操作改 6 篇。
 * 2. **落到当前所属方向** —— 拖回原处，发一次请求、改一次 `updated_at`、
 *    还弹一句「已把 1 篇移到材料」，而什么都没变。
 * 3. **落到「全部」** —— 那是个筛选项不是方向，语义上无处可落。
 *    但用户会试着拖（它在同一列表里），所以要给一个明确的无操作反馈而不是静默。
 *
 * 这三条都是纯判断，放这里就能直接锤。
 */

import type { DocumentItem } from "@/types/api";

/** 拖拽载荷：从表格行带出去的数据。 */
export interface DragPayload {
  /** 要移动的文献 id（可能是多篇：用户先勾选了几篇再拖其中一行） */
  ids: string[];
  /** 被拖动那一行的 id（用于「拖的是没选中的行」这条判定） */
  sourceId: string;
  /** 展示文案：「1 篇」或「3 篇」 */
  label: string;
}

/** 可落区（左轴的方向节点）。 */
export interface DropTarget {
  /** 目标方向 id；`""` = 未分类，`"__all__"` = 「全部」这个筛选项 */
  projectId: string;
  name: string;
}

/** 落点判定结果。 */
export type DropVerdict =
  | { kind: "move"; projectId: string | null }
  | { kind: "noop"; reason: string };

/**
 * 被拖动的行是否在已选集合里。
 *
 * ## 为什么这条决定「拖几篇」
 *
 * 用户先用复选框勾了 5 篇，然后按住其中一行拖 —— 他期待 5 篇一起走。
 * 但若他勾了 5 篇后**改主意**，想只拖另一行（未勾选的第 8 行），
 * 按行的拖拽必须只搬第 8 行。
 *
 * 判据是「被拖的那一行在不在选中集里」：
 * - 在 → 拖整个选中集（多篇）
 * - 不在 → 只拖这一行（**不动之前的勾选**，用户的勾选是他的资产）
 */
export function isDraggingSelection(payload: DragPayload): boolean {
  return payload.ids.length > 1 && payload.ids.includes(payload.sourceId);
}

/** 这次拖拽实际会移动几篇。 */
export function moveCount(payload: DragPayload): number {
  return isDraggingSelection(payload) ? payload.ids.length : 1;
}

/** 这次拖拽实际要提交的 id 列表。 */
export function moveIds(payload: DragPayload): string[] {
  return isDraggingSelection(payload) ? payload.ids : [payload.sourceId];
}

/**
 * 判断能不能落到这个目标上。
 *
 * @param payload 拖拽载荷
 * @param target 落点
 * @param currentProjectId 被拖动那一行**当前**所属方向（`null` = 未分类）
 */
export function judgeDrop(
  payload: DragPayload,
  target: DropTarget,
  currentProjectId: string | null,
): DropVerdict {
  // 「全部」是个筛选项，不是方向。明确拒绝而不是静默 —— 用户会试，要给一句话
  if (target.projectId === "__all__") {
    return { kind: "noop", reason: "「全部」是一个筛选项，不能把文献拖到这里" };
  }

  const targetId = target.projectId === "" ? null : target.projectId;

  /* 单篇：能确定它已经在目标方向，就明确说「已经在里面了」。
     这一条防止「拖回原处」也发一次请求、弹一句「已移到材料」而什么都没变。 */
  if (moveCount(payload) === 1) {
    if (currentProjectId === targetId) {
      return { kind: "noop", reason: `这一篇已经在「${target.name}」里了` };
    }
    return { kind: "move", projectId: targetId };
  }

  /* 多篇：**一律提交**，不做「全部都已在目标方向」的判空。
   *
   * 为什么不做：前端只知道被拖那一行的当前归属（`currentProjectId` 是从
   * 当前页的行数据取的）。选中集里其余的几篇可能在别的页、或已被别人改过归属，
   * 前端手里的信息不足以判断。猜一个「都在了」然后什么都不做，
   * 会让那几篇永远归不过去 —— 而用户看到的是「拖了但没反应」。
   *
   * 后端 `batch_assign` 是幂等的（已经在该方向的记 skipped），所以多提交一次
   * 最坏结果是 `skipped` 计数大于 0，消息里会体现。 */
  return { kind: "move", projectId: targetId };
}

/**
 * 拖拽时给行加的数据属性。
 *
 * ## 为什么用 `dataTransfer.setData` 而不是模块级变量
 *
 * 模块级变量在**跨 iframe / 多标签页**时会串，而且拖拽被取消时不会自动清。
 * `dataTransfer` 由浏览器管理生命周期，`dragover` 阶段还能读（`getData` 只在
 * `drop` 阶段可读，所以 `dragover` 里不能靠它判断「拖的是什么」——
 * 所以「能不能落」的判断要在 `dragstart` 时就算好，写进 `effectAllowed`）。
 */
export const DRAG_MIME = "application/x-scia-documents";

/** 把载荷序列化成 `dataTransfer` 能存的字符串。 */
export function serializePayload(payload: DragPayload): string {
  return JSON.stringify({ ids: payload.ids, sourceId: payload.sourceId, label: payload.label });
}

/** 从 `dataTransfer` 读回载荷。读不出返回 null（外部拖进来的文件等）。 */
export function parsePayload(raw: string): DragPayload | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<DragPayload>;
    if (!Array.isArray(parsed.ids) || typeof parsed.sourceId !== "string") return null;
    return {
      ids: parsed.ids.filter((id): id is string => typeof id === "string"),
      sourceId: parsed.sourceId,
      label: typeof parsed.label === "string" ? parsed.label : "1 篇",
    };
  } catch {
    return null;
  }
}

/** 从一行文献构造拖拽载荷。 */
export function payloadForRow(
  row: DocumentItem,
  selectedIds: string[],
): DragPayload {
  const inSelection = selectedIds.includes(row.id);
  const ids = inSelection ? [...selectedIds] : [row.id];
  return {
    ids,
    sourceId: row.id,
    label: ids.length > 1 ? `${ids.length} 篇` : "1 篇",
  };
}
