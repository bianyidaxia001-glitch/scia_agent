/**
 * 保存状态的文案与判定（B1）。
 *
 * ## 为什么抽出来
 *
 * 这两个函数里有三处「看起来对但用户会误解」的取舍，抽成纯函数才能用测试钉住：
 *
 * 1. **`idle` 与 `saved` 要分开**。`idle` = 这次打开页面还没存过任何东西，
 *    该显示空白；`saved` = 刚存成功，要显示时间。若合并成「有 savedAt 就显示时间」，
 *    用户进页面第一眼就看到「已保存 21:32」—— 那是上次会话的时间，会误导他
 *    以为这一版是刚存的。
 * 2. **「有改动未保存」不能只写「未保存」**。后者在中文里容易被读成
 *    「保存失败了」，而它其实只是「还没到 800ms」。
 * 3. **`saving` 必须单独一档**。用户点了保存后如果看不到「保存中」，
 *    唯一能观察到的反馈是按钮转圈 —— 而按钮在手边，眼睛在正文。
 */

/** 保存状态。字符串而不是布尔：界面要区分这五种情形。 */
export type SaveState = "idle" | "dirty" | "saving" | "saved" | "error";

/**
 * 状态条要显示什么。
 *
 * @param state 当前状态
 * @param lastSavedAt 本次会话最近一次保存成功的时刻（`HH:MM`）；`null` 表示还没存过
 * @param readonly 参考文献章这类只读章节一律不显示（它没有保存这个概念）
 * @returns 空串表示不显示状态条
 */
export function saveStateText(
  state: SaveState,
  lastSavedAt: string | null,
  readonly = false,
): string {
  if (readonly) return "";
  switch (state) {
    case "saving":
      return "保存中…";
    case "error":
      return "保存失败";
    case "dirty":
      return "有改动未保存";
    case "saved":
      /* `saved` 但拿不到时间（理论上不该发生：置 saved 与写时间在同一处）
         —— 退化成「已保存」，不留 `null` 给用户看。 */
      return lastSavedAt === null ? "已保存" : `已保存 ${lastSavedAt}`;
    case "idle":
    default:
      /* **idle 不显示时间**。理由见文件头第 1 条：那是上次会话的时间。 */
      return "";
  }
}

/**
 * 保存成功后要不要清掉「有改动」标记。
 *
 * ## 这是自动保存里唯一会真丢数据的地方
 *
 * 保存请求发出时用的是**当时的**内容，但请求往返的几百毫秒里用户还在打字。
 * 若无条件清掉脏标记，「保存中打的那几个字」就被标成已保存 ——
 * 用户切走后那几个字没了，而界面上一直写着「已保存」。
 *
 * 判据只能是「内容在这一轮里有没有再变过」。
 *
 * @param currentContent 保存返回时编辑器里的内容
 * @param sentContent 发请求时那一刻的内容
 */
export function isStillDirty(currentContent: string, sentContent: string): boolean {
  return currentContent !== sentContent;
}

/**
 * 自动保存的防抖时长（毫秒）。
 *
 * ## 为什么是 800 而不是 300
 *
 * 300ms 是「搜索框联想」这类场景的常规值，目标是「看起来实时」。
 * 自动保存的目标不同：**停手时已经存了**。中途每一个中间态都存下来毫无价值，
 * 而且每存一次后端要拍一版快照（`paper_section_versions`）——
 * 800ms 能把「写一段话产生的版本数」从十几个降到一两个。
 *
 * 上限来自「最坏情况能接受丢多少」：0.8 秒 ≈ 半句话。
 */
export const AUTO_SAVE_DELAY_MS = 800;
