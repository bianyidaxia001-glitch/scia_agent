/** 认证相关接口。 */

import { http } from "@/api/http";
import type {
  LoginPayload,
  RegisterPayload,
  RegisterResponse,
  TokenResponse,
  UserPublic,
} from "@/types/api";

/** 提交注册申请（状态为待审核，需管理员通过后才能登录）。 */
export async function apiRegister(payload: RegisterPayload): Promise<RegisterResponse> {
  const { data } = await http.post<RegisterResponse>("/auth/register", payload);
  return data;
}

/** 登录，成功后返回令牌与用户信息。 */
export async function apiLogin(payload: LoginPayload): Promise<TokenResponse> {
  const { data } = await http.post<TokenResponse>("/auth/login", payload);
  return data;
}

/** 获取当前登录用户信息。 */
export async function apiMe(): Promise<UserPublic> {
  const { data } = await http.get<UserPublic>("/auth/me");
  return data;
}
