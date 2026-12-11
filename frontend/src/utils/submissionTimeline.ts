/**
 * 投稿状态时间线（E1）。
 *
 * 后端 `status_history` 是**正序追加**的 JSON 数组（每次流转 push 一条）。
 * 时间线要倒序展示 —— 用户打开台账第一眼要看的永远是「最近发生了什么」，
 * 而不是「两个月前建记录」。
 *
 * 三件事在这里做，不放在组件里：
 * 1. 排序（相信数据但验证：手工改过库的记录顺序可能是乱的）；
 * 2. 换算「投稿后第 N 天」—— 这是时间线真正有价值的信息，
 *    光有时间戳看不出「外审卡了 40 天」；
 * 3. 相邻两节点间隔（「外审中持续 12 天」比两个绝对时间好读得多）。
 *
 * 纯函数、无 Vue 依赖，可直接单测。
 */

import type { SubmissionEvent } from "@/types/research";
import { parseApiTime } from "@/utils/format";

const DAY_MS = 86_400_000;

/** 时间线上的一个节点。 */
export interface TimelineNode {
  /** 发生时间（ISO 原样保留，格式化交给 formatDateTime） */
  at: string;
  /** 变更后的状态 key；`null` 只出现在「创建」占位节点上 */
  status: string | null;
  /** 状态中文名；创建节点为「（新建）」 */
  label: string;
  /** 从哪个状态来的；`null` = 起始 */
  from: string | null;
  /** 本条备注 */
  note: string | null;
  /** 投稿后第几天（1 起）。未投稿（draft）或早于投稿时间为 null */
  dayOffset: number | null;
  /** 距上一个节点多少天。首条为 null */
  daysSincePrevious: number | null;
  /** 是否最新一条（用于高亮） */
  latest: boolean;
}

function parse(value: string | null | undefined): number | null {
  if (!value) return null;
  // 必须走 parseApiTime：`submitted_at` 从库里取出来是**无时区**串
  // （`2026-11-11T04:57:35`，语义是 UTC），而 `status_history[].at` 带 `+00:00`。
  // 直接 `new Date()` 会把前者的 04:57 当本地 04:57 解析，整体偏 8 小时，
  // 表现为「第 N 天」多算 1–2 天 —— 且不会报任何错。
  const ms = parseApiTime(value).getTime();
  return Number.isNaN(ms) ? null : ms;
}

/** 天数差，向下取整，负数截到 0。 */
function diffDays(fromMs: number, toMs: number): number {
  return Math.max(0, Math.floor((toMs - fromMs) / DAY_MS));
}

/**
 * 把 `status_history` 变成倒序时间线。
 *
 * @param history 后端给的流转历史（正序追加，但不假设）
 * @param submittedAt 投稿时间。为 null（草稿）时不计算「第 N 天」——
 *   不假设投稿日期，也不拿 created_at 顶替，那会显示一个假的「已投 30 天」。
 * @param labels 状态 key → 中文名
 */
export function buildTimeline(
  history: SubmissionEvent[] | null | undefined,
  submittedAt: string | null | undefined,
  labels: Record<string, string>,
): TimelineNode[] {
  const events = (history ?? [])
    .map((event) => ({ event, ms: parse(event.at) }))
    // 时间戳坏掉的条目丢掉：排序时它没有位置，留着会插在随机的地方
    .filter((row): row is { event: SubmissionEvent; ms: number } => row.ms !== null)
    .sort((a, b) => a.ms - b.ms);

  const submittedMs = parse(submittedAt);

  // 先按正序算「距上一条多少天」「第几天」，再整体反转，
  // 这样每个节点的间隔是「到前一个节点」而不是「到后一个节点」。
  const forward: TimelineNode[] = events.map((row, index) => {
    const prev = index > 0 ? events[index - 1].ms : null;
    return {
      at: row.event.at,
      status: row.event.to,
      label: labels[row.event.to] ?? row.event.to,
      from: row.event.from ?? null,
      note: row.event.note ?? null,
      // 投稿当天记为第 1 天。记成「第 0 天」的话，用户看到「投稿 · 第 0 天」
      // 会以为哪里算错了。
      dayOffset:
        submittedMs !== null && row.ms >= submittedMs
          ? diffDays(submittedMs, row.ms) + 1
          : null,
      daysSincePrevious: prev === null ? null : diffDays(prev, row.ms),
      latest: false,
    };
  });

  const reversed = forward.reverse();
  if (reversed.length > 0) reversed[0].latest = true;
  return reversed;
}

/**
 * 折叠状态下的一行摘要：「外审中 · 12 天前」。
 *
 * 卡片默认折叠时间线（20 张卡片全展开会把页面撑爆），
 * 但「最近一次变更」必须不点就看得见 —— 否则折叠等于藏起来。
 */
export function latestHeadline(
  timeline: TimelineNode[],
  now: number = Date.now(),
): string {
  if (timeline.length === 0) return "";
  const head = timeline[0];
  const label = head.label;

  const atMs = parse(head.at);
  if (atMs === null) return label;

  const days = diffDays(atMs, now);
  if (days === 0) return `${label} · 今天`;
  if (days === 1) return `${label} · 昨天`;
  return `${label} · ${days} 天前`;
}
