/**
 * 智能分类（B3-6）的纯逻辑。
 *
 * 抽出来的理由：三处判断错了都**不报错**，只有真点才看得出 ——
 * 高亮错（改完条件还亮着）、空条件被保存（侧栏多一条永不用的项）、
 * 摘要漏项（用户以为存的是 A，实际是 A+B）。三处都纯字符串/布尔比较，
 * 放这里就能直接锤。
 */

import type { SavedSearchQuery } from "@/types/api";

/**
 * 两个筛选条件是否等价。用于侧栏高亮：按**值**比，不按「上次点了哪个」。
 *
 * ## 漏比一个字段会怎样
 *
 * 高亮错。而且错法是「该掉的没掉」：用户点了「有全文」分类，再手动切到
 * 「仅摘要」，侧栏那条**还亮着** —— 他以为自己在看「有全文」，实际看的是
 * 「仅摘要」。不报错、不提示，只有对着侧栏数一遍才发现。
 * 所以每加一个筛选字段，这里必须同步。
 *
 * `year` 不参与比较：它是旧字段，新界面不产出（见 `types/api.ts` 的注释）。
 * 老分类若带 `year`，前端不会还原它，也不该因为「值还在但界面表达不了」
 * 就一直高亮不了。
 */
export function isSameQuery(a: SavedSearchQuery, b: SavedSearchQuery): boolean {
  return (
    a.q === b.q &&
    a.tag === b.tag &&
    a.starred === b.starred &&
    (a.has_file ?? null) === (b.has_file ?? null) &&
    (a.year_from ?? null) === (b.year_from ?? null) &&
    a.project_id === b.project_id &&
    a.sort === b.sort &&
    a.order === b.order
  );
}

/**
 * 条件是否「什么都没筛」。
 *
 * 排序**不算筛选**吗？算。用户点「按年份降序」是一种明确的视图偏好，
 * 存下来有意义（他可能就想每次回来都按年份看）。所以只有排序也算非空。
 */
export function isQueryEmpty(query: SavedSearchQuery): boolean {
  return (
    query.q === "" &&
    query.tag === "" &&
    !query.starred &&
    (query.has_file ?? null) === null &&
    (query.year_from ?? null) === null &&
    query.project_id === "" &&
    query.sort === ""
  );
}

/** 极简的项目形状（只要 id 与 name），避免把整个 ResearchProject 拖进来。 */
export interface ProjectLike {
  id: string;
  name: string;
}

/**
 * 一句话描述「这组条件筛的是什么」。
 *
 * 用在两个地方：保存对话框（确认存的是什么）、侧栏项的 `title`（悬停看细节）。
 * 两处用同一个函数，说法才不会漂。
 *
 * `project_id === "none"` 是「未分类」这个特殊值，不是真的项目 id ——
 * 拿它去 `projects` 里查会查不到，于是被误判成「方向已删除」。
 */
export function describeSavedQuery(
  query: SavedSearchQuery,
  projects: ProjectLike[],
): string {
  const parts: string[] = [];
  if (query.q) parts.push(`关键词「${query.q}」`);
  if (query.tag) parts.push(`学科「${query.tag}」`);
  if (query.starred) parts.push("星标");
  /* 全文这一项的措辞要和界面控件的选项一致（「有全文 / 仅摘要」）。
     写成「有附件 / 无附件」会让人以为在筛附件而不是全文 —— 而这两件事
     在本系统里恰好不同（附件表是双写的，判据以 `file_key` 为准）。 */
  if (query.has_file === true) parts.push("有全文");
  if (query.has_file === false) parts.push("仅摘要");
  if (query.year_from !== null && query.year_from !== undefined) {
    parts.push(`${query.year_from} 年及以后`);
  }
  // 旧字段：只有老数据会有，新界面不产出
  if (query.year !== null && query.year !== undefined) parts.push(`${query.year} 年`);
  if (query.project_id === "none") {
    parts.push("未分类");
  } else if (query.project_id !== "") {
    const project = projects.find((item) => item.id === query.project_id);
    parts.push(project ? `方向「${project.name}」` : "某个已删除的方向");
  }
  return parts.length > 0 ? parts.join(" · ") : "全部文献";
}
