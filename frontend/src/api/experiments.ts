/** 实验记录接口（菜单 #6 左栏）。 */

import { http } from "@/api/http";

const BASE = "/experiment-records";

export type ExperimentStatus = "planning" | "running" | "finished" | "failed";

/** 单条指标：名称、数值、单位。value 允许文本（如「未测」）。 */
export interface MetricItem {
  name: string;
  value: number | string;
  unit: string | null;
  /** 标准差（D3）。为空表示这个指标没有重复测量、不画误差线 */
  sd?: number | null;
  /** 样本量 n。SEM 与 95%CI 需要它；只画 SD 时可以不填 */
  n?: number | null;
}

/**
 * 一条执行步骤（B5-19）。
 *
 * `done_at` 是 ISO 字符串（带时区），**由服务端写** —— 前端传了也会被覆盖。
 * 原因很实际：前端时钟不可信（改系统时间、时区错配），而这个字段是用来
 * 回顾「我那天到底做没做」的，错了就失去意义。
 */
export interface ExperimentStep {
  /** 匹配键。勾选靠它对上「哪一步」——按下标匹配在删步骤后会错位。 */
  id: string;
  text: string;
  done: boolean;
  done_at: string | null;
  note: string | null;
}

/** 四个分页（B5-20）。顺序即页签顺序。 */
export type SectionTab = "overview" | "process" | "results" | "files";

/**
 * 区块类型。
 *
 * `text` / `table` 自带内容；`metrics` / `files` 是**系统块** ——
 * 它们只是「在这个位置渲染记录自身的 metrics / figure_refs」，不存副本。
 * 存副本会造出两个真相（metrics 已被对比页、差距分析、图表回传三处消费）。
 */
export type SectionType = "text" | "table" | "metrics" | "files";

export interface SectionContent {
  text: string;
  columns: string[];
  rows: string[][];
}

export interface ExperimentSection {
  id: string;
  tab: SectionTab;
  title: string;
  type: SectionType;
  content: SectionContent;
}

/**
 * 一条修改留痕（B5-22）。
 *
 * **只记字段名不存快照**：想知道「原来是啥」看记录当前值即可 ——
 * 实验数据改错了应该重测，而不是从历史恢复一个旧值（那会让你分不清
 * 手里的数据是哪一版）。
 */
export interface ExperimentRevision {
  /** ISO 时间（带时区），由服务端写 */
  at: string;
  by_id: string;
  /** 当时的名字快照 —— 用户改名后仍能看出「当时是谁改的」 */
  by_name: string;
  /** 改动的字段英文名（`title` / `metrics` / `steps` …） */
  fields: string[];
  /** 中文摘要，如「改了 标题、指标」 */
  summary: string;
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
  /** 执行步骤（B5-19）。老记录是 []，不是 null。 */
  steps: ExperimentStep[];
  /** 结构化区块（B5-20）。老记录是 []，不是 null。 */
  sections: ExperimentSection[];
  /** 修改留痕（B5-22）。时间正序；列表接口只带最近 5 条。 */
  revisions: ExperimentRevision[];
  created_at: string;
  updated_at: string;
}

export interface ExperimentListResponse {
  items: ExperimentRecord[];
  total: number;
}

/** 出图数据（D1）：可选轴 + 当前选择对应的点。 */
export interface ExperimentChartPoint {
  record_id: string;
  title: string;
  x: number;
  y: number;
  /** 原始文本（`"200 W"`），界面上显示它比显示 `200` 更可读 */
  x_raw: string;
  y_raw: string;
  /** 标准差（D3）。为空表示该点没有重复测量 */
  sd: number | null;
  /** 样本量。SEM / 95%CI 需要它 */
  n: number | null;
}

export interface ExperimentChartData {
  /** 可作为 X 轴的条件键（来自多条记录，按首次出现排序） */
  x_keys: string[];
  /** 可作为 Y 轴的指标键 */
  y_keys: string[];
  series: ExperimentChartPoint[];
  /** 缺任一侧键、未计入的记录数。「五条实验只出两个点」要靠它解释 */
  skipped: number;
  total_records: number;
  /** 当前 Y 轴上有几个点带 sd（D3）。决定误差线默认开不开 */
  with_sd: number;
  /** 其中还带 n 的有几个。SEM / 95%CI 需要 n */
  with_n: number;
}

/**
 * 一条实验的「出图」数据。
 *
 * 不传 `xKey` / `yKey` 时只返回可选轴 —— 面板首次打开就靠这个填下拉框。
 *
 * **注意它取的是「同课题的全部实验」，不是这一条**：一条记录只有一组参数，
 * 单条只能画一个点。`recordId` 只用来确定看哪批数据与做归属校验。
 */
export async function apiGetExperimentChartData(
  recordId: string,
  xKey?: string,
  yKey?: string,
): Promise<ExperimentChartData> {
  const { data } = await http.get<ExperimentChartData>(
    `${BASE}/${recordId}/chart-data`,
    { params: { x_key: xKey ?? null, y_key: yKey ?? null } },
  );
  return data;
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

/**
 * 一个附件（B5-21）。
 *
 * **不含 URL**：URL 由前端按 `id` + `record_id` 拼。
 * 存进响应里会在换部署前缀（如 `/scia/`）后失效 —— 与 `FigureRef` 同一条口径。
 */
export interface ExperimentAttachment {
  id: string;
  record_id: string;
  filename: string;
  size: number;
  content_type: string | null;
  /** 展示用类型名（数据表 / 表格 / PDF / 文本 / 压缩包），不参与校验 */
  kind: string;
  created_at: string;
}

/** 附件白名单，与后端 `ALLOWED_SUFFIXES` 一致；前端先挡一次省一次往返。 */
export const ALLOWED_ATTACHMENT_SUFFIXES = [".csv", ".xlsx", ".pdf", ".txt", ".zip"] as const;

/** 单文件上限 50 MB，与后端 `MAX_ATTACHMENT_BYTES` 一致。 */
export const MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024;

/** 一条记录最多 20 个，与后端 `MAX_ATTACHMENTS_PER_RECORD` 一致。 */
export const MAX_ATTACHMENTS_PER_RECORD = 20;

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
  /** 结构化区块（B5-20）。整份替换 */
  sections?: ExperimentSection[];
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
  file: File,
  /**
   * 追溯信息（B5-23）。**传了就让链路更准，不传也能工作。**
   *
   * - `sourceDocIds` 是这次对比实际看的文献。不传时服务端从选题方案推导，
   *   但方案引用的是 A/B、用户可能手选了 C —— 那会追到没看过的文章；
   * - `compareAt` 是点「对比」的时刻。不传用上传时刻，两者可能差十几分钟；
   * - `draftKey` 是图表草稿的稳定 id，用来把「同一份草稿改了几版」串起来。
   */
  lineage?: {
    sourceDocIds?: string[];
    compareAt?: string;
    draftKey?: string;
  }
): Promise<ExperimentRecord> {
  const form = new FormData();
  form.append("file", file);
  if (lineage?.sourceDocIds?.length) {
    form.append("source_doc_ids", lineage.sourceDocIds.join(","));
  }
  if (lineage?.compareAt) {
    form.append("compare_at", lineage.compareAt);
  }
  if (lineage?.draftKey) {
    form.append("figure_draft_key", lineage.draftKey);
  }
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

/** 追溯链里的一篇文献（B5-23）。 */
export interface LineageDocument {
  id: string;
  title: string;
  year: number | null;
  venue: string | null;
  /** 是否还能打开。当前实现里不可见的文献直接不返回，所以恒为 true。 */
  available: boolean;
}

/** 追溯链里的一张图。 */
export interface LineageFigure {
  key: string;
  name: string;
  /** {record_id, compare_at, figure_draft_key, source_doc_ids}；老数据为空对象 */
  derived_from: Record<string, unknown>;
}

/** 一条实验记录的完整来源链（B5-23）。 */
export interface ExperimentLineage {
  record_id: string;
  record_title: string;
  status: string;
  topic_plan_id: string | null;
  topic_plan_title: string | null;
  documents: LineageDocument[];
  figures: LineageFigure[];
  /** 给用户看的提示，如「有 1 篇来源文献已不可见」 */
  notes: string[];
}

/**
 * 取一条实验记录的来源链：文献 → 选题方案 → 指标 → 图。
 *
 * **不用它替代列表接口**：追溯是低频动作（写方法部分、答辩前核对），
 * 而列表每次都要读。所以后端单独开了一个端点，不塞进 `ExperimentRecord`。
 */
export async function apiExperimentLineage(
  id: string
): Promise<ExperimentLineage> {
  const { data } = await http.get<ExperimentLineage>(`${BASE}/${id}/lineage`);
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

// ---------- 修改留痕（B5-22） ----------

/**
 * 全量留痕（最新在前）。
 *
 * 记录详情里的 `revisions` 只带最近 5 条 —— 那一栏放不下更多。
 * 要看完整历史用这个。
 */
export async function apiListExperimentRevisions(
  recordId: string
): Promise<ExperimentRevision[]> {
  const { data } = await http.get<ExperimentRevision[]>(
    `${BASE}/${recordId}/revisions`
  );
  return data;
}

// ---------- 附件（B5-21） ----------

export async function apiListExperimentAttachments(
  recordId: string
): Promise<ExperimentAttachment[]> {
  const { data } = await http.get<ExperimentAttachment[]>(
    `${BASE}/${recordId}/attachments`
  );
  return data;
}

/**
 * 上传一个附件。
 *
 * **必须显式写 `Content-Type: multipart/form-data`** —— 与图表上传同一个坑：
 * `http` 实例默认 `application/json`，axios 对已设置的类型不会再改，
 * 于是请求没有 boundary，FastAPI 报 `file: Field required`。
 */
export async function apiUploadExperimentAttachment(
  recordId: string,
  file: File
): Promise<ExperimentAttachment> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await http.post<ExperimentAttachment>(
    `${BASE}/${recordId}/attachments`,
    form,
    { headers: { "Content-Type": "multipart/form-data" }, timeout: 120_000 }
  );
  return data;
}

export async function apiDeleteExperimentAttachment(
  recordId: string,
  attachmentId: string
): Promise<void> {
  await http.delete(`${BASE}/${recordId}/attachments/${attachmentId}`);
}

/**
 * 取附件的二进制（用于本地下载）。
 *
 * ## 为什么不能直接用 `<a href>` 下载
 *
 * 鉴权是 **Bearer token**（不是 cookie），`<a href>` / `<img src>` 都带不上
 * `Authorization` 头 → 401。必须由 axios 拉成 blob，再用 `URL.createObjectURL`
 * 触发下载，最后 `revokeObjectURL` 释放。
 *
 * 走的是**强制下载端点**（`Content-Disposition: attachment` + `nosniff`）——
 * 不能复用 `/pdf_images/{key}`，那个是内联返回，csv/txt 里的 HTML 会被渲染。
 */
export async function apiFetchExperimentAttachmentBlob(
  recordId: string,
  attachmentId: string
): Promise<Blob> {
  const { data } = await http.get<Blob>(
    `${BASE}/${recordId}/attachments/${attachmentId}/file`,
    { responseType: "blob", timeout: 120_000 }
  );
  return data;
}

// ---------- 执行步骤（B5-19） ----------

/**
 * 整份替换步骤。
 *
 * 只有一个写入口：勾选、改名、增删、改 note 都走这里。
 * 分成五个接口会有五处权限校验与五套完成时间逻辑，而 `done_at` 的判定
 * 只该存在一个地方（后端 `normalize_steps`）。
 */
export async function apiUpdateExperimentSteps(
  id: string,
  steps: ExperimentStep[]
): Promise<ExperimentRecord> {
  const { data } = await http.patch<ExperimentRecord>(`${BASE}/${id}/steps`, { steps });
  return data;
}

/**
 * 把一条实验方案转成执行步骤，**整份替换**现有步骤。
 *
 * 替换而不是追加：重选方案时两套参数并排堆着，做实验容易按错 ——
 * 那比「多删几条步骤」严重。已有步骤时前端会先确认一次。
 */
export async function apiStepsFromPlan(
  id: string,
  planId: string
): Promise<ExperimentRecord> {
  const { data } = await http.post<ExperimentRecord>(
    `${BASE}/${id}/steps:from-plan`,
    { plan_id: planId }
  );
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
