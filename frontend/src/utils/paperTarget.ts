/**
 * 目标字数进度（B4）。
 *
 * ## 为什么「超额」要单独一个状态
 *
 * 达到 100% 之后进度条不该继续涨（视觉上会溢出/变色），而用户还需要知道
 * 「超了多少」—— 那正是投稿时最常被卡的一条（期刊有字数上限）。
 * 所以返回 `ratio`（夹到 0–1，给进度条）与 `over`（超出多少字，给文字）。
 *
 * ## 为什么没有目标时返回 null 而不是 0
 *
 * `ratio = 0` 会画出一条空进度条 —— 看起来像「一个字都没写」。
 * 而实际情况是「作者没设目标」，那时**不该显示进度条**。
 * 这个区别只能在返回值上表达（`null` vs 数字）。
 */

export interface TargetProgress {
  /** 进度条比例，夹在 0–1 */
  ratio: number;
  /** 百分比（取整，可能 > 100） */
  percent: number;
  /** 距目标还差多少字；已达成时为 0 */
  remaining: number;
  /** 超出多少字；未超出时为 0 */
  over: number;
  /** 是否已达成 */
  reached: boolean;
}

/**
 * 算进度。
 *
 * @param chars 当前正文字数
 * @param target 目标字数；`null` / 0 / 负数都视为「未设定」，返回 `null`
 */
export function targetProgress(
  chars: number,
  target: number | null | undefined,
): TargetProgress | null {
  /* 目标 <= 0 视为未设定。
     `target = 0` 在界面上是「恒满的进度条」，那不是一个有意义的状态 ——
     而它可能是旧数据或误输入带进来的，所以在这里一并挡掉，
     而不是要求所有调用方先判一遍。 */
  if (target === null || target === undefined || !Number.isFinite(target) || target <= 0) {
    return null;
  }
  const safeChars = Number.isFinite(chars) && chars > 0 ? chars : 0;
  const percent = Math.round((safeChars / target) * 100);
  return {
    ratio: Math.min(1, Math.max(0, safeChars / target)),
    percent,
    remaining: Math.max(0, target - safeChars),
    over: Math.max(0, safeChars - target),
    reached: safeChars >= target,
  };
}

/** 千分位。`12340` → `12,340`，用于「12,340 / 15,000 字」这种显示。 */
export function withThousands(value: number): string {
  return Math.round(value).toLocaleString("en-US");
}
