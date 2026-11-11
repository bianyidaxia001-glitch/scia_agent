/** 论文撰写与修改接口（菜单 #9）。 */

import type { AxiosError } from "axios";

import { ApiRequestError, http } from "@/api/http";
import { saveBlob, stampedFilename } from "@/utils/download";
import type {
  CitationRemoveResult,
  CitationRenumberResult,
  PaperDraft,
  PaperDraftCreatePayload,
  PaperDraftPage,
  PaperDraftUpdatePayload,
  PaperExportAvailability,
  PaperGenerateAllPayload,
  PaperGenerateAllResult,
  PaperRewritePayload,
  PaperRewriteResult,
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

/** 新建草稿（后端自动预置各正文章节 + 参考文献章）。 */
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

/**
 * 选中段落改写（C03）。
 *
 * **后端不落库**：返回的是候选文本，采纳由前端把 rewritten 塞进编辑框、再由用户
 * 点保存（走 `apiSavePaperSection` 的乐观锁）。这样丢掉不满意的结果时正文不动。
 *
 * 超时给 120 秒：改写比整章生成短，但模型排队时也会久。
 */
export async function apiRewriteSelection(
  draftId: string,
  payload: PaperRewritePayload,
): Promise<PaperRewriteResult> {
  const { data } = await http.post<PaperRewriteResult>(
    `${BASE}/${draftId}/rewrite`,
    {
      text: payload.text,
      mode: payload.mode,
      instruction: payload.instruction ?? null,
      context: payload.context ?? null,
    },
    { timeout: 120000 },
  );
  return data;
}

/** 可生成章节类型与顺序（避免前后端各自硬编码）。 */
export async function apiGetSectionKinds(): Promise<SectionKindsResponse> {  const { data } = await http.get<SectionKindsResponse>(`${BASE}/meta/section-kinds`);
  return data;
}

/* ---------------- 引用池（C04） ---------------- */

/** 把文献加入引用池（后端随即重渲染参考文献章）。同一文献重复加入是幂等的。 */
export async function apiAddCitation(
  draftId: string,
  documentId: string,
): Promise<CitationRenumberResult> {
  const { data } = await http.post<CitationRenumberResult>(`${BASE}/${draftId}/citations`, {
    document_id: documentId,
  });
  return data;
}

/** 从引用池移除文献。返回的 warnings 要提示给用户（正文里可能还有指向它的 [n]）。 */
export async function apiRemoveCitation(
  draftId: string,
  documentId: string,
): Promise<CitationRemoveResult> {
  const { data } = await http.delete<CitationRemoveResult>(
    `${BASE}/${draftId}/citations/${documentId}`,
  );
  return data;
}

/** 按正文首次出现顺序重编号。会改写正文里的 [n]，也会重排池顺序。 */
export async function apiRenumberCitations(draftId: string): Promise<CitationRenumberResult> {
  const { data } = await http.post<CitationRenumberResult>(
    `${BASE}/${draftId}/citations/renumber`,
  );
  return data;
}

/* ---------------- 导出 Word（C05） ---------------- */

/** 导出能力自检。前端在显示「导出 Word」按钮前先问这个。 */
export async function apiGetPaperExportAvailability(
  draftId: string,
): Promise<PaperExportAvailability> {
  const { data } = await http.get<PaperExportAvailability>(
    `${BASE}/${draftId}/export/availability`,
  );
  return data;
}

/**
 * 导出 Word 并触发下载。
 *
 * 注意：`responseType: "blob"` 时**错误体也是 Blob**，`http.ts` 的拦截器按 JSON
 * 解析 `error.response.data` 会读不到 code/message，一律给「网络异常，请稍后重试」。
 * 用户会去查网络，实际却是「python-docx 没装」。所以这里自己把 Blob 读成文本再解析一次。
 *
 * 不去改 `http.ts` 的拦截器：那会影响所有接口，`ApiErrorBody` 的类型假设会全线松动。
 */
export async function apiExportPaperWord(draftId: string): Promise<void> {
  try {
    const response = await http.get(`${BASE}/${draftId}/export/word`, {
      responseType: "blob",
      timeout: 60000,
    });
    const disposition = String(response.headers["content-disposition"] ?? "");
    const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
    const filename = match ? decodeURIComponent(match[1]) : stampedFilename("论文草稿", "docx");
    saveBlob(new Blob([response.data]), filename);
  } catch (error) {
    const blob = (error as AxiosError).response?.data;
    if (blob instanceof Blob) {
      try {
        const parsed = JSON.parse(await blob.text()) as { code?: string; message?: string };
        throw new ApiRequestError(parsed.message ?? "导出失败", parsed.code ?? "EXPORT_FAILED");
      } catch (inner) {
        if (inner instanceof ApiRequestError) throw inner;
        // Blob 不是 JSON（如网关返回 HTML），落到下面原样抛出
      }
    }
    throw error;
  }
}
