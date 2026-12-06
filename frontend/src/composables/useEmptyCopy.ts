/**
 * 空态文案按「当前课题」改写（B2-12，2026-12-04）。
 *
 * ## 它解决什么
 *
 * 切到「材料 · 增材制造」课题后，如果这个课题还没有综述，列表显示
 * 「还没有综述，写好主题点上方生成」—— 用户会以为**所有综述都没了**，
 * 而实际上另有 7 篇在别的课题里。这就是计划表 B2-12 说的
 * 「老数据不会看起来丢了」要防的东西。
 *
 * 光靠「不标红」不够，必须让空态**说清为什么空**。
 *
 * ## 三种模式三套文案
 *
 * | 模式 | 主文案 | 副文案 |
 * |---|---|---|
 * | 全部 | 还没有综述 | 原提示（教怎么开始）|
 * | 某课题 | 「材料」课题还没有综述 | 其他课题或未分类里可能有 → 切回全部 |
 * | 未分类 | 未分类里还没有综述 | 已归到课题的不会显示在这里 |
 *
 * **副文案不写「点击这里」这类指代**：切回全部的动作在顶栏，
 * 文案要说「顶栏」，用户才知道去哪点。
 *
 * ## 为什么不做成组件
 *
 * 它只是两行字符串，`EmptyState` 已经存在。做成组件会多一层包裹，
 * 而空态本身已经够轻。这里给的是**文案工厂**，由页面传进 EmptyState。
 */

import { computed } from "vue";

import { useProjectStore } from "@/stores/project";

export interface EmptyCopy {
  description: string;
  hint: string;
}

/**
 * 生成空态文案。
 *
 * @param what 空的是什么，用「这篇/这页」的口径写（如「综述」「论文草稿」「实验记录」）
 * @param defaultHint 全部模式下的提示（教用户怎么开始），可留空
 */
export function useEmptyCopy(what: string, defaultHint = "") {
  const store = useProjectStore();

  return computed<EmptyCopy>(() => {
    if (store.mode === "project" && store.current) {
      return {
        description: `「${store.current.name}」下还没有${what}`,
        // **必须指路**：只说「没有」会让用户以为数据丢了。
        // 措辞注意：不要写成「点顶栏的『当前课题名』」——用户会以为要点自己，
        // 要说「点顶栏这个切换器」+「选『全部课题』」两步。
        hint: `其他课题或未分类里可能有。点顶栏左上角的课题名，选「全部课题」就能看到全部`,
      };
    }
    if (store.mode === "uncategorized") {
      return {
        description: `未分类里还没有${what}`,
        // 同上：原先写「点顶栏『未分类』」，但按钮上现在显示的就是「未分类」，
        // 读起来像「点它自己」。改成描述动作：点它、选全部。
        hint: `已经归到课题的${what}不会显示在这里。点顶栏的课题切换器，选「全部课题」可看全部`,
      };
    }
    return { description: `还没有${what}`, hint: defaultHint };
  });
}
