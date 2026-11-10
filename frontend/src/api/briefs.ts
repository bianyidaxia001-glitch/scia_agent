/** 简报接口（FR1.4 生成与内容 / FR1.5 审核与发送）。 */

import { http } from "@/api/http";
import type {
  BriefDelivery,
  BriefDetail,
  BriefPage,
  BriefSendResult,
  DeliveryStats,
  GenerateBriefPayload,
  SchedulerRunResult,
} from "@/types/api";

const BASE = "/briefs";

/** 生成简报（草稿，需提交审核后才能发送）。 */
export async function apiGenerateBrief(payload: GenerateBriefPayload): Promise<BriefDetail> {
  const { data } = await http.post<BriefDetail>(`${BASE}/generate`, payload, { timeout: 60000 });
  return data;
}

export interface BriefQuery {
  status?: string;
  group_id?: string;
  mine?: boolean;
  page?: number;
  page_size?: number;
}

/** 简报列表（管理员可用 status=pending_review 查看审核队列）。 */
export async function apiListBriefs(params: BriefQuery): Promise<BriefPage> {
  const { data } = await http.get<BriefPage>(BASE, {
    params: {
      status: params.status || undefined,
      group_id: params.group_id || undefined,
      mine: params.mine === true ? true : undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
    },
  });
  return data;
}

/** 简报详情（含条目）。 */
export async function apiGetBrief(id: string): Promise<BriefDetail> {
  const { data } = await http.get<BriefDetail>(`${BASE}/${id}`);
  return data;
}

/** 修改简报（仅草稿/待审核）。 */
export async function apiUpdateBrief(
  id: string,
  payload: { title?: string; remove_item_ids?: string[] },
): Promise<BriefDetail> {
  const { data } = await http.patch<BriefDetail>(`${BASE}/${id}`, payload);
  return data;
}

/** 提交审核。 */
export async function apiSubmitBrief(id: string): Promise<BriefDetail> {
  const { data } = await http.post<BriefDetail>(`${BASE}/${id}/submit`);
  return data;
}

/** 审核通过（管理员）。 */
export async function apiApproveBrief(
  id: string,
  payload: { reason?: string; scheduled_send_at?: string | null },
): Promise<BriefDetail> {
  const { data } = await http.post<BriefDetail>(`${BASE}/${id}/approve`, payload);
  return data;
}

/** 驳回（管理员，原因必填）。 */
export async function apiRejectBrief(id: string, reason: string): Promise<BriefDetail> {
  const { data } = await http.post<BriefDetail>(`${BASE}/${id}/reject`, { reason });
  return data;
}

/** 发送已审核通过的简报。 */
export async function apiSendBrief(id: string): Promise<BriefSendResult> {
  const { data } = await http.post<BriefSendResult>(`${BASE}/${id}/send`, null, {
    timeout: 60000,
  });
  return data;
}

/** 某封简报的投递记录。 */
export async function apiListBriefDeliveries(id: string): Promise<BriefDelivery[]> {
  const { data } = await http.get<BriefDelivery[]>(`${BASE}/${id}/deliveries`);
  return data;
}

/** 删除简报（已发送的不可删除）。 */
export async function apiDeleteBrief(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/** 投递统计（管理员）。 */
export async function apiDeliveryStats(): Promise<DeliveryStats> {
  const { data } = await http.get<DeliveryStats>(`${BASE}/delivery-stats`);
  return data;
}

/** 手动触发定时检索扫描（管理员，等价于 Beat 一个周期）。 */
export async function apiTriggerScheduledSearches(): Promise<SchedulerRunResult> {
  const { data } = await http.post<SchedulerRunResult>(`${BASE}/scheduler/run-searches`, null, {
    timeout: 180000,
  });
  return data;
}

/** 手动触发简报发送扫描（管理员，等价于 Beat 一个周期）。 */
export async function apiTriggerDispatch(): Promise<SchedulerRunResult> {
  const { data } = await http.post<SchedulerRunResult>(`${BASE}/scheduler/dispatch`, null, {
    timeout: 120000,
  });
  return data;
}
