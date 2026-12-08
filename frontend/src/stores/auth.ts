/** 登录状态：令牌存于 localStorage，用户信息每次刷新向后端确认。 */

import { defineStore } from "pinia";
import { clearLastVisit } from "@/utils/lastVisit";

import { apiLogin, apiMe } from "@/api/auth";
import { clearToken, getToken, setToken } from "@/api/http";
import type { LoginPayload, UserPublic } from "@/types/api";

interface AuthState {
  user: UserPublic | null;
  loading: boolean;
}

export const useAuthStore = defineStore("auth", {
  state: (): AuthState => ({
    user: null,
    loading: false,
  }),

  getters: {
    isLoggedIn: (state): boolean => state.user !== null,
    isAdmin: (state): boolean => state.user?.role === "admin",
    displayName: (state): string => state.user?.full_name || state.user?.email || "",
  },

  actions: {
    async login(payload: LoginPayload): Promise<void> {
      this.loading = true;
      try {
        const result = await apiLogin(payload);
        setToken(result.access_token);
        this.user = result.user;
      } finally {
        this.loading = false;
      }
    },

    /** 已有令牌时拉取当前用户；令牌失效会抛出 ApiRequestError。 */
    async fetchMe(): Promise<void> {
      if (getToken() === null) {
        return;
      }
      this.user = await apiMe();
    },

    logout(): void {
      clearToken();
      this.user = null;
      // 清掉「当前课题」：不清的话下一个人登录会继承上一个人的选择，
      // 而那个课题 id 可能不属于他 —— 表现为「一进来 5 个列表全是空的」，
      // 且不报错。这是 B2-11 计划表备注点名的风险。
      // 用动态 import 而不是顶部静态 import：project store 依赖 api/library，
      // 而 api/http 在模块顶层就要读 token，循环依赖会让 logout 在极端时序下报错。
      void import("@/stores/project").then((mod) => {
        mod.useProjectStore().reset();
      });
      /* 清掉「继续上次」（B6-2）：不清的话下一个人登录，
       * 首页会显示「继续上次：论文 · 上一个人的论文标题」。
       * 标题属于别人的工作内容，泄露得毫无痕迹 —— 他不会知道那是别人的。
       *
       * 同步 import 而不是动态：`utils/lastVisit` 没有任何依赖，
       * 不会成环，没必要绕。 */
      clearLastVisit();
    },
  },
});
