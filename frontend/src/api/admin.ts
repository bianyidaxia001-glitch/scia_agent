/** 管理员接口：会员审核队列与审计日志。 */

import { http } from "@/api/http";
import type {
  ApprovePayload,
  AuditLogPage,
  MentorOverviewResponse,
  RejectPayload,
  StudentDetailResponse,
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

/**
 * 给学生指定 / 更换 / 解除导师。`mentorId` 传 null 表示解除绑定。
 *
 * 这个接口后端一直有（带完整校验：目标必须已审核、导师必须已审核且角色合规），
 * 但前端从来没人调用——管理端只能看「谁申请了账号」，不能把学生挂到导师名下，
 * 于是导师工作台上永远没有学生。这里把它接上。
 */
export async function apiAssignMentor(
  userId: string,
  mentorId: string | null,
): Promise<UserPublic> {
  const { data } = await http.post<UserPublic>(`/admin/users/${userId}/assign-mentor`, {
    mentor_id: mentorId,
  });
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

/* ---------------- 导师工作台 ---------------- */

/** 导师工作台：名下学生统计（mentor 看自己的，admin 看全部会员）。 */
export async function apiMentorOverview(): Promise<MentorOverviewResponse> {
  const { data } = await http.get<MentorOverviewResponse>("/admin/mentor/overview");
  return data;
}

/** 单个学生明细：统计 + 三类记录的最近标题。越权时后端返回 404。 */
export async function apiMentorStudentDetail(studentId: string): Promise<StudentDetailResponse> {
  const { data } = await http.get<StudentDetailResponse>(
    `/admin/mentor/students/${studentId}`
  );
  return data;
}
