/**
 * 进展信号：把「各项计数 + 最近记录时间」压成一句能让人采取行动的话（B2）。
 *
 * ## 解决什么
 *
 * 导师工作台原来只有一张「文献 / 选题 / 实验 + 最近活动」的表。数字都在，
 * 但导师看完还得自己在脑子里做三步推理：这个人多久没动了 → 他停在哪一步 →
 * 我该跟他聊什么。三十个学生就是九十步推理，于是实际上没人看这张表。
 *
 * 这个模块做第 1、2 步（多久没动 + 停在哪），第 3 步给出**一个**建议动作。
 *
 * ## 三条设计约束（不是审美，是产品原则）
 *
 * 1. **不做分数、不做排名**。产品明确"不催进度"，一旦出现分数或名次，
 *    导师会拿它当考核表，学生也会开始刷数字。所以这里只输出档位（四档）
 *    和一句事实描述，没有 0~100 分。
 * 2. **不用红色**。红色是"出事了"的语义，而"这个学生一个月没动静"
 *    有很多正当原因（考试周、生病、换课题）。所以最高档用灰，次高档用琥珀，
 *    "活跃"用中性蓝 —— 没有红黄绿三色评分。
 * 3. **事实与建议分开**。`hint` 是可核对的事实（"41 天没有新记录"），
 *    `suggest` 是有倾向的建议（"先跑最小可行的一组对照"）。
 *    混在一句里，导师就没法只信事实、自己下判断。
 *
 * ## 时钟为什么用"最近记录"而不是"最近活动"
 *
 * 后端的 `last_activity_at` 把登录也算作活动。于是「每天登录、一条记录不建」
 * 的学生会显示成活跃 —— 而那恰好是导师最该找的人。所以这里的主时钟是
 * `last_record_at`（只含文献/选题/实验）。登录时间只用来区分一种情况：
 * 「用过系统但没留下东西」和「账号建好就没动静」，这两句要说准。
 */

import { daysBetween } from "./format";

/**
 * 段数的中文写法（B6-1）。
 *
 * 只覆盖个位到二十：流水线不会到 21 段，写全表没有收益。
 * 超出表时退回阿拉伯数字 —— 显示成「21段」比崩溃好。
 */
const CN_STAGE_COUNT: Record<number, string> = {
  1: "一", 2: "两", 3: "三", 4: "四", 5: "五",
  6: "六", 7: "七", 8: "八", 9: "九", 10: "十",
};
import {
  buildPipeline,
  doneFlagsFromCounts,
  PIPELINE_STAGES,
  type StageCounts,
} from "./pipeline";

/**
 * 7 天：还会自己动的分界。
 *
 * 一周没碰文献/选题/实验，基本就是卡住了 —— 比这更短会把正常的"读文献周"
 * 判成停滞，比这更长又会漏掉需要早一点介入的人。
 */
export const ACTIVITY_WATCH_DAYS = 7;

/**
 * 30 天：已经不是"忙别的"能解释的分界。
 *
 * 一个月没有产出记录，通常意味着课题本身出了问题（做不下去 / 换方向 / 失去联系），
 * 而不是这一周有别的事。这一档才值得导师主动约。
 */
export const ACTIVITY_IDLE_DAYS = 30;

export type ActivityLevel = "active" | "watch" | "idle" | "empty";

/** 四档的中文名。与 `level` 一一对应，不在这里做任何"好/坏"评价。 */
export const ACTIVITY_LABEL: Record<ActivityLevel, string> = {
  active: "活跃",
  watch: "放缓",
  idle: "久未推进",
  empty: "尚无记录",
};

/**
 * 由「距最近一条记录的天数」定档。
 *
 * `null`（没有任何记录）单独成一档 `empty`，**不并进 `idle`**：
 * 「刚建的账号」和「两个月没动」是两件不同的事，导师的处理方式也不同
 * （前者要教怎么开始，后者要问是不是遇到困难）。
 */
export function activityLevel(days: number | null): ActivityLevel {
  if (days === null) {
    return "empty";
  }
  if (days <= ACTIVITY_WATCH_DAYS) {
    return "active";
  }
  if (days <= ACTIVITY_IDLE_DAYS) {
    return "watch";
  }
  return "idle";
}

/** 每段用哪个计数、怎么用中文说。不说「12 个检索」，说「12 篇文献」。 */
interface StageMetric {
  field: keyof StageCounts;
  unit: string;
  noun: string;
}

const STAGE_METRIC: Record<string, StageMetric> = {
  search: { field: "document_count", unit: "篇", noun: "文献" },
  reader: { field: "document_count", unit: "篇", noun: "文献" },
  topic: { field: "topic_count", unit: "个", noun: "选题方案" },
  idea: { field: "idea_count", unit: "个", noun: "研究方案" },
  experiment: { field: "experiment_count", unit: "条", noun: "实验记录" },
  review: { field: "review_count", unit: "篇", noun: "综述" },
  paper: { field: "paper_count", unit: "篇", noun: "论文" },
  submit: { field: "submission_count", unit: "条", noun: "投稿" },
  achieve: { field: "achievement_count", unit: "项", noun: "成果" },
};

/**
 * 停在某一级时，可以给的一条具体建议。
 *
 * 刻意都写成「可以做什么」而不是「你还没做什么」—— 后者是催，
 * 前者是帮忙。这一页的定位是「帮导师发现需要帮助的人」，不是排名。
 */
const STAGE_SUGGEST: Record<string, string> = {
  search: "先把检索词定下来，让库里有一批撑得住选题的文献",
  topic: "从已有文献里挑两三个切口，面谈时定一个能落地的",
  reader: "先把文献读完并做摘录，再谈往哪个方向做",
  idea: "把选题写成一句可验证的假设，看看现有数据够不够支撑",
  experiment: "先跑最小可行的一组对照，别一次把参数铺满",
  review: "把读过的文献按主题归堆，先写一版能看出脉络的综述",
  paper: "先把结论压成大纲，不必等数据完美才动笔",
  submit: "定好目标期刊，按它的要求倒排一版时间表",
  achieve: "把做过的东西整理成可复用成果（专利 / 软著 / 汇总报告）",
};

/**
 * 中文标签直接接，英文/数字标签补一个空格。
 *
 * 「IDR还没开始」挤在一起读着像错字，「选题 还没开始」又多一个空格。
 * 段名里只有 IDR 是纯拉丁字母，但规则写通用，将来加英文段名不用改这里。
 */
function joinCn(label: string): string {
  return /[A-Za-z0-9]$/.test(label) ? `${label} ` : label;
}

/**
 * 量词与名词的连接：中文名词紧接（「12 篇文献」），拉丁名词补空格（「2 个 IDR」）。
 *
 * 量词表里只有 IDR 是拉丁字母，但「2 个IDR」这种挤在一起的写法一眼就像排版错误，
 * 而补空格又会让「12 篇 文献」变得怪 —— 所以按名词首字符判，不按量词。
 */
function joinUnit(unit: string, noun: string): string {
  return /^[A-Za-z0-9]/.test(noun) ? `${unit} ${noun}` : `${unit}${noun}`;
}

export interface ProgressInput {
  counts: StageCounts;
  /** 最近一条产出记录的时间；`null` / 缺省 = 没有任何记录 */
  lastRecordAt?: string | null;
  /** 最近一次登录的时间。只用于区分「用过但没记录」和「完全没动静」 */
  lastActivityAt?: string | null;
  /** 基准时刻（毫秒）。默认 `Date.now()`；测试里注入固定值，避免时间漂移 */
  now?: number;
}

export interface ProgressSignal {
  level: ActivityLevel;
  /** 距最近一条记录的天数。`null` = 没有任何记录（不是 0） */
  days: number | null;
  /** 九段里已有记录的段数（0~9） */
  doneCount: number;
  /** 第一个没有记录的段；九段都有记录时为 `null` */
  breakStage: { key: string; label: string } | null;
  /** 可核对的事实，如「已有 12 篇文献，选题还没开始」 */
  hint: string;
  /** 一条建议动作；九段都有记录时为空串（没有下一步可指） */
  suggest: string;
}

/**
 * 主入口：计数 + 时间 → 档位 + 断点 + 一句话。
 *
 * 断点位置**复用 `buildPipeline` 的三态推导**，不另写一份"第一个未完成项"
 * 的逻辑 —— 那正是学生端时间轴与导师端判断会漂移的地方。
 */
export function progressSignal(input: ProgressInput): ProgressSignal {
  const stages = buildPipeline({ done: doneFlagsFromCounts(input.counts) });
  const doneCount = stages.filter((stage) => stage.done).length;
  const breakIndex = stages.findIndex((stage) => stage.state === "current");
  const days = daysBetween(input.lastRecordAt, input.now);
  const level = activityLevel(days);

  if (doneCount === 0) {
    // 一条记录都没有。这时候说"停在第 1 步"没有意义 —— 还没出发。
    const touched = (input.lastActivityAt ?? null) !== null;
    return {
      level,
      days,
      doneCount,
      breakStage: null,
      hint: touched ? "登录过，但还没有留下任何记录" : "账号还没有任何动作",
      suggest: STAGE_SUGGEST.search ?? "",
    };
  }

  if (breakIndex === -1) {
    return {
      level,
      days,
      doneCount,
      breakStage: null,
      // 中文数字，与 `PipelineTimeline` 的「九步都走完了」同一套写法。
      // 用阿拉伯数字（「9 段都有记录」）在中英混排里会显得比前后文更硬。
      hint: `${CN_STAGE_COUNT[PIPELINE_STAGES.length] ?? PIPELINE_STAGES.length}段都有记录`,
      suggest: "",
    };
  }

  const nextStage = PIPELINE_STAGES[breakIndex];
  const prevKey = breakIndex > 0 ? PIPELINE_STAGES[breakIndex - 1]?.key : undefined;
  const prevMetric = prevKey === undefined ? undefined : STAGE_METRIC[prevKey];
  const prevCount =
    prevMetric === undefined ? 0 : Number(input.counts[prevMetric.field] ?? 0);

  // 断点在第 1 段（没有文献）时不该说「已有 0 篇文献」—— 那是废话。
  const hint =
    prevMetric === undefined || prevCount === 0
      ? `还没有${STAGE_METRIC[nextStage?.key ?? ""]?.noun ?? "记录"}`
      : `已有 ${prevCount} ${joinUnit(prevMetric.unit, prevMetric.noun)}，${joinCn(nextStage?.label ?? "下一步")}还没开始`;

  return {
    level,
    days,
    doneCount,
    breakStage: nextStage === undefined ? null : { key: nextStage.key, label: nextStage.label },
    hint,
    suggest: (nextStage === undefined ? "" : STAGE_SUGGEST[nextStage.key]) ?? "",
  };
}

/* ============================================================
 * 排序
 * ============================================================
 *
 * ## 为什么抽成纯函数（2026-11-28 抓到的真 bug）
 *
 * 第一版在组件里写成 `list.sort((a,b) => daysOf(a) - daysOf(b))`，再用
 * `mode === "recent" ? list.reverse() : list` 区分两个方向。两处都错：
 *
 * - **「最久没动」成了升序**：11 天的排在 60 天前面，正好和这个排序的名字相反。
 *   截图里一眼能看出来（11 天在 60 天上面），但只跑类型检查与单测都不报错。
 * - **`reverse()` 把"没有记录"翻到了最前**：`null` 被映射成 `MAX_SAFE_INTEGER`
 *   才排到最后，一反转就跑到最前面 —— 于是「按最近有动静」时，
 *   最该被看到的那位学生占住了第一行。
 *
 * 教训：**两个方向共用一份"空值排最后"的约定时，不能用 reverse 取反**。
 * 现在两个方向各自显式处理 null，谁也不依赖另一方的实现。
 */
export type SortMode = "stale" | "recent" | "name";

export interface SortableRow {
  id: string;
  name: string;
  /** 距最近一条记录的天数；`null` = 没有任何记录 */
  days: number | null;
}

/**
 * 按模式排序（不改入参）。
 *
 * 三种模式的**空值位置都是最后**：没有任何记录的学生既不是"最久没动"，
 * 也不是"最近有动静"，它属于第三种状态，混进任何一端都会误导。
 */
export function sortRows<T extends SortableRow>(rows: readonly T[], mode: SortMode): T[] {
  const byName = (a: T, b: T): number => a.name.localeCompare(b.name, "zh-CN");

  const out = rows.slice();
  if (mode === "name") {
    return out.sort(byName);
  }

  return out.sort((a, b) => {
    // null 一律沉底：先比"是不是空"，两者都空或都不空时才比天数。
    if (a.days === null || b.days === null) {
      if (a.days === null && b.days === null) return byName(a, b);
      return a.days === null ? 1 : -1;
    }
    const diff = mode === "stale" ? b.days - a.days : a.days - b.days;
    return diff !== 0 ? diff : byName(a, b);
  });
}

/* ============================================================
 * 顶部关注摘要
 * ============================================================
 *
 * ## 为什么只数两档，不数三档
 *
 * `watch`（8~30 天）不列入：考试周、出差、集中读文献周都会落进这一档，
 * 报出来就是噪音 —— 而噪音会训练导师忽略这条摘要，等真有人的时候也不看了。
 *
 * `idle`（>30 天）与 `empty`（一条记录都没有）分开报，因为处理方式不同：
 * 前者要问"是不是做不下去"，后者要先教"怎么开始"（也可能是账号给了没用）。
 */
export interface AttentionSummary {
  idle: number;
  empty: number;
  total: number;
  /** 可以直接贴到界面上的一句话；`total === 0` 时为空串（整条不显示） */
  text: string;
}

export function attentionSummary(signals: Iterable<ProgressSignal>): AttentionSummary {
  let idle = 0;
  let empty = 0;
  for (const signal of signals) {
    if (signal.level === "idle") idle += 1;
    else if (signal.level === "empty") empty += 1;
  }
  const total = idle + empty;
  if (total === 0) {
    return { idle, empty, total, text: "" };
  }
  const parts: string[] = [];
  if (idle > 0) parts.push(`${idle} 位超过 ${ACTIVITY_IDLE_DAYS} 天没有新记录`);
  if (empty > 0) parts.push(`${empty} 位还没有留下记录`);
  return { idle, empty, total, text: `${total} 位可以先聊一句：${parts.join("，")}` };
}
