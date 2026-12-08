/**
 * 九段科研流程：定义 + 状态推导（2026-11-27 从 `HomeView.vue` 与
 * `PipelineTimeline.vue` 抽出的纯函数；2026-12-08 加「综述」段）。
 *
 * ## 为什么要抽出来
 *
 * 这段逻辑原来内联在 `HomeView` 的 computed 里，有两个后果：
 *
 * 1. **没法单测**。而它恰好出过一个真 bug：8 段全部有数据时，
 *    最后一段被同时标成 `done` 和 `current`，顶部于是显示
 *    「第 8/8 步 · 已完成 7 步」—— 8 段都有数据却说只完成 7 步。
 *    修完之后**没有任何测试能防它复发**。
 * 2. **学生端和导师端各写一遍**，两处对"当前在第几步"的口径必须一致，
 *    否则同一个学生，导师看到「第 5 步」、学生自己看到「第 3 步」，
 *    会直接动摇信任。抽成一份就从"靠自觉保持一致"变成"结构上只能一致"。
 *
 * ## 状态只有三态，为什么不是四态
 *
 * `done` / `current` / `todo` 已经够表达"走过的 / 正在走的 / 还没走的"。
 * 有人会想加 `skipped`（前面没做后面做了），但这是**导航不是考核** ——
 * 标记"你跳过了选题"是在评判用户的路走法，而产品明确不催进度。
 * 所以跳跃的情况一律按"第一个未完成项 = current"处理，后面的都算 todo。
 */

/** 一段流程的固定定义。`label` 必须与侧栏菜单同名，否则用户看完时间轴找不到入口。 */
export interface PipelineStageDef {
  key: string;
  label: string;
  /** 默认去向；调用方可以整体覆盖（导师端所有段都指向同一个页面） */
  to: string;
}

/**
 * 九段的顺序与命名。**改动这里必须同时改侧栏菜单名**，
 * 否则"时间轴上叫 A、菜单里叫 B"，用户会以为点了会去别的地方。
 */
export const PIPELINE_STAGES: readonly PipelineStageDef[] = [
  { key: "search", label: "检索", to: "/search" },
  { key: "topic", label: "选题", to: "/topics" },
  { key: "reader", label: "精读", to: "/reader" },
  { key: "idea", label: "研究方案", to: "/ideas" },
  { key: "experiment", label: "实验", to: "/experiments" },
  /* 「综述」放在实验之后、论文之前（B6-1，2026-12-08）。
   *
   * 位置不是随便挑的：综述是**成稿段的第一份产出** ——
   * 先把别人的工作梳理成文，才谈得上写自己的。侧栏的「成稿」分组
   * 也是这个顺序（综述 / 论文 / 投稿 / 成果），两处必须一致，
   * 否则用户看完时间轴去侧栏找「综述」，要往下多看一行。
   *
   * 为什么不放在「精读」后面：精读还属于读文献阶段，
   * 而综述是**产出物**（有正文、能导出、能被引用）。放在产出侧才对。 */
  { key: "review", label: "综述", to: "/reviews" },
  { key: "paper", label: "论文", to: "/papers" },
  { key: "submit", label: "投稿", to: "/submissions" },
  { key: "achieve", label: "成果", to: "/achievements" },
] as const;

export type StageState = "done" | "current" | "todo";

export interface StageBadge {
  count: number;
  /** 读屏用的完整说明，如「3 篇草稿待定稿」 */
  hint: string;
}

/** 渲染一段需要的全部信息（组件只消费这个）。 */
export interface PipelineStage extends PipelineStageDef {
  /** 这一家有没有数据。移动端 `MobileProgress` 直接复用这个字段。 */
  done: boolean;
  state: StageState;
  badge?: number;
  badgeHint?: string;
}

/**
 * 由「每段是否完成」推出三态。
 *
 * 规则（三条，都有测试钉住）：
 * 1. 第一个未完成项 = `current`；
 * 2. 它之前 = `done`，它之后 = `todo`；
 * 3. **全部完成时全部 `done`，没有 `current`** —— 这一条是修 bug 得来的，
 *    不能回退成"停在最后一段"，否则 8 段有数据却显示"只完成 7 步"。
 */
export function deriveStates(doneFlags: readonly boolean[]): StageState[] {
  if (doneFlags.length === 0) return [];
  const firstUndone = doneFlags.findIndex((flag) => !flag);
  if (firstUndone === -1) return doneFlags.map(() => "done");
  return doneFlags.map((_, index) => {
    if (index < firstUndone) return "done";
    return index === firstUndone ? "current" : "todo";
  });
}

export interface BuildPipelineArgs {
  /** 每段有没有记录。缺省 / undefined 一律视为未完成（接口失败时不点亮）。 */
  done: Record<string, boolean | undefined>;
  /** 待办徽标。只给"有真实积压对象"的段，`count <= 0` 时忽略。 */
  badges?: Record<string, StageBadge | undefined>;
  /** 覆盖所有段的去向（导师端用：没有学生正文权限，全部指向工作台） */
  toOverride?: string;
}

/**
 * 组装九段。顺序、命名、三态、徽标一次算完。
 *
 * 徽标为什么只在 `count > 0` 时才带上：传 0 会让组件渲染一个「0」的圆点，
 * 而"0 项待办"不是一个有用的信息 —— 它只是占位。宁可不显示。
 */
export function buildPipeline(args: BuildPipelineArgs): PipelineStage[] {
  const { done, badges = {}, toOverride } = args;
  const doneFlags = PIPELINE_STAGES.map((stage) => done[stage.key] === true);
  const states = deriveStates(doneFlags);

  return PIPELINE_STAGES.map((stage, index) => {
    const badge = badges[stage.key];
    const hasBadge = badge !== undefined && badge.count > 0;
    return {
      key: stage.key,
      label: stage.label,
      to: toOverride ?? stage.to,
      done: doneFlags[index] === true,
      state: states[index] ?? "todo",
      ...(hasBadge ? { badge: badge.count, badgeHint: badge.hint } : {}),
    };
  });
}

/* ============================================================
 * 从「各项计数」推出九段完成情况
 * ============================================================
 *
 * ## 为什么这段要单独抽出来（2026-11-28 · B2）
 *
 * 同一套映射原来在 `HomeView.vue` 里写了两遍：一遍给学生自己（`flowSteps`），
 * 一遍给导师看的学生（`mentorPipelineStages`）。两遍的键名一致、语义一致，
 * 但**没有任何机制保证它们一致** —— 哪天给某段换了判定条件，只改一处，
 * 就会变成「同一个学生，学生自己看到第 5 步、导师看到第 3 步」。
 * 这种漂移在界面上看不出来，只会让人怀疑数据不准。
 *
 * 现在三处（学生首页、导师首页、导师工作台）都走这一个函数。
 *
 * ## 「检索」和「精读」为什么共用文献数
 *
 * 检索本身没有独立的产物表 —— 硬造一个「检索过几次」会在检索未使用时
 * 显示成"没做过检索但库里有文献"，反而更假。两段都以「库里有文献」为前提，
 * 这是刻意的一致，不是漏写。
 */
export interface StageCounts {
  document_count?: number | null;
  topic_count?: number | null;
  idea_count?: number | null;
  experiment_count?: number | null;
  /** 综述篇数（B6-1）。缺省按 0 —— 接口没返回时不该点亮那一段。 */
  review_count?: number | null;
  paper_count?: number | null;
  submission_count?: number | null;
  achievement_count?: number | null;
}

/** 计数 → 每段是否有记录。`undefined` / `null` 一律按 0（接口没返回时不该点亮）。 */
export function doneFlagsFromCounts(counts: StageCounts): Record<string, boolean> {
  const has = (value: number | null | undefined): boolean => (value ?? 0) > 0;
  const docs = has(counts.document_count);
  return {
    search: docs,
    reader: docs,
    topic: has(counts.topic_count),
    idea: has(counts.idea_count),
    experiment: has(counts.experiment_count),
    review: has(counts.review_count),
    paper: has(counts.paper_count),
    submit: has(counts.submission_count),
    achieve: has(counts.achievement_count),
  };
}
