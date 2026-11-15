/** 导师与学生交互接口（UI-05）。
 *
 * 端点分两侧：
 * - 导师/管理员：`students/{id}/feedback` 写与读某个学生的留言；
 * - 学生：`inbox` 看自己收到的、`inbox/{id}` 打卡回执、`inbox/{id}/reply` 回话。
 *
 * 后端按角色收紧范围，前端不做二次过滤——两处口径会漂。
 */

import { http } from "@/api/http";
import type {
  MentorAttachment,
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

/**
 * 学生对一条留言回话。传空字符串表示**撤回**回复。
 *
 * 注意后端不会因为回复而把留言改成「已办」——回一句「这个需要您提供数据」
 * 不等于办完。状态只由 `apiUpdateMentorFeedback` 改。
 */
export async function apiReplyMentorFeedback(
  feedbackId: string,
  content: string
): Promise<MentorFeedback> {
  const { data } = await http.post<MentorFeedback>(`/mentor/inbox/${feedbackId}/reply`, {
    content,
  });
  return data;
}

// ---------------- 附件（11.15 会议议题四：沟通要能传文件） ----------------

/**
 * 传一个附件到某条留言，返回**整条留言**（含全部附件）。
 *
 * `side`（导师/学生）由后端按角色判定，这里不能传 —— 传了也会被忽略。
 */
export async function apiUploadMentorAttachment(
  feedbackId: string,
  file: File
): Promise<MentorFeedback> {
  const form = new FormData();
  form.append("file", file);
  // 必须显式声明 multipart：http 实例默认 JSON，axios 不会因为 FormData 自动改，
  // 缺 boundary 会让后端报 `file: Field required`
  const { data } = await http.post<MentorFeedback>(
    `/mentor/feedback/${feedbackId}/attachments`,
    form,
    { headers: { "Content-Type": "multipart/form-data" }, timeout: 120_000 }
  );
  return data;
}

/**
 * 取附件二进制。
 *
 * **不能用 `<a href>` 直接下**：鉴权是 Bearer token，标签带不上请求头。
 * 必须走 blob + createObjectURL，用完 revoke。
 */
export async function apiFetchMentorAttachmentBlob(attachmentId: string): Promise<Blob> {
  const { data } = await http.get<Blob>(`/mentor/attachments/${attachmentId}`, {
    responseType: "blob",
    timeout: 60_000,
  });
  return data;
}

/** 删自己上传的附件。删对方传的会 403。 */
export async function apiDeleteMentorAttachment(attachmentId: string): Promise<void> {
  await http.delete(`/mentor/attachments/${attachmentId}`);
}

/** 把附件存到本地（触发下载）。中文名靠 blob 的 download 属性带上。 */
export async function apiDownloadMentorAttachment(
  attachment: MentorAttachment
): Promise<void> {
  const blob = await apiFetchMentorAttachmentBlob(attachment.id);
  const url = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = attachment.file_name;
    link.click();
  } finally {
    // 不 revoke 会一直占着这份 Blob 的内存，直到页面关闭
    URL.revokeObjectURL(url);
  }
}
