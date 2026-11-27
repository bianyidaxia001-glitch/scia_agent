/**
 * 相对时间：把 ISO 时间说成人话（"2 小时前"、"昨天"）。
 *
 * ## 为什么不用现成的库
 *
 * 只需要 6 档粒度，引入 dayjs 的 relativeTime 插件要多 2KB 加一个 locale 依赖。
 * 而首页这一处只关心「最近发生了什么」，精度到"小时/天"就够。
 *
 * ## 为什么"昨天"按自然日算，不按 24 小时
 *
 * 23:50 发生的事，第二天 08:00 看，按毫秒差是"8 小时前"——
 * 但人的直觉是"昨天"。所以跨过自然日边界就说"昨天"，
 * 这是日期文案与时间差的唯一分歧点，也是这个函数存在的理由。
 */

import { parseApiTime } from "@/utils/format";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** 把 ISO 字符串转成只保留年月日的数字，用于比较自然日 */
function dayStart(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

/**
 * @param iso 后端返回的 ISO 时间（可能带时区）
 * @param now 当前时间，测试时注入
 * @returns 人话时间；空值/非法值返回空串（调用方不必再判空）
 */
export function relativeTime(iso: string | null | undefined, now: Date = new Date()): string {
  if (typeof iso !== "string" || iso.trim() === "") {
    return "";
  }

  // 必须走 parseApiTime：后端返回无时区标记的 UTC，直接 new Date 会差 8 小时
  // （症状：刚发生的事显示成「8 小时前」）
  const at = parseApiTime(iso);
  const ms = at.getTime();
  if (Number.isNaN(ms)) {
    return "";
  }

  const diff = now.getTime() - ms;

  // 未来时间：时钟偏差或后端时区写错。不显示"-3 小时前"这种怪东西。
  if (diff < MINUTE) {
    return "刚刚";
  }
  if (diff < HOUR) {
    return `${Math.floor(diff / MINUTE)} 分钟前`;
  }

  // 自然日差：0 = 今天，1 = 昨天
  const dayGap = Math.round((dayStart(now) - dayStart(at)) / DAY);
  if (dayGap === 0) {
    return `${Math.floor(diff / HOUR)} 小时前`;
  }
  if (dayGap === 1) {
    return "昨天";
  }
  if (dayGap < 7) {
    return `${dayGap} 天前`;
  }
  if (dayGap < 30) {
    return `${Math.floor(dayGap / 7)} 周前`;
  }
  if (dayGap < 365) {
    return `${Math.floor(dayGap / 30)} 个月前`;
  }
  return `${Math.floor(dayGap / 365)} 年前`;
}
