/** 登录状态：令牌存于 localStorage，用户信息每次刷新向后端确认。 */

import { defineStore } from "pinia";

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
    },
  },
});
