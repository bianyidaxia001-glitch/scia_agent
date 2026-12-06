/**
 * 文献列表排序的纯逻辑（B3-2）。
 *
 * ## 为什么抽出来
 *
 * 表头用 `sortable="custom"`，前端只做一件事：把 el-table 的 `sort-change`
 * 翻译成后端认的 `?sort=&order=`。三种错法都不报错、只有真点表头才看得出：
 *
 * 1. `ascending` / `descending` 与 `asc` / `desc` 混着用（后端只认后者）；
 * 2. 三态的 `null` 没处理 —— 收了排序却不清 `prop`，「取消排序」变成
 *    「按这一列再排一次」，与用户意图相反；
 * 3. `sort` 为空时还带着 `order` —— 后端会收到一个孤立参数，虽然被忽略，
 *    但 URL 上看着像「正在排序」。
 */

import type { DocumentSortField, SortOrder } from "@/types/api";

/** 内部排序状态。`sort: ""` = 默认顺序（星标优先 + 入库时间倒序）。 */
export interface SortState {
  sort: DocumentSortField | "";
  order: SortOrder;
}

/** el-table `sort-change` 事件的形状（只取用到的两个字段）。 */
export interface SortChangePayload {
  prop: string | null;
  order: string | null;
}

/** 后端白名单。与 `backend/app/services/document_sort.py` 的 `SortField` 必须一致。 */
const SORTABLE: readonly DocumentSortField[] = ["created_at", "year", "title", "venue"];

/** 内部状态 → 查询参数。没有排序时**两个都不传**。 */
export function listQueryFrom(state: SortState): {
  sort: DocumentSortField | undefined;
  order: SortOrder | undefined;
} {
  if (state.sort === "") {
    return { sort: undefined, order: undefined };
  }
  return { sort: state.sort, order: state.order };
}

/**
 * el-table 的 `sort-change` → 内部状态。
 *
 * 三态是 `ascending → descending → null`。`null` 表示「取消排序」，
 * 必须回到默认顺序：默认顺序里带**星标置顶**，与任何单字段排序都不同，
 * 所以不能退化成「按这一列再排一次」。
 */
export function sortStateOf(payload: SortChangePayload): SortState {
  if (payload.prop === null || payload.order === null) {
    return { sort: "", order: "asc" };
  }
  if (!SORTABLE.includes(payload.prop as DocumentSortField)) {
    // 后端也做白名单（非法值退回默认顺序）。前端也挡一道：
    // 否则 URL 上会出现一个后端不认的 sort，用户分享链接后看到的顺序与预期不符
    return { sort: "", order: "asc" };
  }
  return {
    sort: payload.prop as DocumentSortField,
    order: payload.order === "descending" ? "desc" : "asc",
  };
}
