/**
 * IDR 的推送订阅偏好（2026-11-22 从 `IdeaView.vue` 拆出）。
 *
 * 三件东西放一起：抽屉开关、订阅数据、保存动作 —— 它们只服务「推送订阅」
 * 这一件事，且都不参与主流程（打开详情时顺带加载一次）。
 *
 * 订阅条上那句话（`subSummary`）刻意不写「未配置」这种系统词：
 * 没设过就说「还没设置」，用户才知道是自己没动过，而不是系统坏了。
 */
import { ElMessage } from "element-plus";
import { computed, reactive, ref } from "vue";

import { apiGetIdeaSubscription, apiUpdateIdeaSubscription } from "@/api/ideas";
import type { IdeaSubscription } from "@/types/api";

export interface SubscriptionOptions {
  /** 加载失败时的统一处理（父组件有全局错误横幅） */
  onLoadError: (error: unknown, fallback: string) => void;
  /** 把接口错误翻成人话 */
  errMsg: (error: unknown, fallback: string) => string;
}

export function useIdeaSubscription(opts: SubscriptionOptions) {
  const { onLoadError, errMsg } = opts;

  /** 推送订阅抽屉：从长期占位降级为一行入口 */
  const subDrawer = ref(false);

  const subscription = ref<IdeaSubscription | null>(null);
  const subForm = reactive<{ tags: string[]; categories: string[]; enabled: boolean }>({
    tags: [],
    categories: [],
    enabled: true,
  });

  /** 保存中的按钮 loading */
  const savingSubscription = ref(false);

  const subSummary = computed<string>(() => {
    const tags = subForm.tags.length;
    const categories = subForm.categories.length;
    if (tags === 0 && categories === 0) {
      return subscription.value === null ? "还没设置" : "已清空";
    }
    const parts: string[] = [];
    if (tags > 0) parts.push(`${tags} 个标签`);
    if (categories > 0) parts.push(`${categories} 个分类`);
    return `${parts.join(" · ")}${subForm.enabled ? " · 已启用" : " · 已停用"}`;
  });

  async function loadSubscription(): Promise<void> {
    try {
      const data = await apiGetIdeaSubscription();
      subscription.value = data;
      subForm.tags = [...data.tags];
      subForm.categories = [...data.categories];
      subForm.enabled = data.enabled;
    } catch (error) {
      onLoadError(error, "加载订阅偏好失败");
    }
  }

  async function saveSubscription(): Promise<void> {
    savingSubscription.value = true;
    try {
      subscription.value = await apiUpdateIdeaSubscription({
        tags: subForm.tags,
        categories: subForm.categories,
        enabled: subForm.enabled,
      });
      ElMessage.success("订阅偏好已保存");
    } catch (error) {
      ElMessage.error(errMsg(error, "保存订阅偏好失败"));
    } finally {
      savingSubscription.value = false;
    }
  }
  return {
    subDrawer,
    subscription,
    subForm,
    savingSubscription,
    subSummary,
    loadSubscription,
    saveSubscription,
  };
}
