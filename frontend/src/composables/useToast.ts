/**
 * toast 去重（B2-20，2026-12-04）。
 *
 * ## 为什么需要它
 *
 * 项目里有 530 处 `ElMessage`。真实场景下它们会**叠成一摞**：
 *
 * - 「刷新」按钮连点 5 次 → 5 条「已刷新」，把页面盖住
 * - 一次批量操作里 3 个请求都失败 → 3 条一模一样的错误
 * - 轮询任务的浮窗 + 页面各自的失败提示 → 同一条错在两个位置各弹一次
 *
 * 用户看到 5 条相同消息，第一反应是「是不是点了 5 次都生效了」——
 * 而实际只生效一次。**重复提示会让人误判操作结果**。
 *
 * ## 去重键为什么是「内容 + 类型」而不是只内容
 *
 * 如果只用内容：`ElMessage.success("已保存")` 与 `ElMessage.error("已保存")`
 * 会被判成同一条 —— 后者的失败提示被前者吞掉，用户以为保存成功了。
 * 这是**比重复更严重**的错误（把失败伪装成成功）。
 *
 * 反过来也不行：只按类型去重会把「已保存」和「已删除」合并成一条。
 *
 * ## 为什么是 2 秒
 *
 * 实测 `ElMessage` 默认 duration 是 3 秒。去重窗口比它短，
 * 能让「连点」被吃掉，又不会让「隔了两秒的第二次真实操作」被误吞。
 * 窗口设成 5 秒（> duration）的问题是：用户看到提示消失后再操作一次，
 * 那次操作的真实反馈也会被吃掉 —— 看起来像「点了没反应」。
 *
 * ## 为什么按 key 记时间戳而不是用 Set 累加
 *
 * 用 Set 的话，消息展示期内不能重复、但展示结束后也不会清理（除非挂 timer）。
 * 记时间戳是无状态的：每次比较当前时间与上次时间，过期自然失效，
 * 不需要清理逻辑，也不会有 timer 泄漏。
 */

import { ElMessage, ElMessageBox } from "element-plus";

/** 去重窗口（毫秒）。理由见模块 docstring。 */
export const DEDUPE_WINDOW = 2000;

/** `内容|类型` → 上次展示的时间戳。模块级，跨组件共享。 */
const lastShown = new Map<string, number>();

export type ToastType = "success" | "error" | "warning" | "info";

function keyOf(content: string, type: ToastType): string {
  return `${type}\u0000${content}`;
}

/**
 * 内部：判断这次该不该弹。**导出是为了单测能直接验窗口行为**，
 * 业务代码不要直接调它。
 */
export function shouldShow(
  content: string,
  type: ToastType,
  now = Date.now(),
): boolean {
  const key = keyOf(content, type);
  const previous = lastShown.get(key);
  if (previous !== undefined && now - previous < DEDUPE_WINDOW) {
    return false;
  }
  lastShown.set(key, now);
  return true;
}

/** 仅供测试：清空去重记录，让用例之间互不影响。 */
export function __resetToastDedupe(): void {
  lastShown.clear();
}

interface ShowOptions {
  /** 展示时长，默认沿用 Element Plus 的 3000 */
  duration?: number;
  /** 跳过去重。用于「必须让用户看到」的场合（如首次进入的错误）*/
  force?: boolean;
}

function show(
  type: ToastType,
  content: string,
  options: ShowOptions = {},
): void {
  if (!options.force && !shouldShow(content, type)) {
    return;
  }
  const payload: { message: string; duration?: number } = { message: content };
  if (options.duration !== undefined) {
    payload.duration = options.duration;
  }
  ElMessage({ ...payload, type });
}

/**
 * 去重后的 toast。
 *
 * 用法与 `ElMessage.success(...)` 一一对应，只是把 `ElMessage.xxx(msg)` 换成
 * `toast.success(msg)`：
 *
 * ```ts
 * import { toast } from "@/composables/useToast";
 * toast.success("已保存");
 * toast.error("保存失败");
 * toast.success("已删除", { force: true });   // 必须让用户看到
 * ```
 */
export const toast = {
  success: (content: string, options?: ShowOptions): void =>
    show("success", content, options),
  error: (content: string, options?: ShowOptions): void =>
    show("error", content, options),
  warning: (content: string, options?: ShowOptions): void =>
    show("warning", content, options),
  info: (content: string, options?: ShowOptions): void =>
    show("info", content, options),
};

/**
 * 去重后的确认框。
 *
 * 为什么连确认框也要去重：双击「删除」会弹两个确认框，
 * 两个都点确定就删两次 —— 第二次报「不存在」。
 * 同一个确认文案在 2 秒内只弹第一个。
 */
export function confirmOnce(
  message: string,
  title = "确认",
  options: Record<string, unknown> = {},
): Promise<unknown> {
  if (!shouldShow(message, "warning")) {
    // 重复点击：**必须 reject**，不能返回永不 resolve 的 Promise。
    //
    // 为什么不挂住：调用方通常是
    //   try { await confirmOnce(...) } catch { return } finally { loading = false }
    // 永不 resolve 会让 `finally` 永不执行 → 按钮的 loading 永久转圈。
    // 这比「弹两个框」严重得多（用户只能刷新页面）。
    //
    // reject 对调用方来说等价于「用户点了取消」，这正是重复点击该有的语义：
    // 不执行删除、不报错、不需要额外提示。
    return Promise.reject(new Error("DUPLICATE_CONFIRM"));
  }
  return ElMessageBox.confirm(message, title, { type: "warning", ...options });
}

export { ElMessage, ElMessageBox };
