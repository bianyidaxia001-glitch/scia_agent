/**
 * 选题页「对话式输入」的纯逻辑（I3-1，2026-12-20）。
 *
 * ## 为什么单独抽出来
 *
 * 页面里只有两件「错了不报错、只是不好用」的事值得钉住：
 *
 * 1. **示例 chips 点了要真的能提交** —— 每条示例带两个字段：
 *    芯片上的短标签（`label`，窄栏不折行）+ 真正发给后端的完整方向（`direction`）。
 *    如果偷懒把 label 直接当 direction 发出去，「ESG 与公司治理」这种半截话
 *    也能生成，但出来的三个方案会泛得多。所以字段分开，用测试锁住
 *    「label 短、direction 完整、互不重复」。
 * 2. **Ctrl+Enter 的判定** —— 中文输入法选字时的回车是「上屏」，不是「提交」。
 *    不拦 `isComposing` / `keyCode === 229` 的话，打拼音按回车会直接把
 *    半句话提交出去（一次 15–40 秒的模型调用）。
 */

/** 一条示例方向：短标签点下去，提交的是完整方向。 */
export interface TopicExample {
  /** 芯片上的字。尽量 ≤ 12 字，一行放得下 4 个。 */
  label: string;
  /** 真正提交给 `/topics/plan` 的研究方向（完整的一句话）。 */
  direction: string;
}

/**
 * 示例方向。取自演示库的四个财经集合（票据市场一体化 / 企业违规与治理 / ESG）
 * 与历史批次里真实生成过的方向 —— 点下去就能在演示数据里搜到相关文献。
 */
export const TOPIC_EXAMPLES: readonly TopicExample[] = [
  {
    label: "企业违规与治理",
    direction: "信息透明度、代理成本与企业违规行为的传导机制",
  },
  {
    label: "票据市场一体化",
    direction: "金融市场一体化与企业合规：基于票据市场统一改革的准自然实验",
  },
  {
    label: "数字金融与融资约束",
    direction: "数字金融发展对中小企业融资约束与合规经营的协同影响",
  },
  {
    label: "ESG 与公司治理",
    direction: "ESG 信息披露质量对公司治理水平的影响",
  },
] as const;

/** 键盘事件里与「提交快捷键」有关的几个字段。 */
export interface SubmitKeyLike {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  isComposing?: boolean;
  keyCode?: number;
}

/**
 * 是不是「提交」快捷键：Ctrl+Enter（macOS 是 Cmd+Enter）。
 *
 * - 单独的 Enter 不提交 —— 在大输入框里 Enter 是换行（多行方向很常见）；
 * - 输入法组合中不提交 —— `isComposing` 多数浏览器有；`keyCode === 229`
 *   是 Safari / 部分输入法在 group 期间给出的值，两个都判。
 */
export function isSubmitShortcut(e: SubmitKeyLike): boolean {
  if (e.isComposing === true || e.keyCode === 229) return false;
  if (e.key !== "Enter") return false;
  return e.ctrlKey === true || e.metaKey === true;
}

/**
 * 当前能不能提交：方向不能是空白，且不在生成 / 上传中。
 *
 * 与按钮的 `:disabled` 用同一个函数 —— 否则会出现「按钮是灰的但 Ctrl+Enter
 * 还能发」这类两套口径。
 */
export function canSubmit(direction: string, busy: boolean): boolean {
  return !busy && direction.trim().length > 0;
}
