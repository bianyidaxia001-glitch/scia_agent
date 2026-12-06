/**
 * 命令动作注册表（B2-13，2026-12-04）。
 *
 * ## 它解决什么
 *
 * 26 个页面里有一批动作**只能靠鼠标在某页点**：「生成综述」要先进 `/reviews`
 * 再点按钮；「新建实验」要先进 `/experiments`。用户知道有这么件事，
 * 但要先想「它在哪一页」。
 *
 * 命令面板（Ctrl+K）里输入「综述」应该同时给出：
 * - **动作**：生成一篇综述 / 打开综述列表
 * - **页面**：文献综述
 * - **内容**：标题里带「综述」的记录
 *
 * 本模块只管第一组。「页面」由路由表自动生成，「内容」走后端搜索 ——
 * 三者拼装在 `GlobalSearchPalette` 里。
 *
 * ## 为什么是模块级单例，不是 Pinia store
 *
 * 注册是**组件生命周期**行为：某页挂载时注册自己的动作、卸载时撤销。
 * Pinia store 能做，但它会让「注册表」看起来像持久状态，而它实际上是
 * **当前可用动作的瞬时集合**。模块级 Map 更贴合语义，也不会进 devtools
 * 让人误以为可以手动改。
 *
 * ## 为什么注册要在 `onMounted` 而不是 `setup` 顶层
 *
 * `setup` 里注册的话，页面组件被 keep-alive 缓存时不会重复执行，
 * 但**用户切走后动作还留在注册表里** —— 面板里会出现「生成综述」，
 * 而当前在文献库页。虽然点下去也能跳过去执行，但那让「上下文相关动作」
 * 变成「全局动作」的错觉。
 *
 * 统一规则：**在哪个页面注册，就只在那个页面可用**。卸载/失活即撤销。
 *
 * ## 为什么不写成「页面配置里声明」
 *
 * 那样要在路由 meta 里放一堆函数引用，而 meta 会被序列化、
 * 也会被 `verify:routes` 之类脚本读到。函数不该出现在那里。
 */

import { onBeforeUnmount, onMounted } from "vue";

export interface CommandAction {
  /** 稳定 id，形如 `review.generate`。用于去重与测试断言 */
  id: string;
  /** 面板里显示的主文案（动词开头：「生成文献综述」） */
  title: string;
  /** 分组标签，如「综述」。面板里作为小标题 */
  group: string;
  /** 额外搜索词。中文没有词边界，靠它补「同义词 / 英文缩写」 */
  keywords?: string[];
  /**
   * 动作的补充说明（一行，弱化样式）。
   * 写「会跳到哪 / 会发生什么」，让用户不必执行就能判断。
   */
  hint?: string;
  /** 执行。**不要在这里自己关面板** —— 面板关掉是统一的 */
  run: () => void | Promise<void>;
  /**
   * 是否禁用。返回 true 时面板里置灰并跳过键盘选择。
   * 用它表达「当前条件不满足」（如未配置大模型时不能生成）。
   */
  disabled?: () => boolean;
  /** 禁用原因，禁用时显示 */
  disabledReason?: string;
}

/** id → 动作。用 Map 保证重复注册时后者覆盖（HMR 场景）。 */
const registry = new Map<string, CommandAction>();

/** 按注册顺序的 id 列表。面板要「本页动作在前」，顺序有意义。 */
let order: string[] = [];

/**
 * 注册一批动作，返回撤销函数。
 *
 * **重复 id 会覆盖并保留原顺序**：HMR 下组件重挂载会重复注册，
 * 若直接 append，面板里会出现两条一模一样的动作。
 */
export function registerActions(actions: CommandAction[]): () => void {
  const added: string[] = [];
  for (const action of actions) {
    if (!registry.has(action.id)) {
      order.push(action.id);
      added.push(action.id);
    }
    registry.set(action.id, action);
  }
  return () => {
    for (const id of added) {
      registry.delete(id);
      order = order.filter((item) => item !== id);
    }
  };
}

/** 当前所有可用动作（保持注册顺序）。 */
export function listActions(): CommandAction[] {
  const out: CommandAction[] = [];
  for (const id of order) {
    const action = registry.get(id);
    if (action) {
      out.push(action);
    }
  }
  return out;
}

/** 清空。仅供测试 —— 生产路径靠组件卸载逐个撤销。 */
export function __clearActions(): void {
  registry.clear();
  order = [];
}

/**
 * 面板里用的动作列表（含「本页动作」优先）。
 *
 * @param query 已 trim 的查询词。空串返回全部
 */
export function matchActions(query: string): CommandAction[] {
  const all = listActions();
  const needle = query.trim().toLowerCase();
  if (!needle) {
    return all;
  }
  return all.filter((action) => {
    const haystack = [action.title, action.group, ...(action.keywords ?? [])]
      .join(" ")
      .toLowerCase();
    return haystack.includes(needle);
  });
}

/**
 * 组件里注册动作的一行式封装。
 *
 * ```ts
 * useActions([
 *   { id: "review.generate", title: "生成文献综述", group: "综述", run: generate },
 * ]);
 * ```
 *
 * 自动在挂载时注册、卸载时撤销。**不要在 setup 顶层调 `registerActions`**
 * 而不撤销 —— 那会让动作在切页后仍然出现在面板里。
 */
export function useActions(actions: CommandAction[]): void {
  let undo: (() => void) | null = null;
  onMounted(() => {
    undo = registerActions(actions);
  });
  onBeforeUnmount(() => {
    undo?.();
    undo = null;
  });
}
