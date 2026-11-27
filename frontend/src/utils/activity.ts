/**
 * 操作历史面板的纯逻辑（C2）。
 *
 * ## 为什么这些要抽出来
 *
 * 历史面板的核心难点不是渲染，是**把一条审计记录翻译成人话**：
 *
 * 1. 动作码 → 中文（已有 `AUDIT_ACTION_LABELS`，但要处理"映射里没有"的兜底）；
 * 2. `detail` 的结构**每个模块都不一样**（文献是 `title`、导出是 `bytes`、
 *    合并是 `merged_titles` 数组），要在不知道结构的情况下捞出一句最有用的摘要；
 * 3. 目标要能点：`target_type` + `target_id` → 前端路由，映射错了会跳 404。
 *
 * 这三件事写错了都不报错 —— 只是面板里出现空行、或者点进去 404。
 */

import type { ActivityItem } from "@/types/api";

/**
 * `target_type` → 前端路由。
 *
 * ## 为什么不是每个类型都能点
 *
 * 只有"页面支持按 id 直达某一条"的才给链接。其余（如 `document_set` 是一次
 * 导出涉及的集合、`graph` 是整张图）没有单条详情页 —— 硬造一个链接会让用户
 * 点进去看到一个列表页，而他以为会定位到那一条。
 *
 * **有明确去向才做成链接**，否则只显示文字（与 `PipelineTimeline` 的 readonly 同一判断）。
 */
const TARGET_ROUTES: Record<string, (id: string) => string> = {
  // 文献库没有 `?id=` 深链（列表页只有筛选参数），所以不带 id
  document: () => "/library",
  idea: () => "/ideas",
  topic_plan: () => "/topics",
  experiment: () => "/experiments",
  paper_draft: () => "/papers",
  paper: () => "/papers",
  submission: () => "/submissions",
  achievement: () => "/achievements",
  keyword_group: () => "/search",
};

export function targetRoute(targetType: string | null): string | null {
  if (!targetType) return null;
  return TARGET_ROUTES[targetType]?.(targetType) ?? null;
}

/**
 * 数量类字段 → 人话。
 *
 * ## 为什么不能直接拼键名（实测发现的）
 *
 * 第一版写的是 `` `${key} ${value}` ``，于是导出记录显示成 **「count 1」** ——
 * `document.dossier_export` 的 `detail` 里没有标题，只有
 * `{count, format, bytes}`。运维看得懂，学生看不懂。
 *
 * 键名是**程序员的词**，界面上必须是用户的话。
 *
 * ## 为什么最后还有一道"0 不显示"的闸
 *
 * `search.scheduled_run` 的 detail 是 `{result, sources, results, auto_imported}`，
 * 里面**没有**一个我们登记过的键。第一版的兜底"取第一个数字"于是取到了
 * `auto_imported: 0` —— 整行摘要就是一个 **「0」**，比不显示更糟：
 * 用户会以为"什么都没检到"，而实际上 `results.crossref` 是 50 条。
 *
 * 所以：**数字 0 不产生摘要。** 一条"0"的信息量约等于没有，
 * 而它带来的误解是实打实的。宁可整行不显示。
 */
const NUMBER_LABELS: Record<string, string> = {
  count: "涉及 {n} 项",
  samples: "{n} 条样本",
  bytes: "{n} 字节",
  chunks_after: "重建后 {n} 个分块",
  sections: "{n} 个章节",
  hits: "{n} 条命中",
  imported: "入库 {n} 篇",
  skipped: "跳过 {n} 篇",
  auto_imported: "自动入库 {n} 篇",
};

/**
 * 字符串类字段 → 人话（在没标题可用时）。
 *
 * `search.run` 的 detail 是 `{batch_id, query, ...}` —— 其中 **`query` 才是
 * 用户想看的**（"我当时搜的是什么"）。`batch_id` 是给程序员排查用的 uuid，
 * 显示出来只会占一行且没人看得懂。
 */
const TEXT_LABELS: Record<string, (value: string) => string> = {
  query: (value) => `检索式 ${value}`,
  format: (value) => `格式 ${value}`,
};

function numberText(key: string, value: number): string {
  const template = NUMBER_LABELS[key];
  if (template) return template.replace("{n}", String(value));
  // 未知键：只给数字，不把英文键名拼上去
  return String(value);
}

/**
 * 从 `detail` 里捞一句摘要。
 *
 * ## 为什么按固定顺序试而不是按 target_type 分支
 *
 * `detail` 是各业务模块自己塞的字典，**没有一个统一的 `summary` 字段**。
 * 按 `target_type` 分支要维护 8 套取法，而新增一个模块就漏一套。
 * 按"哪个键最像人话"依次试，对所有模块都工作。
 *
 * 顺序的原则：**标题 > 检索式 > 标题数组 > 数量。**
 * 「《激光熔覆工艺参数优化》」比「合并 3 篇」有用得多 ——
 * 后者用户看不出合了哪 3 篇。
 */
export function detailSummary(detail: Record<string, unknown> | null): string {
  if (!detail) return "";

  // 1) 单个标题类字段
  for (const key of ["title", "paper_title", "name", "filename", "canonical_name"]) {
    const value = detail[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }

  // 2) 检索式：`search.run` 里最有用的一条信息
  const query = detail["query"];
  if (typeof query === "string" && query.trim()) {
    const text = query.trim();
    // 检索式可能很长（布尔组合），截到一行放得下
    return text.length > 60 ? `检索式 ${text.slice(0, 60)}…` : `检索式 ${text}`;
  }

  // 3) 标题数组（文献合并的 `merged_titles`）：最多列两条，其余用「等 N 篇」收起
  for (const key of ["merged_titles", "titles", "entities"]) {
    const value = detail[key];
    if (Array.isArray(value) && value.length > 0) {
      const names = value.filter((item): item is string => typeof item === "string");
      if (names.length === 0) continue;
      if (names.length <= 2) return names.join("、");
      return `${names.slice(0, 2).join("、")} 等 ${names.length} 个`;
    }
  }

  // 4) 数量类字段：按 `NUMBER_LABELS` 翻译成中文，**0 不显示**
  for (const key of Object.keys(NUMBER_LABELS)) {
    const value = detail[key];
    if (typeof value === "number" && value !== 0) return numberText(key, value);
  }

  // 5) 其他登记过的文本字段（如 `format: docx`）
  for (const [key, render] of Object.entries(TEXT_LABELS)) {
    const value = detail[key];
    if (typeof value === "string" && value.trim()) return render(value.trim());
  }

  return "";
}

/** 结果的中文与色调。`failure` / `denied` 必须能被一眼看出来。 */
export function resultMeta(result: string): {
  label: string;
  tone: "ok" | "bad";
  hint: string;
} {
  if (result === "success") {
    return { label: "成功", tone: "ok", hint: "" };
  }
  if (result === "denied") {
    return { label: "被拒", tone: "bad", hint: "权限不足，这次操作没有执行" };
  }
  if (result === "failure") {
    return { label: "失败", tone: "bad", hint: "执行时报错，内容可能没有变化" };
  }
  // 后端加了新结果类型时原样显示，不要吞掉
  return { label: result, tone: "bad", hint: "" };
}

/**
 * 按自然日分组。
 *
 * ## 为什么按天而不是按"几分钟前"
 *
 * 相对时间（`3 分钟前`）适合"刚发生"，历史面板看的是"昨天/前天做了什么"。
 * 一天内的时间点仍然保留在行内，但分组标题用日期 —— 用户找的是"周三那次批量删除"。
 */
export interface DayGroup {
  /** 分组标题，如「今天」「2026-11-25」 */
  label: string;
  /** 稳定的 key（YYYY-MM-DD），用作 v-for 的 key */
  key: string;
  items: ActivityItem[];
}

/** 取本地日期串（YYYY-MM-DD）。不能用 `toISOString()` —— 那是 UTC，会差 8 小时。 */
function localDay(value: Date): string {
  const pad = (num: number): string => String(num).padStart(2, "0");
  return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}`;
}

/**
 * 分组。`now` 可注入，便于测试固定时间。
 *
 * 入参假定已按时间倒序（后端就是这么给的），这里**不重排** ——
 * 重排会让"同一天内的顺序"变成另一个人定的，而用户预期是"最新的在最上面"。
 */
export function groupByDay(items: ActivityItem[], now: Date = new Date()): DayGroup[] {
  const today = localDay(now);
  const yesterday = localDay(new Date(now.getTime() - 86_400_000));

  const groups: DayGroup[] = [];
  const index = new Map<string, DayGroup>();

  for (const item of items) {
    const parsed = new Date(item.created_at);
    // 解析失败时归到"更早"，而不是丢掉 —— 丢掉会让用户以为记录不存在
    const day = Number.isNaN(parsed.getTime()) ? "unknown" : localDay(parsed);
    const label =
      day === today ? "今天" : day === yesterday ? "昨天" : day === "unknown" ? "时间未知" : day;

    let group = index.get(day);
    if (!group) {
      group = { label, key: day, items: [] };
      index.set(day, group);
      groups.push(group);
    }
    group.items.push(item);
  }
  return groups;
}

/** 顶部统计句。`not_success > 0` 时才提失败的事，否则是多余信息。 */
export function summaryText(total: number, notSuccess: number): string {
  if (total === 0) return "";
  if (notSuccess === 0) return `共 ${total} 条记录`;
  return `共 ${total} 条，其中 ${notSuccess} 条没有成功`;
}
