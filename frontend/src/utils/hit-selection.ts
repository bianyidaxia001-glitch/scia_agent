/**
 * 检索命中批量勾选（C12）。
 *
 * 后端 `POST /api/v1/search/hits/import` 从 C11 之前就已经支持一次收
 * `hit_ids`（`min_length=1, max_length=100`），也做好了逐条去重、建分块、写审计。
 * 所以 C12 的缺口不在接口，而在**前端的勾选体验**：
 *
 * 1. `el-table` 的 `selection` 列是「当前这一屏的选中行」，`loadHits()` 一刷新
 *    或者翻一页，`@selection-change` 就回传空数组 —— 上一页勾的 8 条直接没了。
 * 2. 每次命中列表接口固定拉 20 条（`page_size=20`），而一次检索 50 条命中，
 *    想凑满 10 条就翻页，一翻页勾选状态清零，于是「勾 10 条一次导入」这个
 *    验收动作在旧代码里根本走不通。
 *
 * 这里的做法是把「勾中哪些」从表格的瞬时状态提升成**组件持有的集合**
 * （`Set<hit_id>`），表格只负责在渲染时把集合回灌成选中行。集合跨页、跨刷新
 * 都保留，退化成纯函数后可以直接单测。
 *
 * 三条口径，都是踩过的坑：
 *
 * - **只收可选的**：`library_duplicate=true` 的命中在文献库里已经有了，后端
 *   会把它放进 `skipped`。让它进集合只会让「已选 N 条」这个数字虚高，用户点
 *   导入后看到「创建 3 条、跳过 7 条」会以为出错。所以 `toggle` / `selectAll`
 *   一律把不可选的行过滤掉。
 * - **翻页不丢，但换 run 要清**：同一批命中只属于一个检索记录，换了 run 还留着
 *   旧 id 会带着跨 run 的命中一起提交。清空的责任放在调用点（`selectRun`）。
 * - **超上限要拦在前面**：后端 `max_length=100`，勾到第 101 条会在提交时 422。
 *   与其让用户点完按钮才看到红字，不如勾的时候就提示。
 *
 * 纯函数、不依赖 Vue，直接单测（`vitest` 的 `globals: false` 环境不需要挂载组件）。
 */

import type { SearchHit } from "@/types/api";

/** 与后端 `ImportHitsRequest.hit_ids` 的 `max_length` 对齐，改后端时这里要同步。 */
export const MAX_IMPORT_BATCH = 100;

/**
 * 单条命中能不能被勾选。
 *
 * 判据只有 `library_duplicate`：它是「检索那一刻文献库里就已有这篇」的标记，
 * 此时导入必然被去重跳过。注意**不要**顺手判 `state === "imported"`——
 * 手工导入过的命中 `state` 会变成 `imported`，但它本来就在库里，同样不该再勾；
 * 两者结果一致，而 `library_duplicate` 语义更准（它才是去重键命中的根因）。
 */
export function isSelectable(hit: Pick<SearchHit, "library_duplicate">): boolean {
  return hit.library_duplicate !== true;
}

/**
 * 切换一条命中的勾选，返回新集合。
 *
 * 返回新 Set 而不是原地改，是为了配合 Vue 的响应式：`ref(new Set())` 在
 * 原地 `add` 时不会触发依赖更新（引用没变），要么用 `shallowRef` + 手动
 * `triggerRef`，要么每次换引用。换引用最省心。
 */
export function toggleHit(
  selected: ReadonlySet<string>,
  hit: Pick<SearchHit, "id" | "library_duplicate">,
): Set<string> {
  const next = new Set(selected);
  if (!isSelectable(hit)) {
    next.delete(hit.id);
    return next;
  }
  if (next.has(hit.id)) {
    next.delete(hit.id);
  } else {
    next.add(hit.id);
  }
  return next;
}

/** 当前页里所有可勾选的命中。用于「全选本页」。 */
export function selectableIds(list: SearchHit[]): string[] {
  return list.filter(isSelectable).map((item) => item.id);
}

/**
 * 把本页可选命中整体加入集合（幂等）。
 *
 * 只做加法不做切换：用户点「全选本页」时意图明确是「这些我都要」，
 * 若做成 toggle，页面上已经勾了几条再点一次会把它们取消掉，反直觉。
 * 取消全选走 `deselectMany`。
 */
export function selectMany(selected: ReadonlySet<string>, ids: string[]): Set<string> {
  const next = new Set(selected);
  for (const id of ids) {
    next.add(id);
  }
  return next;
}

/** 把给定 id 从集合里移除（「取消全选本页」/ 导入成功后清理）。 */
export function deselectMany(selected: ReadonlySet<string>, ids: string[]): Set<string> {
  const next = new Set(selected);
  for (const id of ids) {
    next.delete(id);
  }
  return next;
}

export interface PageSelectionState {
  /** 本页可选条数。 */
  selectableCount: number;
  /** 本页已勾中的条数。 */
  selectedOnPage: number;
  /** 本页是否已全部勾中（本页无可选行时为 false，避免空表显示「已全选」）。 */
  allSelected: boolean;
  /** 表格的表头勾选框该是什么状态。 */
  headerIndeterminate: boolean;
  /** 本页可选但未被勾中的条数。 */
  missing: number;
}

/** 计算本页在当前集合下的勾选状态，供表头/按钮显示。 */
export function summarizePage(
  list: SearchHit[],
  selected: ReadonlySet<string>,
): PageSelectionState {
  const ids = selectableIds(list);
  const selectedOnPage = ids.filter((id) => selected.has(id)).length;
  const selectableCount = ids.length;
  return {
    selectableCount,
    selectedOnPage,
    allSelected: selectableCount > 0 && selectedOnPage === selectableCount,
    headerIndeterminate: selectedOnPage > 0 && selectedOnPage < selectableCount,
    missing: selectableCount - selectedOnPage,
  };
}

/** 提交前的集合整理结果。 */
export interface BatchPlan {
  /** 实际会提交的 id（保持集合迭代顺序）。 */
  ids: string[];
  /** 是否超过后端上限。超了就不要发请求。 */
  overflow: boolean;
  /** 上限。 */
  limit: number;
}

/**
 * 提交前把集合整理成请求体。
 *
 * 只做「转数组 + 判上限」，不动内容 —— 去重交给后端（它按 `build_dedup_key`
 * 判断，前端算不准，比如两篇 arXiv 预印本和正式版 DOI 不同但内容相同）。
 */
export function planBatch(selected: ReadonlySet<string>): BatchPlan {
  const ids = [...selected];
  return {
    ids,
    overflow: ids.length > MAX_IMPORT_BATCH,
    limit: MAX_IMPORT_BATCH,
  };
}

/**
 * 从后端返回的 `ImportHitsResult` 推断哪些 id 已经处理过，好从集合里清掉。
 *
 * 这里刻意**不做**「请求发出去就把集合清空」：导入是逐条 try 的，中途某条
 * 失败时后端仍会建出前面几条。请求一失败就清空集合，用户会丢失自己刚勾的
 * 选择；而按 `created` + `skipped` 回清，剩下的就恰好是真正没处理成的那些。
 * 拿不到结果（网络层抛错）时由调用点保留原集合。
 */
export function resolvedIds(result: {
  created: { id: string }[];
  skipped: { id: string }[];
}): string[] {
  // created 里是新建的 Document，其 id 与 hit id 不同，不能拿来比。
  // 只有 skipped 里的元素是 SearchHit，带原始 hit id。
  return result.skipped.map((item) => item.id);
}

/* ---------------- 命中列表分页（P4-㉔ 2026-11-26） ----------------

   原来 `page_size=100` + `page=1` 写死、分页条只有 `layout="total"`，
   命中超过 100 条时第 101 条起**永远拿不到** —— 界面显示"共 347 条"却没有
   任何翻页入口。这两个函数把"每页几条"和"一共几页"变成可测的纯逻辑。 */

/** 命中行高 48px、表头 44px（DOM 实测，1440×900）。
 *
 * 注意别用 64px：那是左栏「关键词组」表的行高，两张表行高不同。
 * 命中行会随标题换行变成 55–70px，所以分页条数按**基准 48px** 算再留余量。
 */
export const HIT_ROW_H = 48;
export const HIT_HEAD_H = 44;

/**
 * 按视口高度算每页条数。
 *
 * 检索页在 P1-⑧ 里是 **B 档（不许页面滚动）**，所以条数必须装进表格可用区，
 * 不能"一次多拉点省得翻页"。
 *
 * DOM 实测（标题锁单行后行高恒定 48px，表格体可用高度随视口变化）：
 *
 *   1440×900：表格体 224px → 224/48 = 4.67 → **4 行**（5 行=240 会溢出 16px）
 *   1280×800：表格体 124px → 124/48 = 2.58 → **2 行**（3 行=144 会溢出 20px）
 *
 * **计划表写的 5 行两种分辨率都装不下**。按 5 做会立刻出现表格内滚动条，
 * 用户得在表内滚才能看全本页 5 条 —— 比"每页 4 条、翻页看"更糟。
 *
 * 为什么 1280 只有 2 条：那个尺寸下 `.el-tab-pane` 只有 310px 高，
 * 工具栏本身就占 82px（8 个控件在 502px 宽里排成 2 行）。这是既有布局的挤压，
 * 与本次改动无关；要根治得让这一页在 <1360 时收成单列（属 P1-⑧ 范围）。
 *
 * 断点用 860 与 `ExperimentView.listPageSize` 一致。
 */
export function hitPageSizeFor(innerHeight: number): number {
  return innerHeight > 860 ? 4 : 2;
}

/** 总页数，最小 1（0 条结果也算 1 页，分页条才不会显示 "0/0"）。 */
export function lastPageOf(total: number, pageSize: number): number {
  if (pageSize <= 0) return 1;
  return Math.max(1, Math.ceil(total / pageSize));
}
