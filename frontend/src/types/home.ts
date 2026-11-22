/**
 * 首页的数据类型（2026-11-22 从 `HomeView.vue` 抽出）。
 *
 * `RawRecord` 是时间线的原料、`ActivityKind` 是它的七种来源。
 * 抽出来是因为 `useHomeStats` 要产出 `rawRecords`，类型留在 .vue 里没法被 .ts 导入。
 */

/** 时间线的七种来源。新增类型要同步改 `KIND_META`（显示名与去向）。 */
export type ActivityKind =
  | "doc"
  | "topic"
  | "idea"
  | "experiment"
  | "paper"
  | "submission"
  | "achievement";

/** 各列表里抽出来的原始条目，只保留拼时间线需要的三样。 */
export interface RawRecord {
  kind: ActivityKind;
  title: string;
  at: string;
}
