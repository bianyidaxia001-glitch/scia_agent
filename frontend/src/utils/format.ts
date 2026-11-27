/** 展示层格式化工具。 */

/**
 * 把后端返回的时间串规范成**带时区标记**的 ISO 串。
 *
 * ## 为什么需要这一步（2026-11-27 修的真 bug）
 *
 * 后端把所有时间按 UTC 写库（`datetime.now(UTC)`，全仓 25 处），
 * 但 SQLite 驱动读回来是 **naive**（tzinfo 被丢掉），Pydantic 于是序列化成
 * `"2026-11-27T11:36:58.804604"` —— **没有 `Z` 也没有 `+08:00`**。
 *
 * 而 `new Date("2026-11-27T11:36:58")` 在 JS 里按**本地时间**解析。
 * 结果：实际是 UTC 11:36（本地 19:36），界面显示成 11:36，**整整差 8 小时**。
 *
 * 这个 bug 一直存在，只是在「上次检索」这种刚发生的事情上最容易被看出来。
 * 第一次被注意到是 2026-11-27 打开内置调度之后 —— 19:36 触发的一轮，
 * 页面写「上次检索 11:36」。
 *
 * ## 为什么修在展示层而不是后端
 *
 * 后端要修得给每个 `datetime` 字段加 `field_serializer`（几十个 schema），
 * 或者改全局 JSON 编码器（风险波及所有响应）。而前端只需在这一个函数里补一次，
 * 且事实清楚：**所有存库时间都是 UTC**（已核实：25 处写 UTC，
 * 少数 `datetime.now()` 只用于文件名与月份键，不进库）。
 *
 * 带标记的串原样放过，所以将来后端改成 ISO+Z 也不会双重加。
 */
export function withTimeZone(value: string): string {
  // 已有 Z / +08:00 / -05:00 这类标记就不要再补
  if (/[Zz]$|[+-]\d{2}:?\d{2}$/.test(value)) {
    return value;
  }
  return `${value}Z`;
}

/**
 * 解析后端返回的时间串为 Date。
 *
 * **所有解析后端时间的代码都该走这里**，不要直接 `new Date(iso)` ——
 * 后端返回的是无时区标记的 UTC，直接解析会差 8 小时（见 `withTimeZone` 的说明）。
 */
export function parseApiTime(value: string): Date {
  return new Date(withTimeZone(value));
}

/**
 * 距「现在」过了多少天（向下取整，最小 0；无法解析返回 null）。
 *
 * ## 为什么向下取整
 *
 * 这里回答的是「已经过去几天」，不是「差多远」。四舍五入会把 23 小时
 * 说成「1 天」、把 1.6 天说成「2 天」，拿它判「7 天没动」就会提前或延后一天报警。
 * 向下取整 + 边界用 `<=` 是唯一自洽的组合（见 `progress.ts` 的档位）。
 *
 * ## 为什么负数和 null 要分开处理
 *
 * - **负数**（客户端时钟比服务器快）夹成 0：界面上出现「-1 天前」只会让人怀疑系统；
 * - **null / 空串 / 解析不出来**返回 `null`，不返回 0 —— 0 会被读成
 *   「今天刚动过」，把"没有数据"说成"很活跃"，是最坏的一种错。
 */
export function daysBetween(
  value: string | null | undefined,
  now: number = Date.now(),
): number | null {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const time = parseApiTime(value).getTime();
  if (Number.isNaN(time)) {
    return null;
  }
  const days = Math.floor((now - time) / 86_400_000);
  return days < 0 ? 0 : days;
}

/** 将 ISO 时间格式化为 YYYY-MM-DD HH:mm:ss（本地时区）。 */
export function formatDateTime(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  const date = parseApiTime(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  const pad = (num: number): string => String(num).padStart(2, "0");
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  );
}
