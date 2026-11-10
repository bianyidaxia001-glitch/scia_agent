/** 管理员接口：会员审核队列与审计日志。 */

import { http } from "@/api/http";
import type {
  ApprovePayload,
  AuditLogPage,
  RejectPayload,
  UserPage,
  UserPublic,
  UserStatus,
} from "@/types/api";

export interface UserQuery {
  status?: UserStatus | "";
  page?: number;
  page_size?: number;
}

/** 用户列表（可按审核状态筛选）。 */
export async function apiListUsers(params: UserQuery): Promise<UserPage> {
  const { data } = await http.get<UserPage>("/admin/users", {
    params: {
      status: params.status === "" ? undefined : params.status,
      page: params.page ?? 1,
      page_size: params.page_size ?? 20,
    },
  });
  return data;
}

/** 通过审核并授予角色。 */
export async function apiApproveUser(
  userId: string,
  payload: ApprovePayload,
): Promise<UserPublic> {
  const { data } = await http.post<UserPublic>(`/admin/users/${userId}/approve`, payload);
  return data;
}

/** 驳回申请（必须填写原因）。 */
export async function apiRejectUser(userId: string, payload: RejectPayload): Promise<UserPublic> {
  const { data } = await http.post<UserPublic>(`/admin/users/${userId}/reject`, payload);
  return data;
}

export interface AuditQuery {
  action?: string;
  result?: string;
  page?: number;
  page_size?: number;
}

/** 审计日志（只读）。 */
export async function apiListAuditLogs(params: AuditQuery): Promise<AuditLogPage> {
  const { data } = await http.get<AuditLogPage>("/admin/audit-logs", {
    params: {
      action: params.action || undefined,
      result: params.result || undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 20,
    },
  });
  return data;
}
