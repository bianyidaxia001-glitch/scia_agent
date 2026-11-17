/**
 * 组会历史：历次汇报「讲了什么」要留下凭据，下次组会才能对比。
 *
 * ## 为什么存本地而不是后端
 *
 * 「这次讲哪几项」是学生自己当下的选择，不是团队的权威数据。
 * 后端要为此加一张表、一套权限、一组迁移，收益只是换台机器能看见 ——
 * 而组会汇报本来就是一个人在自己电脑前准备的。
 *
 * 真要跨设备，以后把这个模块换成接口即可（对外只暴露 load/save/diff）。
 *
 * ## 为什么要 diff 而不是只存列表
 *
 * 只存列表等于记流水账，看的时候还得自己比。学生真正想知道的是三件事：
 * - 这次比上次**多**讲了什么（新做出来的）
 * - 什么**一直在讲**（长期主线）
 * - 什么**这次没讲**（可能就是被漏掉的）
 *
 * 前两条让人踏实，第三条才是这个功能真正的价值：把「漏讲」从
 * 「想不起来」变成「看得见」。
 */

export interface MeetingItem {
  /** 分组：实验 / 论文 / 成果，与组会包的分组一致 */
  group: string;
  title: string;
}

export interface MeetingReport {
  id: string;
  /** 记录时间（ISO） */
  createdAt: string;
  /** 这次汇报覆盖的起点日期 YYYY-MM-DD，界面上叫「上次组会」 */
  since: string;
  items: MeetingItem[];
  /** 当时填进讲解稿的那段文字，用于「我当时是怎么说的」 */
  focus: string;
}

export const MEETING_REPORTS_KEY = "scia_meeting_reports";

/** 只留最近 12 次：一学期约 16 次组会，留一季度足够，再多也没人翻 */
export const MAX_REPORTS = 12;

/** 条目标识：分组 + 标题。同组同名视为同一条（标题就是学生的认知单位）。 */
function itemKey(item: MeetingItem): string {
  return `${item.group}\u0000${item.title.trim()}`;
}

function isMeetingItem(value: unknown): value is MeetingItem {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return typeof v.group === "string" && typeof v.title === "string";
}

/** 把任意外来值收成合法报告；结构不对就丢掉，宁可少一条也不要渲染出一堆 undefined */
function normalize(value: unknown): MeetingReport | null {
  if (typeof value !== "object" || value === null) return null;
  const v = value as Record<string, unknown>;
  if (typeof v.id !== "string" || typeof v.createdAt !== "string") return null;
  const items = Array.isArray(v.items) ? v.items.filter(isMeetingItem) : [];
  return {
    id: v.id,
    createdAt: v.createdAt,
    since: typeof v.since === "string" ? v.since : "",
    items,
    focus: typeof v.focus === "string" ? v.focus : "",
  };
}

/** 读取全部历史，最新在前。任何异常都降级成空数组 —— 组会前打不开抽屉比丢历史更糟。 */
export function loadReports(): MeetingReport[] {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(MEETING_REPORTS_KEY);
  } catch {
    return [];
  }
  if (raw === null || raw === "") return [];

  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) return [];

  return parsed
    .map(normalize)
    .filter((item): item is MeetingReport => item !== null)
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt))
    .slice(0, MAX_REPORTS);
}

/**
 * 写入一条报告。
 *
 * **同 `since` 视为同一次组会**，覆盖而不是追加：
 * 学生在组会前会反复调勾选，每调一次就多一条流水账，第二天打开全是重复项。
 */
export function saveReport(report: MeetingReport): MeetingReport[] {
  const rest = loadReports().filter((item) => item.since !== report.since);
  const next = [report, ...rest]
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt))
    .slice(0, MAX_REPORTS);

  try {
    window.localStorage.setItem(MEETING_REPORTS_KEY, JSON.stringify(next));
  } catch {
    // 存储满 / 隐私模式：本次仍返回合并后的结果，界面不至于白屏
  }
  return next;
}

export function clearReports(): void {
  try {
    window.localStorage.removeItem(MEETING_REPORTS_KEY);
  } catch {
    // 忽略：清不掉也不影响使用
  }
}

export interface ReportDiff {
  /** 这次新增的（上次没讲） */
  added: MeetingItem[];
  /** 两次都在讲 */
  kept: MeetingItem[];
  /** 上次讲了、这次没勾 */
  dropped: MeetingItem[];
}

/**
 * 两次汇报的差异。
 *
 * `prev` 为 null 时（第一次汇报）一律算新增 —— 第一次没有「对比」可言，
 * 界面该显示「第一次记录」而不是「新增 4 项」。
 */
export function diffReports(prev: MeetingReport | null, curr: MeetingReport): ReportDiff {
  if (prev === null) {
    return { added: [...curr.items], kept: [], dropped: [] };
  }

  const prevKeys = new Set(prev.items.map(itemKey));
  const currKeys = new Set(curr.items.map(itemKey));

  return {
    added: curr.items.filter((item) => !prevKeys.has(itemKey(item))),
    kept: curr.items.filter((item) => prevKeys.has(itemKey(item))),
    dropped: prev.items.filter((item) => !currKeys.has(itemKey(item))),
  };
}

/** 分组计数，用于列表行上那行「成果 2 · 论文 1」 */
export function groupCounts(items: MeetingItem[]): { group: string; count: number }[] {
  const map = new Map<string, number>();
  for (const item of items) {
    map.set(item.group, (map.get(item.group) ?? 0) + 1);
  }
  return [...map.entries()].map(([group, count]) => ({ group, count }));
}

/** 生成一条新记录的 id。时间戳 + 随机后缀，同一毫秒内连点也不会撞。 */
export function newReportId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}
