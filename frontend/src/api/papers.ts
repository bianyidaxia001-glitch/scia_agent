/** 论文撰写与修改接口（菜单 #9）。 */

import type { AxiosError } from "axios";

import { ApiRequestError, http } from "@/api/http";
import { saveBlob, stampedFilename } from "@/utils/download";
import type { JobAccepted } from "@/types/api";
import type {
  CitationAuditResult,
  CitationReformatResult,
  CitationRemoveResult,
  CitationRenumberResult,
  CitationStyleOption,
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
  PaperSectionVersionPage,
  PaperTemplate,
  PaperTemplatePage,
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
  /** 只看某课题（B2-11）*/
  project_id?: string;
  /** 只看未分类（B2-12）*/
  uncategorized?: boolean;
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
 * 重排章节顺序（B2）。
 *
 * 必须传**全部**章节 id：后端要靠集合相等判断「用户想排成什么顺序」，
 * 少传一章时无法区分「保持原位」和「被漏掉」。参考文献固定最后，
 * 试图挪到前面会被 422 拒掉。
 */
export async function apiReorderPaperSections(
  draftId: string,
  sectionIds: string[],
): Promise<PaperSection[]> {
  const { data } = await http.post<PaperSection[]>(
    `${BASE}/${draftId}/sections/order`,
    { section_ids: sectionIds },
  );
  return data;
}

/**
 * 标记 / 取消「已定稿」（B3 大纲视图）。
 *
 * 只改状态：不动正文、不动 revision、不动 updated_at。
 */
export async function apiSetPaperSectionComplete(
  sectionId: string,
  isComplete: boolean,
): Promise<PaperSection> {
  const { data } = await http.patch<PaperSection>(
    `${BASE}/sections/${sectionId}/complete`,
    { is_complete: isComplete },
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

/**
 * 一键生成多章（同步）。单章失败不会中断，失败原因在 failed 里。
 *
 * **超时 819 秒 = 后端最坏 6 章 × 130 秒 × 1.05**（B2-21，2026-12-04）。
 *
 * ⚠️ **job 化（B2-7）之前，这个功能在界面上实际不可用**：
 * 前端原来给 600 秒、后端最坏 819 秒 —— 也就是说默认路径**必然假失败**，
 * 后端还在写、浏览器先断，用户看到失败后再点一次又把正文覆盖一遍。
 *
 * 现在界面走 `apiStartPaperBatchAsync`；这个同步函数只给脚本用，
 * 819 秒是兜底值。别因为「反正是脚本」就把值调回 600 —— 脚本也会假失败。
 */
export async function apiGeneratePaperAll(
  draftId: string,
  payload: PaperGenerateAllPayload,
): Promise<PaperGenerateAllResult> {
  const { data } = await http.post<PaperGenerateAllResult>(
    `${BASE}/${draftId}/generate-all`,
    payload,
    { timeout: 819_000 },
  );
  return data;
}

/**
 * 异步发起批量生成（202）。进度在右下角任务浮窗，关掉页面也不丢。
 *
 * 为什么必须异步：6 章 × 130 秒最坏 13 分钟，同步等待会被浏览器/代理先断 ——
 * 后端还在跑，用户看到「失败」，再点一次又覆盖一遍。
 */
export async function apiStartPaperBatchAsync(
  draftId: string,
  payload: PaperGenerateAllPayload,
): Promise<JobAccepted> {
  const { data } = await http.post<JobAccepted>(
    `${BASE}/${draftId}/generate-all`,
    {
      include_sections: payload.include_sections ?? [],
      instruction: payload.instruction ?? null,
      document_ids: payload.document_ids ?? [],
    },
    // async 只是开关，接口立刻返回；10 秒足够
    { params: { async: true }, timeout: 10000 },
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

/** 可用的引用样式清单（A2）。由后端提供 —— 前端不硬编码，加样式只改后端一处。 */
export async function apiGetCitationStyles(): Promise<CitationStyleOption[]> {
  const { data } = await http.get<CitationStyleOption[]>(`${BASE}/citation-styles`);
  return data;
}

/**
 * 按指定样式重渲染参考文献章（A2）。
 *
 * 只改参考文献章，不动正文 `[n]` 的编号与顺序 —— 编号是位置指针，与样式无关。
 * `legacy > 0` 表示有旧数据（池里没存字段快照）换了样式也没变，要提示用户。
 */
export async function apiReformatCitations(
  draftId: string,
  style: string,
): Promise<CitationReformatResult> {
  const { data } = await http.post<CitationReformatResult>(
    `${BASE}/${draftId}/citations/reformat`,
    { style },
  );
  return data;
}

/** 引用完整性体检（A4）：悬空引用与未被引用的文献。只读。 */
export async function apiAuditCitations(draftId: string): Promise<CitationAuditResult> {
  const { data } = await http.get<CitationAuditResult>(`${BASE}/${draftId}/citations/audit`);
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
/**
 * 公式降级情况（来自响应头）。
 *
 * ## 为什么要回给用户
 *
 * 「导出成功」不等于「导出正确」：本机没装 Office 时公式会转成图片（不可编辑），
 * 用户打开 Word 才发现，而那时他已经在投稿流程里了。主动说一句
 * 「3 个公式：2 个可编辑，1 个成了图片」能省掉整整一轮返工。
 */
export interface PaperMathExportReport {
  total: number;
  omml: number;
  png: number;
  text: number;
}

export async function apiExportPaperWord(
  draftId: string,
): Promise<PaperMathExportReport> {
  try {
    const response = await http.get(`${BASE}/${draftId}/export/word`, {
      responseType: "blob",
      timeout: 60000,
    });
    const disposition = String(response.headers["content-disposition"] ?? "");
    const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
    const filename = match ? decodeURIComponent(match[1]) : stampedFilename("论文草稿", "docx");
    saveBlob(new Blob([response.data]), filename);
    return {
      // `Number(undefined)` 是 NaN，而响应头缺失时不该让整条链路变成 NaN ——
      // 老后端（没有这四个头）要能照常工作
      total: Number(response.headers["x-math-total"] ?? 0) || 0,
      omml: Number(response.headers["x-math-omml"] ?? 0) || 0,
      png: Number(response.headers["x-math-png"] ?? 0) || 0,
      text: Number(response.headers["x-math-text"] ?? 0) || 0,
    };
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

/* ---------------- 章节版本历史（B4-8） ---------------- */

/**
 * 某章的历史版本列表（新→旧）。
 *
 * ## 为什么不用分页参数
 *
 * 后端每章最多留 `MAX_VERSIONS`（20）条，一页够。加分页只是把「共 20 条」
 * 拆成「第 1 页 10 条」，用户还得点一次才看得全。
 */
export async function apiListSectionVersions(
  sectionId: string,
): Promise<PaperSectionVersionPage> {
  const { data } = await http.get<PaperSectionVersionPage>(
    `${BASE}/sections/${sectionId}/versions`,
  );
  return data;
}

/**
 * 回滚到某个历史版本。
 *
 * ## 为什么不传 `expected_revision`
 *
 * 回滚是「不管现在是什么，换成旧的那版」—— 用户已经在界面上看过当前内容了。
 * 若这里也要求乐观锁，用户在另一个标签页改过之后还得先刷新才能回滚，
 * 而他的意图恰恰是覆盖掉那些改动。
 *
 * 后端会先把当前内容存一版再回滚，所以「点错版本」还能退回来。
 */
export async function apiRestoreSectionVersion(
  sectionId: string,
  versionId: string,
): Promise<PaperSection> {
  const { data } = await http.post<PaperSection>(
    `${BASE}/sections/${sectionId}/versions/${versionId}/restore`,
  );
  return data;
}


/* ---------------- 版式模板（B4-9） ---------------- */

/**
 * 三套内置版式模板的完整参数。
 *
 * ## 为什么不需要登录态也能调
 *
 * 它是纯静态的排版常量，不含用户数据。刻意不要求鉴权有两个好处：
 * ① 论文页初始化时不必等鉴权往返；② token 过期时模板仍可读，
 * 页面不会因为「拿不到模板」而整块白掉（正文接口自然会报 401）。
 *
 * ## 为什么带 30 秒缓存
 *
 * 模板参数是代码里的常量，一次会话内不会变。而「打开论文页 → 切模板 →
 * 导出」可能调它三次，每次都发一个请求纯属浪费。
 */
let templateCache: { at: number; data: PaperTemplatePage } | null = null;
const TEMPLATE_TTL_MS = 30_000;

export async function apiListPaperTemplates(): Promise<PaperTemplatePage> {
  const now = Date.now();
  if (templateCache !== null && now - templateCache.at < TEMPLATE_TTL_MS) {
    return templateCache.data;
  }
  const { data } = await http.get<PaperTemplatePage>(`${BASE}/templates`);
  templateCache = { at: now, data };
  return data;
}

/** 清缓存（测试用；界面上没有「刷新模板」这种需求 —— 参数本来就不会变）。 */
export function clearPaperTemplateCache(): void {
  templateCache = null;
}

/** 按 key 找模板；找不到返回 null（调用方决定显示什么）。 */
export function findTemplate(
  page: PaperTemplatePage | null,
  key: string | null | undefined,
): PaperTemplate | null {
  if (page === null) return null;
  const wanted = String(key ?? "").trim();
  return (
    page.items.find((item) => item.key === wanted) ??
    page.items.find((item) => item.key === page.default_key) ??
    page.items[0] ??
    null
  );
}

/** 写作统计（B5）。数据来自版本历史聚合。 */
export interface PaperStats {
  /** 今日净增量（可为负：删了字也是今天的工作） */
  today_delta: number;
  /** 连续写作天数（从今天往回，遇到没写的一天就停） */
  streak_days: number;
  /** 当前正文总字数（不含参考文献） */
  total_chars: number;
  /** 每日净变化，按日期升序 */
  daily: Array<{ date: string; delta: number }>;
  window_days: number;
  first_write_date: string | null;
}

/**
 * 一篇稿的写作统计。
 *
 * 口径是**净变化**（今日末 - 今日首），所以可能出现负数。
 * 界面上如实显示负数 —— 抹平成 0 会让统计看起来永远在涨。
 */
export async function apiGetPaperStats(draftId: string): Promise<PaperStats> {
  const { data } = await http.get<PaperStats>(`${BASE}/${draftId}/stats`);
  return data;
}
