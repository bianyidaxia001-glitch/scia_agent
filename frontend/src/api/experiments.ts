/** 实验记录接口（菜单 #6 左栏）。 */

import { http } from "@/api/http";

const BASE = "/experiment-records";

export type ExperimentStatus = "planning" | "running" | "finished" | "failed";

/** 单条指标：名称、数值、单位。value 允许文本（如「未测」）。 */
export interface MetricItem {
  name: string;
  value: number | string;
  unit: string | null;
}

export interface ExperimentRecord {
  id: string;
  owner_id: string;
  title: string;
  topic_plan_id: string | null;
  status: ExperimentStatus;
  /** 材料 / 设备 / 工艺参数，自由键值。 */
  conditions: Record<string, unknown>;
  metrics: MetricItem[];
  /** 后端从 metrics 归一化出的数值检索键，前端只读。 */
  metrics_key: Record<string, number>;
  /** 图表引用。后端保证每项是 {key, name, size}。 */
  figure_refs: FigureRef[];
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExperimentListResponse {
  items: ExperimentRecord[];
  total: number;
}

/**
 * 一条图表引用。
 *
 * 后端只存 `{key, name, size}`：key 是存储键（真相），name 是原始文件名，
 * size 用于展示体积。**不含 URL**，URL 由前端按 key 拼——
 * 这样换部署前缀（如 /scia/）时历史数据不会失效。
 */
export interface FigureRef {
  key: string;
  name: string;
  size: number;
}

/** 单张上限，与后端 MAX_FIGURE_BYTES 保持一致；前端先挡一次省一次往返。 */
export const MAX_FIGURE_BYTES = 10 * 1024 * 1024;

/** 一条记录的图表数量上限，与后端 MAX_FIGURES_PER_RECORD 一致。 */
export const MAX_FIGURES_PER_RECORD = 20;

export const ALLOWED_FIGURE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".webp"];

export interface ExperimentPayload {
  title: string;
  topic_plan_id?: string | null;
  status?: ExperimentStatus;
  conditions?: Record<string, unknown>;
  metrics?: MetricItem[];
  notes?: string | null;
}

export interface ExperimentQuery {
  status?: ExperimentStatus | "";
  page?: number;
  page_size?: number;
  /** 只看某课题（B2-11）*/
  project_id?: string;
  /** 只看未分类（B2-12）*/
  uncategorized?: boolean;
}

export async function apiListExperiments(
  params: ExperimentQuery = {}
): Promise<ExperimentListResponse> {
  const { data } = await http.get<ExperimentListResponse>(BASE, {
    params: {
      status: params.status || undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 50,
      // 课题过滤（B2-11）：**必须显式列出**。这个函数把参数逐个重建，
      // 不列就会被静默丢弃 —— 实测「切了课题但列表不变」且不报错。
      project_id: params.project_id || undefined,
      uncategorized: params.uncategorized ? true : undefined,
    },
  });
  return data;
}

export async function apiCreateExperiment(
  payload: ExperimentPayload
): Promise<ExperimentRecord> {
  const { data } = await http.post<ExperimentRecord>(BASE, payload);
  return data;
}

export async function apiUpdateExperiment(
  id: string,
  payload: Partial<ExperimentPayload>
): Promise<ExperimentRecord> {
  const { data } = await http.patch<ExperimentRecord>(`${BASE}/${id}`, payload);
  return data;
}

export async function apiDeleteExperiment(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

// ---------- 图表（菜单 #6 左栏「我的实验数据+图表」） ----------

/**
 * 给实验记录上传一张图表，返回更新后的整条记录。
 *
 * **必须显式写 `Content-Type: multipart/form-data`。**
 * `http` 实例在 create 时设了默认 `application/json`，axios 对「已设置的类型」
 * 不会再自动改成 multipart，于是请求带着 application/json 且**没有 boundary**，
 * FastAPI 解析不出表单，报 `file: Field required`（实测踩过）。
 * 浏览器会在此基础上补 boundary，所以这里只写类型即可。
 */
export async function apiUploadExperimentFigure(
  id: string,
  file: File
): Promise<ExperimentRecord> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await http.post<ExperimentRecord>(
    `${BASE}/${id}/figures`,
    form,
    {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 60_000,
    }
  );
  return data;
}

/**
 * 删除一张图表。
 *
 * key 走 query 而不是 body：`http.delete` 的第二个参数是 config 不是 body，
 * 想传 body 得写 `{ data: ... }`，而部分代理会丢掉 DELETE 的 body。
 */
export async function apiDeleteExperimentFigure(
  id: string,
  key: string
): Promise<ExperimentRecord> {
  const { data } = await http.delete<ExperimentRecord>(
    `${BASE}/${id}/figures`,
    { params: { key } }
  );
  return data;
}

/**
 * 按存储键取图表二进制。
 *
 * 鉴权是 Bearer token，`<img src>` 带不上 Authorization 头，
 * 所以必须由 axios 拉成 blob 再 `URL.createObjectURL`（调用方负责 revoke）。
 *
 * 走的是 `/pdf_images/{key}` 这个通用取文件接口：它内部只做
 * `storage.resolve` + `FileResponse`，不限定键来源，已有鉴权与目录穿越测试。
 * 为实验图表再写一个同样的接口只会多一处重复代码。
 */
export async function apiFetchExperimentFigureBlob(key: string): Promise<Blob> {
  const { data } = await http.get<Blob>(`/pdf_images/${key}`, {
    responseType: "blob",
    timeout: 60_000,
  });
  return data;
}

// ---------- 对比（菜单 #6 右栏） ----------

/** 文献里抽到的一个数值，带原文片段供核对。 */
export interface LiteratureMetric {
  metric: string;
  matched_term: string;
  value: number;
  unit: string;
  chunk_index: number;
  quote: string;
}

export interface CompareRow {
  metric: string;
  /** 我的实验值；未录入时为 null。 */
  mine: number | null;
  /** 文献中的最高值；文献里没有时为 null。 */
  literature_best: number | null;
  literature: LiteratureMetric[];
  /** 我的值 - 文献最高值；任一方缺失时为 null（不是 0）。 */
  delta: number | null;
  delta_pct: number | null;
}

export interface ComparedDocument {
  id: string;
  title: string;
  year: number | null;
  chunk_count: number;
  metric_hits: number;
}

export interface CompareResult {
  record_id: string;
  rows: CompareRow[];
  documents: ComparedDocument[];
  notes: string[];
}

/**
 * 与文献同指标数值对比。
 *
 * 会逐篇扫描文献分块并抽取数值，比普通接口慢，单设 60 秒超时。
 */
export async function apiCompareExperiment(
  id: string,
  documentIds: string[] = []
): Promise<CompareResult> {
  const { data } = await http.post<CompareResult>(
    `${BASE}/${id}/compare`,
    { document_ids: documentIds },
    { timeout: 60_000 }
  );
  return data;
}

// ---------- 差距分析与建议（菜单 #6 底部） ----------

export interface AdviceItem {
  metric: string;
  gap_analysis: string;
  suggestion: string;
  /** high / medium / low；low 表示仅供参考。 */
  confidence: string;
}

export interface AdviceResult {
  record_id: string;
  /** 无可比数据时为 true，此时未调用大模型。 */
  skipped: boolean;
  summary: string;
  items: AdviceItem[];
  caveats: string[];
  compared: CompareResult | null;
}

/**
 * 基于文献对比生成差距分析与调整建议。
 *
 * 内部会调大模型，耗时较长，单设 120 秒超时。
 */
export async function apiAdviseExperiment(
  id: string,
  documentIds: string[] = []
): Promise<AdviceResult> {
  const { data } = await http.post<AdviceResult>(
    `${BASE}/${id}/advice`,
    { document_ids: documentIds },
    { timeout: 120_000 }
  );
  return data;
}
