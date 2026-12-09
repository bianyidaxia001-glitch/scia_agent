/**
 * 服务端分页的三条规则（C3）。
 *
 * ## 为什么抽出来
 *
 * `/domain` 两张表在 2026-12-09 改成服务端分页后，每张表各写了一遍
 * 「算 offset / 算末页 / 越界回退」；`DomainGraphTab` 的实体表是第三遍。
 * 三处一模一样的 `Math.max(1, Math.ceil(total / PAGE_SIZE))`。
 *
 * 它们都错了也不会报错，只会**让用户看到空表格**：
 *
 * 1. **换筛选不回第 1 页** —— 停在第 3 页筛出 5 条，offset=40 → 空。
 *    用户看到的是「筛完什么都没了」，会以为筛选坏了（或库里真没数据）。
 * 2. **total 变小时当前页越界** —— 删掉数据 / 筛选收窄后同理，
 *    表格空白而分页器写着「第 12 / 3 页」。
 * 3. **`total === 0` 时末页算成 0** —— `Math.ceil(0 / 20) = 0`，
 *    回退到第 0 页，offset = -20。后端可能 422，也可能当成 0 静默返回第一页，
 *    于是「空结果」和「第一页」两件事在界面上长得一样。所以末页下限必须是 1。
 *
 * 这三条都是**算术**，抽出来就能直接锤；留在组件里只能靠真点。
 * 组件仍然负责调用（`reloadXxx` 里先 `page = 1` 再加载），这里只钉规则本身。
 */

/** 第 `page` 页（1 起）对应的 `offset`。页码非法时按第 1 页算，绝不返回负数。 */
export function pageOffset(page: number, pageSize: number): number {
  if (!Number.isFinite(page) || !Number.isFinite(pageSize) || pageSize <= 0) {
    return 0;
  }
  const safePage = Math.max(1, Math.floor(page));
  return (safePage - 1) * Math.floor(pageSize);
}

/**
 * 末页页码。**下限 1，不是 0。**
 *
 * `total = 0` 时返回 1：界面上的「第 1 页 / 共 0 条」是能看懂的，
 * 「第 0 页」配上 `offset = -20` 则会变成一次语义不明的请求。
 */
export function lastPageOf(total: number, pageSize: number): number {
  if (!Number.isFinite(total) || total <= 0) return 1;
  if (!Number.isFinite(pageSize) || pageSize <= 0) return 1;
  return Math.max(1, Math.ceil(total / pageSize));
}

/**
 * 越界回退：`page` 超过末页时返回末页，否则原样返回。
 *
 * 这是「当前页越界自动退末页」的判定本体。组件拿到 `total` 后调它，
 * 变了自己再拉一次 —— 返回 `null` 表示「不用重拉」。
 */
export function clampPageOrNull(
  page: number,
  total: number,
  pageSize: number,
): number | null {
  const last = lastPageOf(total, pageSize);
  const current = Math.max(1, Math.floor(Number.isFinite(page) ? page : 1));
  return current > last ? last : null;
}

/**
 * 换筛选时的页码。**恒为 1** —— 写成函数是为了让「为什么要回第 1 页」
 * 有一处注释可挂，而不是散落在每个 `reloadXxx` 里。
 *
 * 之所以不做「记住上次页码」：筛选一换，旧的页码**没有语义**。
 * 第 3 页是「旧条件下第 41–60 条」，新条件下这个区间不存在。
 */
export function pageAfterFilterChange(): number {
  return 1;
}
