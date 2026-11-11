/**
 * 成果页的综述入口（C09）。
 *
 * 综述页 (`/reviews`) 原本挂在侧边栏「RAG 检索与综述」下，菜单已经隐藏，
 * 页面还留着 —— 而它的可溯源率（142/142 引用全部能追到原文片段）恰恰是本项目
 * 最能打的加分项，藏在三级菜单里没人会点。C09 就是把它提到成果页来，
 * 让人在「我这一天做出了什么」的地方顺手看见「我还生成过一份可溯源的综述」。
 *
 * 这里的函数只做两件事：
 *
 * 1. **汇总可溯源率**：`reviews` 表每条都记了 `citation_total` /
 *    `citation_traceable`，要把同一用户可见的多条综述合起来算一个总率，
 *    而不是拿最后一条充数 —— 分母不同时后者会误导。
 * 2. **诚实降级**：一条综述都没有时不要编「0.0%」，返回 `has_data=false`，
 *    让页面显示「还没有综述」并给出生成入口。零条数据下算出来的 0% 看起来
 *    像「全部不可溯源」，是反向误导。
 *
 * 纯函数、不依赖 Vue，直接单测。
 */

import type { Review } from "@/types/api";

/** 入口卡要展示的摘要。 */
export interface ReviewSummary {
  /** 可见综述条数。 */
  count: number;
  /** 引用总数（各条相加）。 */
  citationTotal: number;
  /** 可溯源引用数（各条相加）。 */
  citationTraceable: number;
  /** 总可溯源率（0~1）。无引用时 null —— 分母为 0 不能算成 0%。 */
  traceableRate: number | null;
  /** 涉及文献篇数的去重合计。 */
  documentTotal: number;
  /** 最近一条综述（按 created_at）。没有时为 null。 */
  latest: Review | null;
  /** 有没有数据可展示。false 时页面走空态，不渲染百分比。 */
  has_data: boolean;
}

/**
 * 汇总综述可溯源情况。
 *
 * 只统计 `status === "completed"` 且 `citation_total > 0` 的条目：
 * - 失败的综述 `citation_total` 是 0，混进分母会把整体可溯源率拉低，
 *   而那反映的是「生成失败」，不是「引用追溯能力差」；
 * - 生成中的条目还没有引用，同理。
 */
export function summarizeReviews(items: Review[]): ReviewSummary {
  const usable = items.filter(
    (item) => item.status === "completed" && item.citation_total > 0,
  );

  if (items.length === 0) {
    return {
      count: 0,
      citationTotal: 0,
      citationTraceable: 0,
      traceableRate: null,
      documentTotal: 0,
      latest: null,
      has_data: false,
    };
  }

  const citationTotal = usable.reduce((sum, item) => sum + item.citation_total, 0);
  const citationTraceable = usable.reduce((sum, item) => sum + item.citation_traceable, 0);

  const latest = items.reduce<Review | null>((acc, item) => {
    if (acc === null) {
      return item;
    }
    return new Date(item.created_at).getTime() > new Date(acc.created_at).getTime() ? item : acc;
  }, null);

  return {
    count: items.length,
    citationTotal,
    citationTraceable,
    // 分母为 0（有综述但都没引用）时给 null，不硬算成 0%
    traceableRate: citationTotal > 0 ? citationTraceable / citationTotal : null,
    documentTotal: usable.reduce((sum, item) => sum + item.document_count, 0),
    latest,
    has_data: usable.length > 0,
  };
}

/**
 * 入口卡的百分比文案。
 *
 * 不写成 `100%` 是因为 142/142 这种「全中」在页面上更需要被看见，
 * 显示成 `142/142（100%）` 比单给一个 `100%` 更难被当成四舍五入的巧合。
 */
export function formatTraceable(summary: ReviewSummary): string {
  if (summary.citationTotal === 0 || summary.traceableRate === null) {
    return "暂无可核验引用";
  }
  const percent = Math.round(summary.traceableRate * 1000) / 10;
  return `${summary.citationTraceable}/${summary.citationTotal}（${percent}%）`;
}

/** 入口卡的副标题：说明这条链路到底是什么，别让人以为是个空壳按钮。 */
export function describeEntry(summary: ReviewSummary): string {
  if (!summary.has_data) {
    return "还没有生成过综述。综述会把文献库里的片段按主题组织成一篇带引用的文章，每条引用都能点回原文片段。";
  }
  return `已生成 ${summary.count} 篇综述，覆盖 ${summary.documentTotal} 篇文献；引用 ${formatTraceable(summary)} 能在原文里核到出处。`;
}
