/** 文献库接口（FR2.1 / FR2.2 / FR2.4）。 */

import { http } from "@/api/http";
import type { ApiNote } from "@/api/notes";
import { filenameFromDisposition, saveBlob, stampedFilename } from "@/utils/download";
import type {
  AnnotationCreatePayload,
  CitationExpandResult,
  CitationGraph,
  CitationImportResult,
  TopicClusterResult,
  DocumentImportPayload,
  DocumentAnnotation,
  DocumentItem,
  DocumentPage,
  DocumentQuery,
  DocumentUpdatePayload,
  DocumentVisibility,
  DossierExportPayload,
  DuplicateScanResult,
  ImportResult,
  MergeResult,
  ResearchProject,
  ResearchProjectList,
  ResearchProjectPayload,
  SavedSearch,
  SavedSearchQuery,
  SuggestItem,
} from "@/types/api";

const BASE = "/library/documents";

/**
 * 文献库**库级**端点（不在 `/documents` 之下）。
 *
 * ## 为什么需要单独一个前缀
 *
 * 后端 `router = APIRouter(prefix="/library")`，dossier 的路由是 `/export/dossier`，
 * 所以真实路径是 `/api/v1/library/export/dossier`。
 *
 * 这里原来写成 `${BASE}/export/dossier`，拼出来是
 * `/library/documents/export/dossier` —— **多了一段 documents，实测 404**。
 * 「导出材料包」因此一直是坏的，而单测覆盖的是 `utils/dossier.ts` 的纯函数、
 * 不走 HTTP，所以没被发现。
 *
 * 教训：这个文件里不是所有端点都在 BASE 下。
 * 新增接口时先看后端 `@router.post(...)` 的路径，再决定用 BASE 还是 LIBRARY。
 */
const LIBRARY = "/library";

const PROJECTS = "/library/projects";

/** 研究方向列表（含各方向文献数与未分类数）。 */
export async function apiListProjects(): Promise<ResearchProjectList> {
  const { data } = await http.get<ResearchProjectList>(PROJECTS);
  return data;
}

export async function apiCreateProject(
  payload: ResearchProjectPayload,
): Promise<ResearchProject> {
  const { data } = await http.post<ResearchProject>(PROJECTS, payload);
  return data;
}

export async function apiUpdateProject(
  id: string,
  payload: Partial<ResearchProjectPayload> & { is_archived?: boolean },
): Promise<ResearchProject> {
  const { data } = await http.patch<ResearchProject>(`${PROJECTS}/${id}`, payload);
  return data;
}

export async function apiDeleteProject(id: string): Promise<number> {
  const { data } = await http.delete<{ documents_uncategorized: number }>(
    `${PROJECTS}/${id}`,
  );
  return data.documents_uncategorized;
}

/** 批量设置归属；projectId 传 null 表示移到未分类。 */
/** 批量归属结果。`previous` 是给「撤销」用的原归属（P3-⑱）。 */
export interface BatchProjectResult {
  updated: number;
  skipped: number;
  /** 实际被改动的那几条在改之前的归属；撤销时按原值再提交一次 */
  previous: { document_id: string; project_id: string | null }[];
}

export async function apiBatchSetProject(
  documentIds: string[],
  projectId: string | null,
): Promise<BatchProjectResult> {
  const { data } = await http.post<BatchProjectResult>(
    `${BASE}/batch-project`,
    { document_ids: documentIds, project_id: projectId },
  );
  return data;
}

/** 分页查询当前用户可见的文献。 */
export async function apiListDocuments(params: DocumentQuery): Promise<DocumentPage> {
  const { data } = await http.get<DocumentPage>(BASE, {
    params: {
      q: params.q || undefined,
      tag: params.tag || undefined,
      starred: params.starred === true ? true : undefined,
      // 有无原文（2026-12-09）：`true` 只留有全文、`false` 只留仅摘要。
      // 必须显式判 `!== undefined` —— 写成 `params.has_file || undefined`
      // 会让 `false` 变成 `undefined`（假值），「只看仅摘要」永远不生效。
      has_file: params.has_file === undefined ? undefined : params.has_file,
      year: params.year || undefined,
      // C3「只看近年」：白名单式列参数 —— 不写在这里，调用方传了也不会进 URL
      year_from: params.year_from || undefined,
      // 研究方向：UUID 或 "none"（未分类）。这个函数是白名单式列参数，
      // 新增查询条件必须同步加在这里，否则调用方传了也不会进 URL（踩过）
      project_id: params.project_id || undefined,
      // 集合过滤（M1-1，2026-12-19）：同样是白名单列 —— 漏写调用方传了也没用
      collection_id: params.collection_id || undefined,
      // 排序（B3-2）：同样是白名单式列参数 —— 不写在这
      // 调用方传了也不会进 URL（这个函数踩过一次）
      sort: params.sort || undefined,
      order: params.sort ? (params.order ?? "asc") : undefined,
      // 只看这批（B3-25）：白名单式列参数，不写在这里调用方传了也不会进 URL
      ids: params.ids || undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
    },
  });
  return data;
}

/** 按 DOI / 链接 / BibTeX 文本 / 手工录入导入文献。 */
export async function apiImportDocuments(payload: DocumentImportPayload): Promise<ImportResult> {
  const { data } = await http.post<ImportResult>(`${BASE}/import`, payload);
  return data;
}

/** 上传 PDF 或 BibTeX 文件（multipart）。 */
export async function apiUploadDocument(form: FormData): Promise<ImportResult> {
  const { data } = await http.post<ImportResult>(`${BASE}/upload`, form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 60000,
  });
  return data;
}

/** 编辑文献（标签、星标、元数据、可见范围）。 */
export async function apiUpdateDocument(
  id: string,
  payload: DocumentUpdatePayload,
): Promise<DocumentItem> {
  const { data } = await http.patch<DocumentItem>(`${BASE}/${id}`, payload);
  return data;
}

/**
 * 全库疑似重复扫描（B3）。
 *
 * 只读接口：扫一遍自己的库、返回分组，不改任何数据 —— 所以用 GET。
 * `threshold` 是标题包含度阈值，1.0 = 只认"一个标题完全包含另一个"。
 */
export async function apiScanDuplicates(threshold = 0.95): Promise<DuplicateScanResult> {
  const { data } = await http.get<DuplicateScanResult>("/library/duplicates/scan", {
    params: { threshold },
  });
  return data;
}

/**
 * 导出阅读材料包（C3）：文献 + 我的摘录 + 领域标注。
 *
 * ## 为什么用 POST
 *
 * 一次最多 200 个 id，放 query string 会超长（浏览器/代理上限 2KB~8KB）。
 * 语义上是"读"，但请求形体决定必须用 body。
 *
 * ## 为什么先取 blob 再解析文件名
 *
 * 后端返回的是附件流，文件名在 `Content-Disposition` 里（RFC 5987 编码的中文）。
 * 直接 `responseType: "json"` 会让错误响应也变成 blob —— 那样拦截器认不出
 * 后端的 `{code, message}`，用户只会看到"下载失败"而不是"所选文献没有摘录"。
 * 所以这里让 http 拦截器先按正常流程解析错误，成功时才是 blob。
 */
export async function apiExportDossier(payload: DossierExportPayload): Promise<void> {
  const response = await http.post(`${LIBRARY}/export/dossier`, payload, {
    responseType: "blob",
    // 200 篇 × 摘要可能几 MB，默认 15s 不够
    timeout: 120000,
  });
  const disposition = String(response.headers["content-disposition"] ?? "");
  const filename =
    filenameFromDisposition(disposition) ??
    stampedFilename(payload.title || "阅读材料包", payload.format ?? "markdown");
  saveBlob(new Blob([response.data]), filename);
}

/** 合并重复文献。 */
export async function apiMergeDocuments(id: string, sourceIds: string[]): Promise<MergeResult> {
  const { data } = await http.post<MergeResult>(`${BASE}/${id}/merge`, { source_ids: sourceIds });
  return data;
}

/** 删除文献。 */
export async function apiDeleteDocument(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/**
 * 给已有文献补挂原文 PDF。
 *
 * 注意别和 `apiUploadDocument` 搞混：那个是**新建**文献（会把文件当成一篇新论文去抽元数据），
 * 给已有文献挂原文必须走这个 `/fulltext` 接口，否则会被判重并丢弃文件。
 */
export async function apiAttachFulltext(
  id: string,
  file: File,
): Promise<{ document: DocumentItem; chunks: number; replaced: boolean }> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await http.post(`${BASE}/${id}/fulltext`, form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000,
  });
  return data;
}

/** OCR 识别结果（B3-29）。 */
export interface OcrResult {
  document: DocumentItem;
  chunks: number;
  pages_total: number;
  pages_ok: number;
  /** 识别不出内容的页（页码从 1 开始） */
  pages_failed: number[];
  /** 是否超过单次页数上限 */
  truncated: boolean;
  remaining_pages: number;
  /** 已知限制（双栏串行、超上限等） */
  warnings: string[];
}

/**
 * 对扫描版原文做 OCR 识别并写回分块（B3-29）。
 *
 * ## 超时必须放大到 120 秒以上
 *
 * 后端单次最多识别 60 页、200 DPI 下约 0.6–1.2 秒/页 —— 最坏 70 秒左右。
 * axios 默认超时远小于这个数，不显式设会得到「前端报错、后端却已经写入分块」
 * 这种状态不一致。这里给 180 秒，留出模型初始化的余量。
 *
 * ## 三种业务错误都由后端返回明确 code
 *
 *   409 NO_FULLTEXT        这篇没有原文文件
 *   409 TEXT_LAYER_PRESENT 有文字层，不需要 OCR
 *   503 OCR_UNAVAILABLE    引擎没装（message 里带安装命令）
 */
export async function apiOcrDocument(id: string): Promise<OcrResult> {
  const { data } = await http.post(`${BASE}/${id}/ocr`, null, { timeout: 180000 });
  return data;
}

/**
 * 取回原文文件，返回可直接给 `<embed>` / `<object>` 用的 blob URL。
 *
 * **为什么不用直接拼 URL**：本项目的鉴权是 Bearer token（`http.ts` 里手工塞
 * `Authorization` 头），不是 cookie。`<embed src="...">` 由浏览器自己发起请求，
 * **带不上这个头**，直接拼 URL 会 401。所以必须先由 axios 把文件拉成 blob，
 * 再用 `URL.createObjectURL` 生成同源临时地址。
 *
 * 两点约束：
 * 1. 调用方**必须**在组件卸载时 `URL.revokeObjectURL(url)`，否则大 PDF 会留在内存里。
 * 2. 不要改成 `?token=` 查询参数——token 会进入浏览器历史和访问日志。
 */
export async function apiFetchDocumentFileBlob(id: string): Promise<string> {
  const { data } = await http.get<Blob>(`${BASE}/${id}/file`, {
    responseType: "blob",
    // PDF 可能几 MB，默认 15s 不够
    timeout: 60000,
  });
  return URL.createObjectURL(data);
}

/* ---------------- 文献原文图表提取（菜单 #4） ---------------- */

/**
 * 从文献原文里提取图片，返回后端给出的访问路径。
 *
 * 两个必须注意的地方：
 * 1. **document_id 走 query，不是 JSON body**——后端签名是
 *    `def api_extract_images(document_id: uuid.UUID, ...)`，FastAPI 对单个标量参数
 *    默认按查询参数解析，写成 body 会 422。
 * 2. **返回值形如 `/api/v1/pdf_images/pdf-images/{owner}/{hash}.png`，自带 `/api/v1` 前缀**。
 *    取图时必须剥掉，否则会拼成 `/api/v1/api/v1/...` 打 404（见 apiFetchPdfImageBlob）。
 *
 * 逐页抽图 + 写 storage，大 PDF 会慢，默认 15 秒不够。
 */
export async function apiExtractPdfImages(documentId: string): Promise<string[]> {
  const { data } = await http.post<{ images: string[] }>("/pdf_images/extract", null, {
    params: { document_id: documentId },
    timeout: 120000,
  });
  return data.images ?? [];
}

/**
 * 按后端返回的路径取一张图的 Blob。
 *
 * 后端给的是 `/api/v1/pdf_images/...`，而 `http` 的 baseURL 已经是 `/api/v1`。
 * axios 不会识别「url 以 baseURL 开头」，它只做字符串拼接，所以整串传进去
 * 会变成 `/api/v1/api/v1/pdf_images/...`。这里按前缀剥一次。
 */
export async function apiFetchPdfImageBlob(imagePath: string): Promise<Blob> {
  const API_PREFIX = "/api/v1";
  const path = imagePath.startsWith(API_PREFIX) ? imagePath.slice(API_PREFIX.length) : imagePath;
  const { data } = await http.get<Blob>(path, {
    responseType: "blob",
    timeout: 60000,
  });
  return data;
}

/* ---------------- A 组：引文滚雪球 / 主题聚类 ---------------- */

/**
 * 取单篇文献（B3-13 顺带修）。
 *
 * 阅读器原来是「拉前 100 篇，再在里面找 `?document=` 那篇」——
 * 库超过 100 篇时（演示库 198 篇），从文献库点第 150 篇跳过来会**打开另一篇**，
 * 而且不报错。现在找不到就按 id 单独取一次。
 */
export async function apiGetDocument(documentId: string): Promise<DocumentItem> {
  const { data } = await http.get<DocumentItem>(`/library/documents/${documentId}`);
  return data;
}

/** 按引文关系扩展候选文献（只产出候选，不入库）。 */
export async function apiCitationExpand(payload: {
  document_ids: string[];
  direction: "references" | "citations";
  depth?: number;
  per_seed?: number;
}): Promise<CitationExpandResult> {
  const { data } = await http.post<CitationExpandResult>(`/library/citation-expand`, {
    direction: payload.direction,
    document_ids: payload.document_ids,
    depth: payload.depth ?? 1,
    per_seed: payload.per_seed ?? 20,
  });
  return data;
}

/**
 * 把勾选的引文候选入库（B3-12）。
 *
 * 只传 `{source, external_id}` —— **不传元数据**。改个 DOI 就能把 A 写成 B，
 * 而 `dedup_key` 会按它算，之后真导入 B 时被判成重复、静默跳过。
 * 服务端会自己按指针重新取一遍。
 */
export async function apiImportCitationCandidates(payload: {
  candidates: { source: string; external_id: string }[];
  visibility?: DocumentVisibility;
}): Promise<CitationImportResult> {
  const { data } = await http.post<CitationImportResult>(
    `/library/citation-expand/import`,
    {
      candidates: payload.candidates,
      visibility: payload.visibility ?? "private",
    },
  );
  return data;
}

/** 按标签共现做主题聚类。 */
export async function apiTopicClusters(): Promise<TopicClusterResult> {
  const { data } = await http.get<TopicClusterResult>(`/library/topics`);
  return data;
}

/** 导出参考文献（C-1）。返回文件流，由调用方触发下载。 */
export async function apiExportCitations(payload: {
  document_ids: string[];
  style: "gbt7714" | "apa" | "ieee" | "bibtex";
}): Promise<Blob> {
  const { data } = await http.post(`/library/citations/export`, payload, {
    responseType: "blob",
  });
  return data as Blob;
}

/** 文献库存量统计：总数 / 有全文 / 星标 / 我导入的。 */
export interface DocumentStats {
  total: number;
  with_file: number;
  starred: number;
  /**
   * 我自己导入的篇数，不含别人 team / public 的。
   *
   * 与 `total` 分开是必须的：新账号的起步提示要判断「这个人自己开始了吗」，
   * 用 `total` 会被团队共享文献撑大 —— 演示库里新号一进来就有 85 篇。
   */
  mine: number;
}

/**
 * 取文献库的存量统计。
 *
 * 单独一个接口而不是从列表推算：列表的 total 只说"总共几篇"，
 * 而页头比例条要的是"几篇能直接读全文"，只能聚合。
 */
export async function apiDocumentStats(): Promise<DocumentStats> {
  const { data } = await http.get<DocumentStats>(`${BASE}/stats`);
  return data;
}

/** 按月聚合的一格：month 是 "YYYY-MM"，count 是该月入库篇数 */
export interface TrendMonth {
  month: string;
  count: number;
}

/**
 * 取文献入库趋势（最近 N 个自然月）。
 *
 * 改造前是分页拉全量文献在本地数月份：198 篇要 2 次请求 / 226 KB，
 * 涨到 600 篇就是 5 次 / 565 KB，只为了画 6 个点。现在一次请求、几百字节。
 * 返回的月份是**补齐**的（空月 count=0），前端不要再补零。
 */
export async function apiDocumentTrend(months = 6): Promise<TrendMonth[]> {
  const { data } = await http.get<{ months: TrendMonth[] }>(`${BASE}/trend`, {
    params: { months },
  });
  return data.months;
}

/* ---------------- 趋势雷达（P7，2026-12-16） ---------------- */

/** 一个方向（学科）在窗口内逐年的文献数。 */
export interface TrendDirection {
  subject: string;
  total: number;
  /** 逐年计数：{"2022": 5, ...}（缺的年份补 0） */
  by_year: Record<string, number>;
  peak_year: number | null;
  peak_count: number;
}

/** 一个热词逐年的文献数 + 升降温判定。 */
export interface TrendHotTerm {
  term: string;
  total: number;
  by_year: Record<string, number>;
  /** 窗口前半段合计 / 后半段合计（5 年窗口：前 2 年 vs 后 2 年） */
  early: number;
  recent: number;
  delta: number;
  /** up / down / flat */
  trend: string;
}

export interface TrendRadar {
  years: number[];
  directions: TrendDirection[];
  window_total: number;
  total_visible: number;
  /** 年份为空 → 单列，不混入任何一年 */
  no_year: number;
  /** 年份早于窗口 → 单列 */
  older: number;
  no_subject: number;
  hot_terms: TrendHotTerm[];
  min_term_docs: number;
  note: string;
}

/**
 * 取趋势雷达（近 N 年 × 方向文献数 + 标题热词迁移）。
 *
 * 纯查询：后端只读，不做预测；年份为空 / 早于窗口的单列在 `no_year` / `older` 里。
 */
export async function apiLibraryTrends(
  params: { years?: number; top_terms?: number } = {},
): Promise<TrendRadar> {
  /* ⚠️ 不能写 `${BASE}/trends`：本文件的 BASE 是 `/library/documents`，
     拼出来是 `/library/documents/trends` —— 会撞上 `/documents/{document_id}`，
     后端报 `document_id: Input should be a valid UUID`（422），页面只会显示
     「内容没能加载出来」。这个接口挂在 `/library/trends`（与 `document_trend`
     的 `/library/documents/trend` 不是同一个）。 */
  const { data } = await http.get<TrendRadar>("/library/trends", {
    params: {
      years: params.years ?? 5,
      top_terms: params.top_terms ?? 15,
    },
  });
  return data;
}

/* ---------------- 文献附件（B3-5） ---------------- */

/** 一个附件。`kind` 是 fulltext / supplement / dataset / letter / note / other。 */
export interface DocumentAttachmentItem {
  id: string;
  document_id: string;
  kind: string;
  filename: string;
  size: number | null;
  content_type: string | null;
  uploaded_by: string | null;
  created_at: string;
}

export interface DocumentAttachmentList {
  document_id: string;
  items: DocumentAttachmentItem[];
  /** 有没有原文。前端据此决定「打开原文」是否可点 —— 不要自己从 items 里推。 */
  has_fulltext: boolean;
}

export async function apiListAttachments(documentId: string): Promise<DocumentAttachmentList> {
  const { data } = await http.get<DocumentAttachmentList>(
    `${BASE}/${documentId}/attachments`,
  );
  return data;
}

/** 挂一个附件（不重建分块；想让 PDF 可全文检索请用 apiAttachFulltext）。 */
export async function apiUploadAttachment(
  documentId: string,
  file: File,
  kind = "other",
): Promise<DocumentAttachmentItem> {
  const form = new FormData();
  form.append("file", file);
  form.append("kind", kind);
  const { data } = await http.post<DocumentAttachmentItem>(
    `${BASE}/${documentId}/attachments`,
    form,
    // 必须显式写，否则 FastAPI 报 `file: Field required`（项目里已踩过两次）
    { headers: { "Content-Type": "multipart/form-data" }, timeout: 120000 },
  );
  return data;
}

export async function apiDeleteAttachment(
  documentId: string,
  attachmentId: string,
): Promise<void> {
  await http.delete(`${BASE}/${documentId}/attachments/${attachmentId}`);
}

/**
 * 下载附件。
 *
 * 与 `apiDownloadDocument` 同理：token 是 **Bearer 头不是 cookie**，
 * `<a href>` 带不上头，必须走 axios 拿 blob 再 createObjectURL。
 */
export async function apiDownloadAttachment(
  attachmentId: string,
  filename: string,
): Promise<void> {
  const { data } = await http.get<Blob>(`/library/attachments/${attachmentId}/file`, {
    responseType: "blob",
  });
  saveBlob(new Blob([data]), filename);
}


/* ---------------- 保存的检索（B3-6）：侧栏「智能分类」 ---------------- */

const SAVED_BASE = "/library/saved-searches";

export async function apiListSavedSearches(): Promise<SavedSearch[]> {
  const { data } = await http.get<{ items: SavedSearch[] }>(SAVED_BASE);
  return data.items;
}

export async function apiCreateSavedSearch(payload: {
  name: string;
  query: SavedSearchQuery;
}): Promise<SavedSearch> {
  const { data } = await http.post<SavedSearch>(SAVED_BASE, payload);
  return data;
}

export async function apiUpdateSavedSearch(
  id: string,
  payload: { name?: string; query?: SavedSearchQuery },
): Promise<SavedSearch> {
  const { data } = await http.patch<SavedSearch>(`${SAVED_BASE}/${id}`, payload);
  return data;
}

export async function apiDeleteSavedSearch(id: string): Promise<void> {
  await http.delete(`${SAVED_BASE}/${id}`);
}


/* ---------------- 检索框自动补全（B3-11） ---------------- */

/**
 * 按标题 / 作者取补全候选。
 *
 * 前后端都有一道「少于 2 个字符就不查」的闸：
 * 前端那道是为了**不发请求**（每敲一个字都发会把接口打成筛子），
 * 后端那道是因为接口是公开的、别处也可能调。
 */
export async function apiSuggestDocuments(q: string, limit = 8): Promise<SuggestItem[]> {
  const { data } = await http.get<{ items: SuggestItem[] }>("/library/suggest", {
    params: { q, limit },
  });
  return data.items;
}


/* ---------------- 文献标注（B3-14） ---------------- */

/** 某篇文献下**我的**标注。可选按页过滤。 */
export async function apiListAnnotations(
  documentId: string,
  page?: number,
): Promise<{ items: DocumentAnnotation[]; total: number }> {
  const { data } = await http.get<{ items: DocumentAnnotation[]; total: number }>(
    `/library/documents/${documentId}/annotations`,
    { params: page === undefined ? {} : { page } },
  );
  return data;
}

export async function apiCreateAnnotation(
  documentId: string,
  payload: AnnotationCreatePayload,
): Promise<DocumentAnnotation> {
  const { data } = await http.post<DocumentAnnotation>(
    `/library/documents/${documentId}/annotations`,
    payload,
  );
  return data;
}

/**
 * 改颜色 / 备注。
 *
 * `comment: null` 是**清空**（不是「不改」）—— 后端按 `exclude_unset` 判，
 * 所以 `undefined` 的键不会被序列化进请求体。传 `undefined` 就真的不改。
 */
export async function apiUpdateAnnotation(
  annotationId: string,
  payload: { color?: DocumentAnnotation["color"]; comment?: string | null },
): Promise<DocumentAnnotation> {
  const { data } = await http.patch<DocumentAnnotation>(
    `/library/annotations/${annotationId}`,
    payload,
  );
  return data;
}

export async function apiDeleteAnnotation(annotationId: string): Promise<void> {
  await http.delete(`/library/annotations/${annotationId}`);
}

/* ---------------- 引用网络（B3-23） ---------------- */

/**
 * 以这篇文献为中心的引用网络。
 *
 * ## 为什么不是 `/citation-expand`
 *
 * 那个接口回的是「候选列表」（给勾选入库用），没有边；这里要的是图。
 * 两者形状不同，不能共用响应模型 —— 列表关心「哪些还没入库」，图关心「谁连谁」。
 *
 * `direction`：`references` = 它引用的（往后滚），`citations` = 引用它的（往前滚）。
 */
export async function apiDocumentCitationGraph(
  documentId: string,
  options: { direction?: "references" | "citations"; limit?: number } = {},
): Promise<CitationGraph> {
  const { data } = await http.get<CitationGraph>(
    `/library/documents/${documentId}/citation-graph`,
    {
      params: {
        direction: options.direction ?? "references",
        limit: options.limit ?? 20,
      },
      // 要现打 Crossref / S2，默认 15s 不够（一篇 200 条参考文献的综述会很慢）
      timeout: 60000,
    },
  );
  return data;
}

/**
 * 导出这篇文献下**我的**标注，直接触发下载（B3-16）。
 *
 * ## 为什么不返回文本让调用方自己存
 *
 * 文件名只有响应头里有（后端按 RFC 5987 编了中文）。返回文本再让调用方拼文件名，
 * 等于把「文献标题里的 `/ : ?` 要不要替换、长标题怎么截」复制到第二个地方 ——
 * 后端已经算过一遍，前端再算一遍就多一处会分叉的实现。
 *
 * ## `responseType: "blob"` 的坑与 `apiExportDossier` 相同
 *
 * 接口按 JSON 返回错误（`{code, message}`），网关层会先按正常流程解析错误，
 * 只有成功响应才落到这里当 blob。所以 422「还没有标注」仍然是一条能读懂的提示，
 * 而不是「下载失败」。
 */
export async function apiExportAnnotations(documentId: string): Promise<void> {
  const response = await http.get(`${LIBRARY}/documents/${documentId}/annotations/export`, {
    responseType: "blob",
  });
  const disposition = String(response.headers["content-disposition"] ?? "");
  const filename = filenameFromDisposition(disposition) ?? stampedFilename("标注", "md");
  saveBlob(new Blob([response.data]), filename);
}

/** 「存为笔记」的结果。`included < total` 时正文被按整条截断过。 */
export interface AnnotationNoteResult {
  note: ApiNote;
  total: number;
  included: number;
  truncated: boolean;
}

/**
 * 把标注汇总存成一条文献笔记（B3-16）。
 *
 * 正文由后端生成，与「导出 MD」是**同一份 Markdown**：两处各拼一份的话，
 * 笔记里写的和下载到的迟早不是同一件东西。
 */
export async function apiSaveAnnotationsAsNote(
  documentId: string,
): Promise<AnnotationNoteResult> {
  const { data } = await http.post<AnnotationNoteResult>(
    `${LIBRARY}/documents/${documentId}/annotations/to-note`,
  );
  return data;
}
