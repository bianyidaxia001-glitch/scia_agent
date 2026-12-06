/**
 * 课题维度的请求参数拼装（B2-11，2026-12-04）。
 *
 * ## 为什么是一个显式函数，而不是 axios 拦截器
 *
 * 拦截器方案的风险（计划表 B2-11 备注点名）：
 *
 * 1. **登出串号**：A 账号选了课题 X，退出、B 登录，拦截器仍往请求里塞 X。
 *    X 不属于 B —— 后端要么 404，要么静默返回空。**不报错，只是数据少了一半。**
 * 2. **不可见**：`grep` 不到「哪些请求带了课题过滤」。排查「这页为什么是空的」
 *    时必须先想到「可能被拦截器加了参数」，而这件事没有任何代码痕迹。
 * 3. **逃不掉**：某个接口明确要全部数据（如课题管理页自己列课题），
 *    还得为它写一个「跳过拦截器」的开关 —— 那就是给隐式行为打补丁。
 *
 * 所以每个 list 调用显式调 `withProject()`。代价是多一行；收益是看得见。
 *
 * ## 用法
 *
 * ```ts
 * apiListReviews({ ...query, ...projectParams() })
 * ```
 *
 * 组件里更常见的写法是 `...(await projectParams())`（见下），
 * 因为 store 的 `queryParams` 是 getter、必须在 setup 或 `storeToRefs` 里读。
 */

import { useProjectStore } from "@/stores/project";

type ProjectStore = ReturnType<typeof useProjectStore>;

/**
 * 把 store 的三态展开成 `{ project_id }` / `{ uncategorized }` / `{}`。
 *
 * **展开而不是返回 undefined**：`{...undefined}` 是合法的（不报错、不产生键），
 * 但那会让调用方以为「一定有值」。这里始终返回对象，语义明确。
 */
export function withProject(
  store: Pick<ProjectStore, "mode" | "current">,
): { project_id?: string; uncategorized?: boolean } {
  if (store.mode === "project" && store.current) {
    return { project_id: store.current.id };
  }
  if (store.mode === "uncategorized") {
    return { uncategorized: true };
  }
  return {};
}

/**
 * 组件里用得最多的一句话：`...projectParams()`。
 *
 * 为什么不用 `store.queryParams`（getter）：在 `onMounted` 的异步回调里读 getter
 * 拿到的是**调用那一刻**的值，而用户可能刚在顶栏切了课题。这里每次调用现读
 * store（Pinia 的单例状态），不存在快照过期。
 *
 * 用法：
 * ```ts
 * async function load() {
 *   const data = await apiListReviews({ ...query, ...projectParams() });
 * }
 * ```
 */
export function projectParams(): {
  project_id?: string;
  uncategorized?: boolean;
} {
  return withProject(useProjectStore());
}
