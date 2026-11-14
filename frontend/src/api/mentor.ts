/** 导师与学生交互接口（UI-05）。
 *
 * 四个端点分两侧：
 * - 导师/管理员：`students/{id}/feedback` 写与读某个学生的留言；
 * - 学生：`inbox` 看自己收到的、`inbox/{id}` 打卡回执。
 *
 * 后端按角色收紧范围，前端不做二次过滤——两处口径会漂。
 */

import { http } from "@/api/http";
import type {
  MentorFeedback,
  MentorFeedbackCreatePayload,
  MentorFeedbackList,
  MentorFeedbackUpdatePayload,
} from "@/types/api";

/** 导师给学生写一条留言。越权（非名下学生）后端返回 404。 */
export async function apiCreateMentorFeedback(
  studentId: string,
  payload: MentorFeedbackCreatePayload
): Promise<MentorFeedback> {
  const { data } = await http.post<MentorFeedback>(
    `/mentor/students/${studentId}/feedback`,
    payload
  );
  return data;
}

/** 某个学生的历史留言（含其他导师写过的）。 */
export async function apiListStudentFeedback(studentId: string): Promise<MentorFeedbackList> {
  const { data } = await http.get<MentorFeedbackList>(`/mentor/students/${studentId}/feedback`);
  return data;
}

/** 我收到的留言（学生用）。 */
export async function apiMentorInbox(): Promise<MentorFeedbackList> {
  const { data } = await http.get<MentorFeedbackList>("/mentor/inbox");
  return data;
}

/** 学生回执：标记已读 / 已办。只有收件人本人能调。 */
export async function apiUpdateMentorFeedback(
  feedbackId: string,
  payload: MentorFeedbackUpdatePayload
): Promise<MentorFeedback> {
  const { data } = await http.patch<MentorFeedback>(`/mentor/inbox/${feedbackId}`, payload);
  return data;
}

/** 全部标记已读（打开收件箱时调用）。返回本次影响条数。 */
export async function apiMarkInboxReadAll(ids?: string[]): Promise<{ updated: number }> {
  const { data } = await http.post<{ updated: number }>("/mentor/inbox/read-all", null, {
    params: ids && ids.length ? { ids } : undefined,
  });
  return data;
}
