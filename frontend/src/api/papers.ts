/** 论文撰写与修改接口（菜单 #9）。 */

import { http } from "@/api/http";
import type {
  PaperDraft,
  PaperDraftCreatePayload,
  PaperDraftPage,
  PaperDraftUpdatePayload,
  PaperGenerateAllPayload,
  PaperGenerateAllResult,
  PaperSection,
  PaperSectionGeneratePayload,
  PaperSectionGenerateResult,
  PaperSectionSavePayload,
  SectionKindsResponse,
} from "@/types/research";

const BASE = "/papers";

export interface PaperQuery {
  page?: number;
  page_size?: number;
  status?: string;
  q?: string;
}

/** 草稿列表。 */
export async function apiListPapers(query: PaperQuery = {}): Promise<PaperDraftPage> {
  const { data } = await http.get<PaperDraftPage>(BASE, { params: query });
  return data;
}

/** 新建草稿（后端自动预置六章空章节）。 */
export async function apiCreatePaper(
  payload: PaperDraftCreatePayload,
): Promise<PaperDraft> {
  const { data } = await http.post<PaperDraft>(BASE, payload);
  return data;
}

/** 草稿详情（含章节概要，不含正文）。 */
export async function apiGetPaper(id: string): Promise<PaperDraft> {
  const { data } = await http.get<PaperDraft>(`${BASE}/${id}`);
  return data;
}

/** 改草稿元信息。 */
export async function apiUpdatePaper(
  id: string,
  payload: PaperDraftUpdatePayload,
): Promise<PaperDraft> {
  const { data } = await http.patch<PaperDraft>(`${BASE}/${id}`, payload);
  return data;
}

/** 删草稿。 */
export async function apiDeletePaper(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/** 全部章节（含正文），按 order_index 升序。 */
export async function apiListPaperSections(draftId: string): Promise<PaperSection[]> {
  const { data } = await http.get<PaperSection[]>(`${BASE}/${draftId}/sections`);
  return data;
}

/** 单章详情。 */
export async function apiGetPaperSection(sectionId: string): Promise<PaperSection> {
  const { data } = await http.get<PaperSection>(`${BASE}/sections/${sectionId}`);
  return data;
}

/**
 * 保存章节正文。
 *
 * `expected_revision` 传当前版本号，后端不匹配会返回 409，
 * 用来防止两个标签页互相覆盖。用户手动点保存时传，自动保存可以不传。
 */
export async function apiSavePaperSection(
  sectionId: string,
  payload: PaperSectionSavePayload,
): Promise<PaperSection> {
  const { data } = await http.put<PaperSection>(
    `${BASE}/sections/${sectionId}`,
    payload,
  );
  return data;
}

/**
 * 生成单章。
 *
 * 返回结果里的 `notice` 必须显示给用户 —— 它说明这一章依据的是什么素材层次
 * （现有文献库只有摘要级信息），不显示会让人误以为模型读到了全文。
 * 大模型调用较慢，超时放宽到 5 分钟。
 */
export async function apiGeneratePaperSection(
  draftId: string,
  payload: PaperSectionGeneratePayload,
): Promise<PaperSectionGenerateResult> {
  const { data } = await http.post<PaperSectionGenerateResult>(
    `${BASE}/${draftId}/sections/generate`,
    payload,
    { timeout: 300000 },
  );
  return data;
}

/** 一键生成多章。单章失败不会中断，失败原因在 failed 里。 */
export async function apiGeneratePaperAll(
  draftId: string,
  payload: PaperGenerateAllPayload,
): Promise<PaperGenerateAllResult> {
  const { data } = await http.post<PaperGenerateAllResult>(
    `${BASE}/${draftId}/generate-all`,
    payload,
    { timeout: 600000 },
  );
  return data;
}

/** 可生成章节类型与顺序（避免前后端各自硬编码）。 */
export async function apiGetSectionKinds(): Promise<SectionKindsResponse> {
  const { data } = await http.get<SectionKindsResponse>(`${BASE}/meta/section-kinds`);
  return data;
}
