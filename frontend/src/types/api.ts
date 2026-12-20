/** 与后端 Pydantic Schema 对齐的前端类型定义。 */

export type UserRole = "admin" | "mentor" | "member" | "guest";
export type UserStatus = "pending" | "approved" | "rejected" | "disabled";

export interface UserPublic {
  id: string;
  email: string;
  username: string;
  full_name: string;
  role: UserRole;
  status: UserStatus;
  created_at: string;
  last_login_at: string | null;
  /** 名下导师 id（仅 member 有值）。管理端用它显示「当前导师」。 */
  mentor_id?: string | null;
}

export interface RegisterPayload {
  email: string;
  username: string;
  password: string;
  full_name: string;
}

export interface RegisterResponse {
  user: UserPublic;
  message: string;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: UserPublic;
}

export interface UserPage {
  total: number;
  page: number;
  page_size: number;
  items: UserPublic[];
}

/* ---------------- 导师工作台（菜单 #13） ---------------- */

/** 导师视图里一个学生一行的统计。刻意不含任何正文内容字段。 */
export interface StudentOverview {
  id: string;
  username: string;
  full_name: string | null;
  email: string;
  role: UserRole;
  document_count: number;
  topic_count: number;
  experiment_count: number;
  /* 2026-11-27（P5-㉖）补的四段计数 + 两个待办计数。
     原来只有前三个，导师端 8 段时间轴的后四段无从判断，
     只能显示成"全是未开始"——那比不显示更误导（看起来像学生什么都没做）。
     可选是因为老接口可能还没带上，缺失时按 0 处理而不是崩。 */
  idea_count?: number;
  /** 综述篇数（B6-1）。九段流水线的第六段用它点灯。 */
  review_count?: number;
  paper_count?: number;
  submission_count?: number;
  achievement_count?: number;
  /** 待办：drafting 状态的论文数（时间轴徽标） */
  draft_paper_count?: number;
  /** 待办：未到终态的投稿数（不含 accepted / rejected） */
  pending_submission_count?: number;
  last_activity_at: string | null;
  /* 2026-11-28（B2 停滞预警）：最近一条产出记录的时间，**不含登录**。
     `last_activity_at` 把登录算作活动，于是「每天登录、一条记录不建」的学生
     在导师眼里是"活跃"——而那恰好是最该找的人。
     可选：老接口不返回它，前端会退回 last_activity_at（偏乐观但不自相矛盾）。 */
  last_record_at?: string | null;
}

export interface MentorOverviewResponse {
  students: StudentOverview[];
  total: number;
}

/** 一条最近记录：只有标题与时间。documents 没有 status，为 null。 */
export interface RecentItem {
  id: string;
  title: string;
  created_at: string;
  status: string | null;
}

export interface StudentDetailResponse {
  student: StudentOverview;
  recent_documents: RecentItem[];
  recent_topics: RecentItem[];
  recent_experiments: RecentItem[];
}

/* ---------------- 导师与学生交互（UI-05） ---------------- */

/** 留言类型：指导意见 / 待办事项。 */
export type MentorFeedbackKind = "advice" | "task";

/** 处理状态：待处理 / 学生已办。 */
export type MentorFeedbackStatus = "pending" | "done";

/** 留言附件。`side` 区分是导师给的资料还是学生交的作业。 */
export interface MentorAttachment {
  id: string;
  side: "mentor" | "student";
  file_name: string;
  file_size: number;
  content_type: string | null;
  created_at: string;
}

export interface MentorFeedback {
  id: string;
  mentor_id: string;
  /** 导师显示名（后端算好，前端不再拼） */
  mentor_name: string;
  student_id: string;
  student_name: string;
  kind: MentorFeedbackKind;
  content: string;
  status: MentorFeedbackStatus;
  /** 学生已读时间；为 null 表示还没看 */
  read_at: string | null;
  /** 学生标记已办的时间 */
  done_at: string | null;
  /** 学生回给导师的话；未回复为 null（不是空串） */
  student_reply: string | null;
  /** 回复时间；未回复为 null */
  replied_at: string | null;
  /** 附件（导师资料 + 学生作业）。后端保证是数组，不会是 null */
  attachments: MentorAttachment[];
  created_at: string;
}

export interface MentorFeedbackList {
  items: MentorFeedback[];
  total: number;
  /** 其中未读条数 */
  unread: number;
  /** 其中未办条数 */
  pending: number;
}

export interface MentorFeedbackCreatePayload {
  kind: MentorFeedbackKind;
  content: string;
}

export interface MentorFeedbackUpdatePayload {
  read?: boolean;
  status?: MentorFeedbackStatus;
}

export interface ApprovePayload {
  role: UserRole;

  reason?: string | null;
}

export interface RejectPayload {
  reason: string;
}

export interface AuditLogPublic {
  id: string;
  actor_id: string | null;
  actor_email: string | null;
  action: string;
  result: string;
  target_type: string | null;
  target_id: string | null;
  reason: string | null;
  ip_address: string | null;
  detail: Record<string, unknown> | null;
  created_at: string;
}

export interface AuditLogPage {
  total: number;
  page: number;
  page_size: number;
  items: AuditLogPublic[];
}

export interface HealthResponse {
  status: string;
  app: string;
  version: string;
  env: string;
}

export interface ReadinessResponse {
  status: string;
  checks: Record<string, boolean>;
}

// ---------------- 文献库（FR2.1 / FR2.2 / FR2.4） ----------------

export type DocumentSource =
  | "pdf"
  | "bibtex"
  | "ris"
  | "doi"
  | "link"
  | "manual"
  /** 引文扩展导入（B3-12）：元数据由服务端按 source+external_id 重新取 */
  | "citation";
export type DocumentVisibility = "private" | "team" | "public";

export interface DocumentItem {
  id: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  doi: string | null;
  abstract: string | null;
  keywords: string[];
  url: string | null;
  source_type: DocumentSource;
  /** 来源渠道（crossref / arxiv / pdf / bibtex…，B3-8）。与 source_type 不是一回事。 */
  source: string | null;
  /** 卷 / 期 / 页（B3-8）：GB/T 7714 的期刊条目要用 */
  volume: string | null;
  issue: string | null;
  pages: string | null;
  publisher: string | null;
  metadata_confidence: number | null;
  tags: string[];
  is_starred: boolean;
  visibility: DocumentVisibility;
  owner_id: string;
  /**
   * 所属研究方向（`null` = 未分类）。
   *
   * 后端 `DocumentBrief` 一直有这个字段，但前端类型漏了 —— 于是 C4 拖拽
   * 判「已经在这个方向里了」时读不到它（TS 报错才发现，这算是类型系统帮了忙）。
   * 缺了它的实际后果是：拖回原处也会提交一次，`updated_at` 被刷，
   * 按「最近更新」排的视图会把那条莫名其妙顶到最前。
   */
  project_id?: string | null;
  file_name: string | null;
  file_size: number | null;
  /**
   * 有没有**可读取的**原文（后端 `Document.has_file`，等价于 `file_key` 非空）。
   *
   * ⚠ 不要用 `file_name != null` 自己判：只有文件名没有 key 的条目点开会 404。
   * 判据在后端（`models/document.py` 的 `has_file` 属性），前端只显示。
   */
  has_file: boolean;
  /**
   * 扫描版待识别（B3-29）。
   *
   * 上传时抽不到文字层的 PDF 会被接受（标题取文件名）并置这一位。
   * 界面据此显示「待 OCR」标签与识别按钮 —— **不能只看有没有原文**：
   * 扫描版也有原文文件，但检索不到内容。
   */
  needs_ocr?: boolean;
  /** OCR 进度：pending / running / done / failed。失败后 `needs_ocr` 仍为真。 */
  ocr_status?: string | null;
  created_at: string;
  updated_at: string;
}

/** 重复/疑似重复提示。 */
export interface DuplicateInfo {
  id: string;
  title: string;
  year: number | null;
  /**
   * 判定依据。
   *
   * - 硬同（已跳过新建）：`file_hash` / `doi` / `title_year`
   * - 软同（**仅提示、照常入库**）：`title_overlap`
   */
  reason: string;
  /** 软同时的标题包含度（0~1）；其它原因无值。 */
  score: number | null;
  owner_display_name: string | null;
  is_owned_by_requester: boolean;
}

export interface ImportResult {
  created: DocumentItem[];
  duplicates: DuplicateInfo[];
  possible_duplicates: DuplicateInfo[];
  message: string;
}

export interface DocumentPage {
  total: number;
  page: number;
  page_size: number;
  items: DocumentItem[];
}

/** 可排序字段（B3-2）。**后端也是这个白名单**，别只改一边。 */
export type DocumentSortField = "created_at" | "year" | "title" | "venue";

export type SortOrder = "asc" | "desc";

export interface DocumentQuery {
  q?: string;
  tag?: string;
  starred?: boolean;
  /**
   * 按有无原文过滤（2026-12-09）。
   *
   * - `true`：只留有全文的（能进阅读器、正文可检索）
   * - `false`：只留仅摘要的（只有题录+摘要）
   * - 不传：不过滤
   *
   * ⚠ 与 `starred` 不同，**`false` 是有意义的值**，不能当成"没传"。
   */
  has_file?: boolean;
  year?: number;
  /**
   * 起始年份（C3）：只返回 `year >= year_from` 的文献。
   *
   * 与 `year`（精确年）并存而不是替换：`year` 是老参数，还在被
   * 「按年份跳转」之类的链接用；`year_from` 服务「只看近几年」这个
   * 更高频的需求 —— 用精确年表达不了「2024 及以后」。
   *
   * 年份为空的文献**不会被**「≥」命中（SQL 三值逻辑），这是有意的：
   * 元数据缺年份的文献不该混进时间筛选里。
   */
  year_from?: number;
  /** 研究方向：UUID 或 "none"（未分类）；不传 = 全部 */
  project_id?: string;
  /** 按集合过滤（M1-1）：UUID；只返回直接在该集合里的文献（不含子集合）；不传 = 全部 */
  collection_id?: string;
  /** 排序字段。不传 = 默认顺序（星标优先 + 入库时间倒序） */
  sort?: DocumentSortField;
  /** asc / desc，默认 asc */
  order?: SortOrder;
  /**
   * 只看这批文献（B3-25）：逗号分隔的 UUID。来源是引用网络的「查这批文献」。
   *
   * 非法 id 后端静默忽略；**全部非法时回空表而不是全库** —— 不然用户会
   * 以为在筛「这批」，实际看到的是全部。
   */
  ids?: string;
  page?: number;
  page_size?: number;
}

/** 标注的归一化矩形（B3-14）：四个 0~1 的小数，相对页面宽高。 */
export interface AnnotationRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * 一条文献标注（B3-14）。
 *
 * **属于个人**：接口只返回自己的标注，别人的高亮不会出现在我的页面上。
 */
export interface DocumentAnnotation {
  id: string;
  document_id: string;
  /** 页码，1 起 */
  page: number;
  kind: "highlight" | "underline" | "strikeout" | "area" | "note";
  color: "yellow" | "green" | "blue" | "pink" | "gray";
  rects: AnnotationRect[];
  /** 选中的原文；区域框选时为空 */
  text: string | null;
  /** 备注；便签必填 */
  comment: string | null;
  created_at: string;
  updated_at: string;
}

/** 新建标注的请求体。 */
export interface AnnotationCreatePayload {
  page: number;
  kind: DocumentAnnotation["kind"];
  color?: DocumentAnnotation["color"];
  rects: AnnotationRect[];
  text?: string | null;
  comment?: string | null;
}

/**
 * 检索框自动补全的一条候选（B3-11）。
 *
 * 只有三个字段：接口只给这些，**故意不带摘要** ——
 * 下拉高度有限，多一行摘要就少显示一条候选项。
 */
export interface SuggestItem {
  id: string;
  title: string;
  year: number | null;
}

/**
 * 一组保存的检索条件（B3-6）。侧栏展示成「智能分类」。
 *
 * 只有筛选条件，**不含 `page`**：页码不是筛选条件，存了会出现
 * 「点开分类回到第 3 页」这种怪行为。
 */
export interface SavedSearchQuery {
  q: string;
  tag: string;
  starred: boolean;
  /**
   * 有无全文（C3）。`true` = 有全文，`false` = 仅摘要，`null` = 不筛。
   *
   * ⚠ **`null` 与 `false` 是两件事**：`false` 是「只看仅摘要的」这个真实筛选项。
   * 老数据（没有这个 key）读成 `null`（不筛），不能读成 `false` ——
   * 那会让点开分类后一条文献都看不到，且不报错。
   */
  has_file: boolean | null;
  /** 精确年份：旧字段，仅为兼容已存数据而保留。新代码用 `year_from` */
  year: number | null;
  /** 起始年份：`>= year_from`。null = 不筛 */
  year_from: number | null;
  /** 研究方向：UUID 或 "none"；空串 = 全部 */
  project_id: string;
  /** 空串 = 默认顺序 */
  sort: DocumentSortField | "";
  order: SortOrder;
}

export interface SavedSearch {
  id: string;
  name: string;
  query: SavedSearchQuery;
  created_at: string;
  updated_at: string;
}

/** 研究方向（文献库分区，2026-11-22）。 */
export interface ResearchProject {
  id: string;
  name: string;
  /** 学科名（B9-12）：自由字符串。历史值 material / finance / other 仍可读。 */
  subject: string;
  description: string | null;
  color: string;
  is_archived: boolean;
  created_at: string;
  updated_at: string;
  /** 只统计当前用户可见的文献 —— 方向列表现在是全量返回的 */
  document_count: number;
  /** 能否改名/删除/把文献归进来（本人或管理员）。false 时不要露编辑入口 */
  can_edit: boolean;
}

export interface ResearchProjectList {
  items: ResearchProject[];
  uncategorized: number;
}

export interface ResearchProjectPayload {
  name: string;
  subject?: string;
  description?: string | null;
  color?: string;
}

export interface DocumentUpdatePayload {
  title?: string;
  authors?: string[];
  abstract?: string | null;
  year?: number | null;
  venue?: string | null;
  doi?: string | null;
  /** 卷 / 期 / 页（B3-8）。传 null 表示清空 —— 后端按 exclude_unset 判「改没改」 */
  volume?: string | null;
  issue?: string | null;
  pages?: string | null;
  publisher?: string | null;
  source?: string | null;
  tags?: string[];
  visibility?: DocumentVisibility;
  is_starred?: boolean;
}

export interface DocumentImportPayload {
  source_type: DocumentSource;
  value?: string | null;
  items?: {
    title: string;
    authors?: string[];
    year?: number | null;
    venue?: string | null;
    doi?: string | null;
    abstract?: string | null;
    keywords?: string[];
    url?: string | null;
  }[];
  visibility?: DocumentVisibility;
  tags?: string[];
}

export interface MergeResult {
  target: DocumentItem;
  merged_ids: string[];
  message: string;
}

/* ---------------- 全库疑似重复扫描（B3） ---------------- */

/** 一条去重判定依据。`code` 是机器判据，`detail` 是给人看的一句话。 */
export interface DuplicateEvidence {
  code: "file_hash" | "same_title" | "title_overlap" | "doi_mismatch" | string;
  detail: string;
  score?: number | null;
}

/** 一组疑似重复里的一条文献。不含正文，够判断"该留哪条"。 */
export interface DuplicateCandidate {
  id: string;
  title: string;
  year: number | null;
  venue: string | null;
  doi: string | null;
  has_file: boolean;
  file_size: number | null;
  created_at: string | null;
  owner_display_name: string | null;
  /** 系统推荐保留的那条（依据：有原文 > 有 DOI > 书目齐全 > 入库更早） */
  recommended: boolean;
}

export interface DuplicateGroup {
  /** 稳定标识（组内最小 id），刷新后不变 —— 忽略记录按它存 */
  key: string;
  documents: DuplicateCandidate[];
  evidence: DuplicateEvidence[];
  keep_id: string;
}

export interface DuplicateScanResult {
  groups: DuplicateGroup[];
  /** 本次实际扫描的文献数 */
  scanned: number;
  /** 是否因为超过上限只扫了一部分 —— 为 true 时"没发现重复"不是结论 */
  truncated: boolean;
  threshold: number;
}

// ---------------- 检索配置与日志（FR1.1 / FR1.2） ----------------

export type BooleanLogic = "AND" | "OR";
export type ScheduleFrequency = "manual" | "daily" | "weekly";
export type SearchRunStatus = "success" | "partial" | "failed";
export type SearchHitState = "new" | "imported" | "ignored";

export interface SourceCapabilities {
  keywords: boolean;
  booleans: boolean;
  authors: boolean;
  venues: boolean;
  year_range: boolean;
}

export interface SourceInfo {
  name: string;
  label: string;
  enabled: boolean;
  requires_auth: boolean;
  notes: string;
  capabilities: SourceCapabilities;
}

export interface ConnectionTestResult {
  source: string;
  label: string;
  ok: boolean;
  message: string;
}

export interface KeywordGroup {
  id: string;
  owner_id: string;
  owner_display_name: string | null;
  name: string;
  description: string | null;
  keywords: string[];
  synonyms: string[][];
  boolean_logic: BooleanLogic;
  authors: string[];
  venues: string[];
  year_from: number | null;
  year_to: number | null;
  sources: string[];
  schedule: ScheduleFrequency;
  is_shared: boolean;
  enabled: boolean;
  last_run_at: string | null;
  created_at: string;
  updated_at: string;
  query_preview: string;
}

export interface KeywordGroupPage {
  total: number;
  page: number;
  page_size: number;
  items: KeywordGroup[];
}

export interface KeywordGroupPayload {
  name: string;
  description?: string | null;
  keywords: string[];
  synonyms: string[][];
  boolean_logic: BooleanLogic;
  authors: string[];
  venues: string[];
  year_from?: number | null;
  year_to?: number | null;
  sources: string[];
  schedule: ScheduleFrequency;
  is_shared?: boolean;
  enabled?: boolean;
}

export interface SearchRun {
  id: string;
  batch_id: string;
  group_id: string;
  group_name: string | null;
  source: string;
  query_text: string;
  applied_filters: Record<string, boolean>;
  status: SearchRunStatus;
  error: string | null;
  result_count: number;
  new_count: number;
  duration_ms: number | null;
  field_completeness: Record<string, number>;
  started_at: string;
  finished_at: string | null;
}

export interface RunResponse {
  batch_id: string;
  query_preview: string;
  runs: SearchRun[];
  aggregate_completeness: Record<string, number>;
  message: string;
  /** 本次命中总条数（各源合计，未去重）。B3-21 起由后端给 —— 前端不再自己加 */
  total_hits: number;
  /** 跑完但一条都没搜到。**与「源报错」是两件事** */
  zero_hits: boolean;
  /** 0 条时的可执行建议（去掉年份 / 改 OR / 换源 / 中文源说明） */
  suggestions: string[];
  /** 本次是否按「放宽」条件执行（不写回关键词组） */
  relaxed: boolean;
}

export interface SearchRunPage {
  total: number;
  page: number;
  page_size: number;
  items: SearchRun[];
}

export interface SearchHit {
  id: string;
  run_id: string;
  group_id: string;
  source: string;
  external_id: string;
  doi: string | null;
  title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  abstract: string | null;
  url: string | null;
  relevance_score: number;
  score_reason: string | null;
  library_duplicate: boolean;
  state: SearchHitState;
  document_id: string | null;
  created_at: string;
}

export interface SearchHitPage {
  total: number;
  page: number;
  page_size: number;
  items: SearchHit[];
}

/** 合并项里「来自哪个源、在该源排第几」。 */
export interface MergedHitSource {
  source: string;
  /** 该源内部的 1-based 名次（按该源自己的相关性倒序） */
  rank: number;
}

/**
 * 多源合并后的一条命中（B3-19）。
 *
 * 与 `SearchHit` 的区别：一篇文献在多个源出现时**只有一条**，
 * `sources` 记录来源与各自名次，`id` 是得分最高那条的代表行。
 */
export interface MergedHit {
  id: string;
  dedup_key: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  doi: string | null;
  url: string | null;
  abstract: string | null;
  relevance_score: number;
  score_reason: string | null;
  sources: MergedHitSource[];
  source_count: number;
  run_ids: string[];
  library_duplicate: boolean;
  state: SearchHitState;
  document_id: string | null;
  created_at: string;
}

export interface MergedHitPage {
  batch_id: string;
  /** 合并后的条数（不是各源合计） */
  total: number;
  /** 合并前的各源合计条数 */
  raw_total: number;
  page: number;
  page_size: number;
  /** 每源原始命中条数，用于「4 源各 N 条」 */
  source_counts: Record<string, number>;
  items: MergedHit[];
}

export interface ImportHitsResult {
  created: DocumentItem[];
  skipped: SearchHit[];
  message: string;
}

// ---------------- 简报（FR1.4 / FR1.5） ----------------

export type BriefStatus = "draft" | "pending_review" | "approved" | "rejected" | "sent";
export type BriefPeriod = "daily" | "weekly" | "manual";
export type DeliveryChannel = "inbox" | "email";
export type DeliveryStatus = "success" | "failed" | "skipped";

export interface BriefItem {
  id: string;
  rank: number;
  title: string;
  authors: string[];
  venue: string | null;
  year: number | null;
  doi: string | null;
  url: string | null;
  source: string;
  abstract_snippet: string | null;
  relevance_score: number;
  recommend_reason: string | null;
}

export interface Brief {
  id: string;
  title: string;
  period: BriefPeriod;
  status: BriefStatus;
  owner_id: string;
  owner_display_name: string | null;
  is_broadcast: boolean;
  group_id: string | null;
  group_name: string | null;
  batch_id: string | null;
  items_count: number;
  top_score: number | null;
  generation_ms: number | null;
  scheduled_send_at: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_reason: string | null;
  sent_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface BriefDetail extends Brief {
  items: BriefItem[];
}

export interface BriefPage {
  total: number;
  page: number;
  page_size: number;
  items: Brief[];
}

export interface GenerateBriefPayload {
  group_id?: string | null;
  period: BriefPeriod;
  lookback_hours?: number | null;
  max_items?: number | null;
  min_score?: number | null;
}

export interface BriefDelivery {
  id: string;
  channel: DeliveryChannel;
  recipient_id: string | null;
  recipient_email: string | null;
  status: DeliveryStatus;
  error: string | null;
  sent_at: string | null;
  created_at: string;
}

export interface BriefSendResult {
  brief: Brief;
  deliveries: BriefDelivery[];
  message: string;
}

export interface DeliveryStats {
  by_channel: Record<string, Record<string, number>>;
  success: number;
  failed: number;
  skipped: number;
  attempted: number;
  success_rate: number | null;
  note: string;
}

export interface SchedulerRunResult {
  task: string;
  summary: Record<string, unknown>;
  message: string;
}

// ---------------- RAG 检索与分块（FR2.3 基础 / FR2.5 引用来源） ----------------

export interface RagCapability {
  backend: string;
  keyword_search: boolean;
  vector_search: boolean;
  hybrid_search: boolean;
  notes: string;
  chunk_size: number;
  chunk_overlap: number;
  extra: Record<string, unknown>;
}

export interface ChunkHit {
  citation_key: string;
  chunk_id: string;
  chunk_index: number;
  document_id: string;
  document_title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  char_start: number;
  char_end: number;
  snippet: string;
  snippet_start: number;
  score: number;
  matched_terms: string[];
}

export interface RagSearchResponse {
  query: string;
  backend: string;
  total: number;
  items: ChunkHit[];
}

export interface ChunkItem {
  id: string;
  chunk_index: number;
  text: string;
  char_start: number;
  char_end: number;
  char_count: number;
  source: string;
}

export interface ChunkListResponse {
  document_id: string;
  document_title: string;
  source: string | null;
  count: number;
  items: ChunkItem[];
}

export interface ReindexResponse {
  document_id: string;
  chunks: number;
  message: string;
}

// ---------------- 文献综述（FR2.5） ----------------

export type ReviewStatus = "generating" | "completed" | "failed";

/** 一节正文依据的那一行（B4-4）。 */
export interface SectionSource {
  document_id: string;
  title: string;
  /** 该文献在抽取表里的行号（1 起，与表格首列顺序一致） */
  row_number: number;
  /**
   * 依据的来源：`declared` 模型声明 / `cited` 正文引用了该篇的编号 /
   * `both` 两者都有（最可信）。
   */
  via: "declared" | "cited" | "both";
}

export interface ReviewSection {
  heading: string;
  content: string;
  citations: string[];
  /** 本节依据的表格行（B4-4）。老综述没有这一项 → 空数组 */
  used_documents: SectionSource[];
  /** 正文引用了本节没提供给它的编号（模型在编） */
  out_of_scope_keys: string[];
  /** 本节可用、但没用到的行号。说明「给了 8 行只用了 2 行」 */
  row_pool: number[];
  /** 乐观锁版本号（B4-5）。保存时回传；老数据为 1 */
  revision: number;
}

/** 保存一节正文的返回（B4-5）。 */
export interface SectionUpdateResult {
  section: ReviewSection;
  revision: number;
  citation_check: ReviewDetail["citation_check"];
  traceable_rate: number | null;
}

export interface ReviewCitation {
  key: string;
  /**
   * 读者可见的引用序号（B4-6b）。后端按**正文首次出现顺序**编，与 Word / LaTeX /
   * CSV 导出同一套（`review_export.citation_numbering`）。
   *
   * `null` / `undefined` = 老接口或未登记，界面回落到显示原 `key`（`K9`）。
   * **不要在前端自己算** —— 规则改了不会有任何报错，只会让屏幕和导出的编号对不上。
   */
  number?: number | null;
  chunk_id: string;
  document_id: string;
  document_title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  chunk_index: number;
  char_start: number;
  char_end: number;
  snippet: string;
}

export interface SectionCheck {
  heading: string;
  citation_keys: string[];
  valid_keys: string[];
  support_ratio: number;
  traceable: boolean;
  unsupported_terms: string[];
}

export interface CitationCheck {
  total_citations: number;
  traceable_citations: number;
  traceable_rate: number | null;
  untraceable_sections: number;
  sections: SectionCheck[];
}

export interface Review {
  id: string;
  title: string;
  topic: string;
  status: ReviewStatus;
  owner_id: string;
  owner_display_name: string | null;
  document_count: number;
  chunk_count: number;
  model: string | null;
  prompt_version: string | null;
  citation_total: number;
  citation_traceable: number;
  traceable_rate: number | null;
  generation_ms: number | null;
  error: string | null;
  created_at: string;
  updated_at: string;
}

/**
 * 抽取表的一格（B4-1）。
 *
 * `status` 三态必须分开显示，这是抽取表与「一张看起来像表的文字」的分界线：
 * - `ok`：有内容且至少一个来源编号属于**这一行的文献**
 * - `not_reported`：这篇文献没写这个维度（不是「待填」，是「原文没有」）
 * - `unsourced`：有内容但没引用，或引用了**别的文献**的编号
 */
export interface ExtractionCell {
  text: string;
  /** 属于这一行的有效编号（人工改过之后是**原抽取依据**，不是这句的出处） */
  keys: string[];
  /** 被丢弃的越界编号（引了别的文献 / 不存在的） */
  invalid_keys: string[];
  /**
   * `ok` / `not_reported` / `unsourced` 是**抽取**结果（B4-1）；
   * `edited` / `cleared` 是**人工**动作（B4-2）。
   * 分两类：前者说「原文里有什么」，后者说「人不认同这个结论」。
   */
  status: "ok" | "not_reported" | "unsourced" | "edited" | "cleared";
  /** 人工修改时间（ISO）。仅 edited / cleared 有 */
  edited_at?: string | null;
  /** 首次人工修改前的原文。第二次改不再覆盖 */
  original_text?: string | null;
}

export interface ExtractionRow {
  document_id: string;
  document_title: string;
  year: number | null;
  venue: string | null;
  /** 键是维度名，必须按 `dimensions` 的顺序取，不要 `Object.keys` */
  cells: Record<string, ExtractionCell>;
  /** 非空说明这一行为什么不完整（模型漏了 / 没检索到片段） */
  note: string;
}

/**
 * 一份综述里，这篇文献能追加到哪几个维度（A2）。
 *
 * 只列「这篇文献确实在表里」的综述 —— 不在表里的投进去要新建一行，
 * 而那一行的其它格子全空，对读者没有价值（抽取表是横向对比用的）。
 */
export interface ExcerptTarget {
  review_id: string;
  review_title: string;
  document_title: string;
  /** 可选维度，顺序与表格列序一致，不要自己排 */
  dimensions: string[];
  /** 每个维度当前字数 —— 用来提前提示"快满了"，避免点了才发现超限 */
  dimension_chars: Record<string, number>;
}

export interface ExtractionTable {
  status: "ok" | "unavailable";
  reason: string | null;
  /** 表格的列，顺序即列序 */
  dimensions: string[];
  rows: ExtractionRow[];
  summary: {
    documents: number;
    cells: number;
    ok: number;
    unsourced: number;
    not_reported: number;
    /** 人工填写（B4-2） */
    edited?: number;
    /** 人工清空 —— 与「原文未写」不是一回事 */
    cleared?: number;
  };
  model: string | null;
  prompt_version: string;
}

export interface ReviewDetail extends Review {
  sections: ReviewSection[];
  comparison_table: { columns?: string[]; rows?: string[][] } | null;
  /** 「文献 × 维度」抽取表（B4-1）：**主视图**。老数据没有这一项 → 可空。 */
  extraction_table: ExtractionTable | null;
  /** 这份综述的抽取表被人工改过多少笔（B4-2）。0 = 没改过 */
  extraction_edits_total?: number;
  timeline: Record<string, unknown>[];
  research_gaps: string[];
  citations: ReviewCitation[];
  citation_check: CitationCheck | null;
  /** 逐句论断审计（R9，2026-12-03）。老数据没有这一项 → 可空。 */
  claim_audit: ClaimAudit | null;
  retrieval_mode: string | null;
  /**
   * `per_section` = 分节撰写（B4-4），章节才有「依据」。
   * 老综述是 `null` —— 前端据此**不提示**「本节没有依据」。
   */
  generation_mode: "per_section" | null;
  /**
   * 整篇版本号（B4-7）。整篇保存时回传做乐观锁；节级保存（B4-5）也会把它 +1。
   *
   * **不是每节的 `revision`**：那个防「改同一节」，这个防「整篇覆盖」。
   * 老接口 / 老数据没有这个字段 → 当 1 处理。
   */
  doc_revision?: number;
}

/** 整篇保存时的一节（B4-7）。 */
export interface ReviewSectionInput {
  /**
   * 节的身份：进入编辑时它原来排第几（0 起）。`null` = 这次新加的一节。
   *
   * **必须带**：删节、重排后服务端靠它把「依据表行 / 可用行池」接回原位。
   * 按新下标取会串 —— 删掉第 2 节，原第 3 节的依据会被第 2 节拿走，界面看不出来。
   */
  old_index: number | null;
  heading: string;
  content: string;
}

export interface ReviewTimelineInput {
  year: number | null;
  event: string;
}

/** 整篇保存（B4-7）。`sections` 是完整的新状态，缺的节视为删除。 */
export interface ReviewDocumentUpdate {
  title?: string | null;
  sections: ReviewSectionInput[];
  /** 整块替换；不传 = 保持原样（注意与「传空数组 = 清空」的区别） */
  research_gaps?: string[] | null;
  timeline?: ReviewTimelineInput[] | null;
  /** 进去编辑时的 `doc_revision`；不一致返回 409 */
  revision?: number | null;
}

/** 一版快照的概要（B4-7）。 */
export interface ReviewVersionItem {
  id: string;
  title: string;
  /** `manual_save`（整篇保存前）/ `restore`（回滚前） */
  reason: string;
  section_count: number;
  chars: number;
  revision: number;
  created_at: string;
}

export interface ReviewVersionPage {
  items: ReviewVersionItem[];
  total: number;
  max_versions: number;
}

export interface ReviewPage {
  total: number;
  page: number;
  page_size: number;
  items: Review[];
}

/** 一笔抽取表修改（B4-2）。 */
export interface ExtractionEdit {
  id: string;
  document_id: string;
  document_title: string;
  dimension: string;
  old_text: string;
  new_text: string;
  old_status: ExtractionCell["status"];
  new_status: ExtractionCell["status"];
  editor_display_name: string | null;
  created_at: string;
}

export interface ExtractionEditPage {
  items: ExtractionEdit[];
  total: number;
}

/** 改一格的返回值。 */
export interface ExtractionCellResult {
  cell: ExtractionCell;
  summary: ExtractionTable["summary"];
  edits_total: number;
}

// ---------------- 异步任务（B2-6/B2-8） ----------------

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type JobKind =
  | "review"
  | "paper_batch"
  | "idea"
  | "brief"
  | "achievement_script"
  | "agent_chain"
  | "matrix"
  | "defense";

export interface Job {
  id: string;
  kind: JobKind | string;
  status: JobStatus;
  title: string;
  /** 当前阶段文字（「正在生成正文」）*/
  stage: string | null;
  progress_current: number;
  progress_total: number;
  /** 结果主键：review → 综述 id；achievement_script → 版本 id；paper_batch → 草稿 id */
  result_ref: string | null;
  /**
   * 结果摘要（B2-7）。结构由后端各 kind 自己定，只放可读摘要。
   *
   * 论文批量：`{ generated: number, failed: {section_kind, reason}[] , sections: string[] }`。
   * 用它而不是看 error —— 单章失败是**正常完成**（job 是 succeeded）。
   */
  result_meta: Record<string, unknown> | null;
  error: string | null;
  error_code: string | null;
  cancel_requested: boolean;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
  /** 后端算好的已耗时（秒）。前端不要自己计时 —— 刷新后会计时器归零 */
  elapsed_seconds: number;
  /**
   * 同类任务的历史中位数耗时（秒）。样本不足时为 null —— 那时**不显示估计**。
   *
   * 后端只对运行中的任务给值（终态已经知道实际耗时，再给"通常"没意义）。
   * 前端不许自己编一个默认值：不同 kind 差一个数量级。
   */
  typical_seconds?: number | null;
}

export interface JobAccepted {
  job_id: string;
  status: JobStatus;
  kind: string;
  title: string;
  message: string;
}

export interface JobPage {
  items: Job[];
  total: number;
}

export interface GenerateReviewPayload {
  topic: string;
  doc_ids?: string[];
  tag?: string | null;
  year?: number | null;
  max_documents?: number | null;
  max_chunks?: number | null;
  /** 抽取表的列（B4-1）。留空 = 方法/样本/结论/局限 */
  dimensions?: string[];
}

export interface ModelStatus {
  llm_configured: boolean;
  model: string | null;
  prompt_version: string;
  message: string;
}

// ---------------- 科研 Idea（FR3.1 生成评分 / FR3.2 推送 / FR3.3 收藏评论 / FR3.4 导出） ----------------

export type IdeaStatus = "draft" | "published" | "archived";
export type IdeaFeedbackChannel = "inbox" | "email";

/** 相关文献（可溯源片段锚点）。 */
export interface IdeaRelatedDoc {
  citation_key?: string;
  document_id?: string;
  chunk_id?: string;
  char_start?: number;
  char_end?: number;
  snippet?: string;
  [key: string]: unknown;
}

/** 评分依据（各维度命中的证据或原因）。 */
export interface IdeaScoreReason {
  [key: string]: unknown;
}

export interface Idea {
  id: string;
  owner_id: string;
  owner_display_name: string | null;

  title: string;
  summary: string | null;
  problem: string | null;
  method: string | null;
  innovation: string | null;
  feasibility: string | null;
  resources: string | null;
  risks: string | null;

  category: string | null;
  tags: string[];
  related_docs: IdeaRelatedDoc[];

  score_novelty: number;
  score_feasibility: number;
  score_impact: number;
  score_compliance: number;
  score_total: number;
  score_reason: IdeaScoreReason | null;

  status: IdeaStatus;
  published_at: string | null;
  model: string | null;
  prompt_version: string | null;
  generation_ms: number | null;
  error: string | null;

  favorites_count: number;
  comments_count: number;
  rating_count: number;
  rating_avg: number | null;

  created_at: string;
  updated_at: string;
}

/** 由 IDR 生成实验方案草稿的请求（后端 IdeaToPlanRequest）。 */
export interface IdeaToPlanPayload {
  /** 要优化的目标性能，必填，1~64 字。 */
  target_property: string;
  material?: string | null;
  target_value?: number | null;
  /** 默认 higher_better；后端允许 ≤24 字的字符串。 */
  target_direction?: string;
}

/** 后端刻意不自动编造参数组合，missing 列出还需人工补全的项。 */
export interface IdeaToPlanResult {
  plan_id: string;
  missing: string[];
  evidence_count: number;
  message: string;
}

export interface IdeaPage {
  total: number;
  page: number;
  page_size: number;
  items: Idea[];
}

export interface IdeaQuery {
  q?: string;
  category?: string;
  tag?: string;
  status?: string;
  mine?: boolean;
  favorites?: boolean;
  min_score?: number | null;
  page?: number;
  page_size?: number;
}

export interface GenerateIdeaPayload {
  topic: string;
  doc_ids?: string[];
  tag?: string | null;
  year?: number | null;
  category?: string | null;
  max_documents?: number | null;
  max_chunks?: number | null;
}

export interface IdeaUpdatePayload {
  title?: string;
  summary?: string | null;
  problem?: string | null;
  method?: string | null;
  innovation?: string | null;
  feasibility?: string | null;
  resources?: string | null;
  risks?: string | null;
  category?: string | null;
  tags?: string[];
}

export interface IdeaFeedbackPayload {
  is_favorite?: boolean;
  rating?: number;
  comment?: string;
}

export interface IdeaFeedback {
  id: string;
  idea_id: string;
  user_id: string;
  user_display_name: string | null;
  is_favorite: boolean;
  rating: number | null;
  comment: string | null;
  created_at: string;
  updated_at: string;
}

export interface IdeaPush {
  id: string;
  idea_id: string;
  user_id: string;
  channel: IdeaFeedbackChannel;
  status: string;
  matched_tags: string[];
  reason: string | null;
  created_at: string;
}

export interface IdeaPublishResult {
  idea: Idea;
  pushes: IdeaPush[];
  message: string;
}

export interface IdeaSubscription {
  id: string;
  user_id: string;
  tags: string[];
  categories: string[];
  enabled: boolean;
  updated_at: string;
}

export interface IdeaSubscriptionPayload {
  tags?: string[];
  categories?: string[];
  enabled?: boolean;
}

export interface IdeaStats {
  total: number;
  published: number;
  useful: number;
  useful_rate: number | null;
  rated_ideas: number;
  rating_avg: number | null;
  note: string;
}

// ---------------- 闭环反馈与迭代学习（FR4.1—FR4.4） ----------------

export type FeedbackTargetType = "idea" | "review" | "brief" | "document" | "search_hit";
export type FeedbackVerdict =
  | "useful"
  | "useless"
  | "infeasible"
  | "misunderstood"
  | "outdated"
  | "off_topic"
  | "other";
export type IterationComponent = "prompt" | "retrieval" | "ranking" | "scoring" | "briefing";
export type ExperimentStatus = "draft" | "running" | "completed" | "adopted" | "rolled_back";
export type InterventionAction =
  | "fix_tags"
  | "reindex"
  | "recalibrate"
  | "export_samples"
  | "adopt_variant"
  | "rollback_variant"
  | "revert";

export interface FeedbackSubmitPayload {
  target_type: FeedbackTargetType;
  target_id: string;
  verdict: FeedbackVerdict;
  reason_tags?: string[];
  comment?: string | null;
  context?: Record<string, unknown>;
}

export interface FeedbackItem {
  id: string;
  user_id: string;
  user_display_name: string | null;
  target_type: string;
  target_id: string;
  target_title: string | null;
  verdict: string;
  reason_tags: string[];
  comment: string | null;
  context: Record<string, unknown>;
  component: string;
  created_at: string;
  updated_at: string;
}

export interface FeedbackPage {
  total: number;
  page: number;
  page_size: number;
  items: FeedbackItem[];
}

export interface FeedbackStats {
  total: number;
  by_verdict: Record<string, number>;
  useful: number;
  useful_rate: number | null;
  structured: number;
  structured_rate: number | null;
  component: string | null;
  target_type: string | null;
  note: string;
}

export interface CoverageResult {
  target_type: string;
  targets: number;
  with_verdict: number;
  coverage_rate: number | null;
  note: string;
}

export interface PreferenceItem {
  id: string;
  dimension: string;
  value: string;
  weight: number;
  positive_count: number;
  negative_count: number;
  last_reason: string | null;
  updated_at: string;
}

export interface PreferenceSummary {
  total: number;
  by_dimension: Record<string, number>;
  positive_signals: number;
  negative_signals: number;
}

export interface IterationLog {
  id: string;
  component: string;
  version_from: string | null;
  version_to: string | null;
  change_summary: string;
  evidence: Record<string, unknown>;
  experiment_id: string | null;
  actor_id: string | null;
  created_at: string;
}

export interface IterationCreatePayload {
  component: IterationComponent;
  change_summary: string;
  version_from?: string | null;
  version_to?: string | null;
  evidence?: Record<string, unknown>;
}

export interface VariantSpec {
  name: string;
  is_control?: boolean;
  weight?: number;
  config?: Record<string, unknown>;
}

export interface Variant {
  id: string;
  name: string;
  is_control: boolean;
  weight: number;
  config: Record<string, unknown>;
  metric_value: number | null;
  sample_size: number;
}

export interface Experiment {
  id: string;
  name: string;
  component: string;
  metric: string;
  min_improvement: number;
  status: ExperimentStatus;
  notes: string | null;
  created_by: string | null;
  adopted_variant_id: string | null;
  started_at: string | null;
  ended_at: string | null;
  created_at: string;
  updated_at: string;
  variants: Variant[];
}

export interface ExperimentPage {
  total: number;
  items: Experiment[];
}

export interface ExperimentCreatePayload {
  name: string;
  component: IterationComponent;
  variants: VariantSpec[];
  metric?: string;
  min_improvement?: number;
  notes?: string | null;
}

export interface VariantMetric {
  variant_id: string;
  name: string;
  is_control: boolean;
  sample_size: number;
  useful: number;
  metric_value: number | null;
  improvement: number | null;
  sufficient_sample: boolean;
}

export interface ExperimentEvaluation {
  experiment_id: string;
  component: string;
  metric: string;
  min_improvement: number;
  variants: VariantMetric[];
  recommended_variant_id: string | null;
  adopt_recommended: boolean;
  reason: string;
  notes: string[];
}

export interface Assignment {
  experiment_id: string;
  variant_id: string;
  variant_name: string;
  is_control: boolean;
  config: Record<string, unknown>;
}

export interface ExperimentOverview {
  total: number;
  by_status: Record<string, number>;
  adopted: number;
  adoption_rate: number | null;
}

export interface Intervention {
  id: string;
  actor_id: string | null;
  action: string;
  target_type: string;
  target_id: string | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  reason: string | null;
  reversible: boolean;
  reverted_at: string | null;
  created_at: string;
}

export interface SampleExportResult {
  count: number;
  intervention: Intervention;
  samples: Record<string, unknown>[];
}

// ---------------- 领域专属能力（FR5.1—FR5.4） ----------------

// 两套本体并存：材料（前 7 个）+ 金融（后 7 个）。
// 金融那套按「制度 → 市场 → 主体 → 结果，机制与理论做解释层」设计，
// 按文献学科标签分流，详见 backend/app/services/domain/finance_ontology.py。
/**
 * 图谱实体类型（三套本体并存）。
 *
 * ⚠ 必须与后端 `models/domain.py` 的 `EntityType` 枚举逐字一致。
 * 少一个值不会编译报错，但后端 `/graph/entities` 会 500、图谱页白屏 ——
 * 2026-12-09 就因为漏了通用本体的 6 个类型炸过一次。
 */
export type DomainEntityType =
  // 材料本体
  | "material"
  | "process"
  | "parameter"
  | "parameter_value"
  | "defect"
  | "property"
  | "property_value"
  // 金融本体
  | "policy"
  | "market"
  | "subject"
  | "outcome"
  | "mechanism"
  | "theory"
  | "method"
  // 通用本体（任何学科）
  | "research_object"
  | "data"
  | "finding"
  | "metric"
  | "factor";
export type DomainPlanStatus = "draft" | "evaluated";

export interface ProcessParameter {
  id: string;
  document_id: string;
  chunk_id: string | null;
  canonical: string;
  raw_term: string;
  raw_text: string | null;
  unit: string;
  value_min: number | null;
  value_max: number | null;
  is_range: boolean;
  qualifier: string | null;
  text_value: string | null;
  materials: string[];
  confidence: number;
  outlier: boolean;
  char_start: number;
  char_end: number;
  sentence: string | null;
  ext_version: string;
  created_at: string;
  display_value: string | null;
}

export interface DefectAnnotation {
  id: string;
  document_id: string;
  chunk_id: string | null;
  canonical: string;
  raw_term: string;
  category: string;
  negated: boolean;
  evidence_kind: string;
  confidence: number;
  char_start: number;
  char_end: number;
  sentence: string | null;
  ext_version: string;
  created_at: string;
}

export interface ParameterQuality {
  total: number;
  with_value: number;
  with_value_rate: number | null;
  outliers: number;
  low_confidence: number;
  note: string;
}

export interface AnalyzeResult {
  documents: number;
  parameters: number;
  defects: number;
  message: string;
}

export interface GraphBuildResult {
  build_id: string;
  documents_processed: number;
  entities_created: number;
  relations_created: number;
  entity_total: number;
  relation_total: number;
  locked_entities_preserved: number;
  locked_relations_restored: number;
  locked_relations_dropped: number;
  merge_mappings_applied: number;
  merge_relations_moved: number;
  duration_ms: number;
  /** 本次构建的来源分布（B9-8）：{ lexicon: 186, llm: 24, merged: 3 } */
  sources?: Record<string, number>;
  /** 本次构建用到的本体分布（B9-8）：{ additive: 92, generic: 1 } */
  ontologies?: Record<string, number>;
  message: string;
}

export interface GraphStats {
  entities_by_type: Record<string, number>;
  entity_total: number;
  relations_by_predicate: Record<string, number>;
  relation_total: number;
  locked_entities: number;
  locked_relations: number;
  merge_mappings: number;
  last_build: Record<string, unknown> | null;
  /** 当前实体的来源分布（实时算，可能与 last_build.sources 不同） */
  sources_now?: Record<string, number>;
  entity_target: number;
  note: string;
}

/** 研究空白候选里的一个实体（P5，2026-12-16）。 */
export interface GraphGapEntity {
  id: string;
  name: string;
  entity_type: string;
  document_count: number;
}

/** 一条空白候选：两个实体有共同邻居、但彼此间没有直接边。 */
export interface GraphGapCandidate {
  left: GraphGapEntity;
  right: GraphGapEntity;
  /** 共同邻居总数（`common_neighbors` 最多列 6 个） */
  common_count: number;
  common_neighbors: GraphGapEntity[];
  /** 两个实体的文献数之和 */
  document_total: number;
  /** 「X 与 Y 之间还没有直接关系边（共同关联：A、B）」 */
  reason: string;
}

export interface GraphGapsResponse {
  candidates: GraphGapCandidate[];
  /** 满足 min_common 的候选总数（截断前） */
  total_candidates: number;
  entity_total: number;
  relation_total: number;
  min_common: number;
  limit: number;
  note: string;
}

export interface GraphEntity {
  id: string;
  entity_type: DomainEntityType;
  canonical_name: string;
  display_name: string;
  attributes: Record<string, unknown>;
  mention_count: number;
  document_count: number;
  locked: boolean;
  lock_note: string | null;
}

export interface EntityBrief {
  id: string;
  type: string;
  name: string;
  mentions: number;
}

export interface RelationBrief {
  relation_id: string;
  predicate: string;
  polarity: number;
  support_count: number;
  confidence: number;
  other: EntityBrief | null;
}

export interface EntityNeighbors {
  entity: EntityBrief;
  outgoing: RelationBrief[];
  incoming: RelationBrief[];
}

export interface PathResult {
  hops: number;
  edges: { predicate: string; polarity: number }[];
  path: string[];
  source: string;
  target: string;
}

export interface MaterialProfile {
  material: string;
  processes: Record<string, unknown>[];
  parameters: Record<string, unknown>[];
  defects: Record<string, unknown>[];
  properties: Record<string, unknown>[];
}

export interface ParameterEffects {
  parameter: string;
  defects: Record<string, unknown>[];
  properties: Record<string, unknown>[];
  note: string;
}

export interface ExperimentPlan {
  id: string;
  owner_id: string;
  material: string | null;
  target_property: string;
  target_value: number | null;
  target_direction: string;
  combinations: Record<string, unknown>[];
  evidence: Record<string, unknown>[];
  support_count: number;
  confidence: number;
  caveats: string | null;
  status: DomainPlanStatus;
  feasibility_score: number | null;
  evaluated_by: string | null;
  evaluated_at: string | null;
  evaluation_note: string | null;
  created_at: string;
  updated_at: string;
}

export interface PlanStats {
  total: number;
  evaluated: number;
  feasible: number;
  feasible_rate: number | null;
  target_rate: number;
  note: string;
}

// ---------------- 实体模块与双向链接（FR5.3 增强） ----------------

export interface EntityRef {
  id: string;
  type: string;
  name: string;
  canonical_name?: string | null;
  mentions: number;
  documents?: number | null;
  locked?: boolean;
  lock_note?: string | null;
}

export interface EntityRelationLink {
  relation_id: string;
  direction: "out" | "in";
  predicate: string;
  polarity: number;
  support_count: number;
  confidence: number;
  bidirectional: boolean;
  locked: boolean;
  evidence: Record<string, unknown>[];
  other: EntityRef | null;
}

export interface EntityDetail {
  entity: EntityRef;
  attributes: Record<string, unknown>;
  outgoing_count: number;
  incoming_count: number;
  bidirectional_count: number;
  degree: number;
  created_at: string;
  updated_at: string;
}

export interface EntityLinks {
  entity: EntityRef;
  attributes: Record<string, unknown>;
  forward: EntityRelationLink[];
  backward: EntityRelationLink[];
  bidirectional_count: number;
  note: string;
}

export interface BacklinkGroup {
  entity: EntityRef;
  relation_count: number;
  bidirectional: boolean;
  relations: Record<string, unknown>[];
}

export interface EntityBacklinks {
  entity: EntityRef;
  backlink_count: number;
  bidirectional_count: number;
  backlinks: BacklinkGroup[];
  note: string;
}

export interface MutationResult {
  ok: boolean;
  message: string;
  detail: Record<string, unknown>;
}

export interface MergeMapping {
  id: string;
  entity_type: string;
  source_display_name: string;
  target_display_name: string;
  note: string | null;
  created_at: string;
}

// ---------------- 多智能体协作（Sprint 10） ----------------

export interface AgentInfo {
  key: string;
  name: string;
  description: string;
  keywords: string[];
  admin_only: boolean;
}

export interface RoutePreview {
  agent: string;
  name: string;
  reason: string;
  model: string | null;
}

export interface AgentStep {
  index: number;
  agent: string;
  name?: string;
  status: "succeeded" | "failed" | "denied";
  duration_ms: number;
  error?: string;
  summary_keys?: string[];
  /**
   * 这一步从前面承接了什么（C13）。第一步 / 单 Agent 运行为 null。
   * 例：「承接前序检索的 8 篇文献」。答辩时用来讲清上下文怎么传的。
   */
  context_bridge?: string | null;
  /**
   * 这一步**产出了什么**（B6-9）。
   *
   * 在这之前每步只显示「耗时 + 承接说明」，想看产出得展开底部那个
   * 所有 agent 混在一起的 JSON —— 没人会去读。于是「多智能体」
   * 在用户眼里退化成「一个转很久的按钮」。
   *
   * `null` 表示摘要生成失败，前端退回显示 `summary_keys`。
   */
  output_preview?: AgentOutputPreview | null;
}

/** 一步产出的可读摘要（B6-9）。见后端 `agents/preview.py` 的四条提取规则。 */
export interface AgentOutputPreview {
  /** 列表型产出（检索命中、解析记录、参数组合…），已提取成短句 */
  items: string[];
  /** 长文本产出（问答答复、综述摘要），已截断 */
  text: string;
  /**
   * 指标。`[["命中", "8"], ["文献", "12"]]`。
   *
   * 用数组而不是对象：JSON 对象的键顺序在 JS 里不保证，
   * 而指标要按后端声明的顺序显示（命中 → 文献 → 分块）。
   */
  metrics: [string, string][];
}

export interface AgentRun {
  id: string;
  task: string;
  agent: string;
  route_reason: string | null;
  status: "succeeded" | "failed";
  steps: AgentStep[];
  result: Record<string, Record<string, unknown>> | null;
  answer: string | null;
  error: string | null;
  model: string | null;
  duration_ms: number;
  created_at: string;
}

export interface AgentRunBrief {
  id: string;
  task: string;
  /** 实际执行的 Agent key；协作链时是**第一步**的 key。 */
  agent: string;
  status: string;
  duration_ms: number;
  error: string | null;
  created_at: string;
  /** 步骤数（I3-3）：>1 即协作链。后端按 len(steps) 填，旧响应可能没有。 */
  steps_count?: number;
}

export interface AgentStats {
  total: number;
  succeeded: number;
  failed: number;
  success_rate: number | null;
  avg_duration_ms: number;
  by_agent: Record<string, number>;
  llm_configured: boolean;
}

// ---------------- 知识库问答助手（RAG QA） ----------------

/** 会话知识范围；doc_ids 为空表示按 tag/year 或全库。 */
export interface QAScope {
  doc_ids: string[];
  tag?: string | null;
  year?: number | null;
  /**
   * 只看某个课题的文献（B4-23）。
   *
   * 与 `doc_ids` 是**交集**（AND 叠加）：用户可能想「在这个课题里挑这几篇」。
   * 不传 = 不加课题限制（保持旧 scope 的形状，老会话读回来没有这个键）。
   */
  project_id?: string | null;
}

/** 引用片段（可回溯到原文区间；区分文献库 / 附件 / 联网三种来源）。 */
export interface QACitation {
  key: string;
  origin: "library" | "attachment" | "web" | string;
  chunk_id: string | null;
  document_id: string | null;
  document_title: string;
  attachment_id: string | null;
  attachment_name: string | null;
  authors: string[];
  year: number | null;
  venue: string | null;
  url: string | null;
  doi: string | null;
  source: string | null;
  chunk_index: number | null;
  char_start: number | null;
  char_end: number | null;
  snippet: string | null;
}

/** 检索元信息（含三类来源命中与引用校验结果，便于人工复核）。 */
export interface QARetrieval {
  top_k?: number;
  mode?: string;
  hit_count?: number;
  attachment_hit_count?: number;
  attachment_chunk_total?: number;
  visible_chunk_total?: number;
  auto_chunked_documents?: number;
  /** 按会话范围主动预补建分块的篇数（上限 50）。与兜底的 auto_chunked 分开：
   *  前者是「范围收窄时为这轮准备」，后者是「零命中后救回来的」，代价差一个量级。 */
  prechunked_documents?: number;
  web_search_enabled?: boolean;
  web_search_rounds?: number;
  web_query?: string | null;
  web_query_source?: string | null;
  web_hit_count?: number;
  web_attempts?: { source: string; status: string; result_count?: number; reason?: string }[];
  /** 跨语言/同义查询扩展的如实记录（未做扩展时为 null）。 */
  query_expansion?: {
    mode: string;
    added_terms: string[];
    matched_terms: string[];
    note: string;
  } | null;
  sources?: string[];
  citation_total?: number;
  untraceable_marks?: string[];
  untraceable_count?: number;
  /**
   * 逐句论断审计（R9，2026-12-03）。
   *
   * 与 `untraceable_count` 的分工：那个只统计「引用了不存在的编号」；
   * 这个回答「哪一句话根本没有引用」—— 后者是最典型的幻觉形态，
   * 而且没有 key 可查，key 级校验完全看不见。
   */
  claim_audit?: ClaimAudit | null;
  insufficient?: boolean;
  insufficient_reason?: string | null;
  followups?: string[];
  supplements?: string[];
}

/** 一句有问题的论断。 */
export interface ClaimProblem {
  sentence: string;
  keys: string[];
  valid_keys: string[];
  support_ratio: number | null;
  /** orphan = 没引用；unsupported = 引了但对不上 */
  status: "orphan" | "unsupported";
}

/** 逐句论断审计结果。 */
export interface ClaimAudit {
  total_sentences: number;
  cited_sentences: number;
  orphan_sentences: number;
  unsupported_sentences: number;
  traceable_rate: number | null;
  invalid_keys: string[];
  problems: ClaimProblem[];
}

export interface QAMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: QACitation[];
  retrieval: QARetrieval;
  model: string | null;
  prompt_version: string | null;
  latency_ms: number | null;
  error: string | null;
  created_at: string;
}

export interface QASession {
  id: string;
  title: string;
  title_source: "pending" | "llm" | "fallback" | string;
  scope: QAScope;
  message_count: number;
  created_at: string;
  updated_at: string;
}

/** 会话附件（上传即分块，可基于文件内容作答）。 */
export interface QAAttachment {
  id: string;
  file_name: string;
  mime_type: string | null;
  size_bytes: number;
  text_source: string;
  char_count: number;
  chunk_count: number;
  status: string;
  error: string | null;
  created_at: string;
}

export interface QASessionDetail extends QASession {
  messages: QAMessage[];
  attachments: QAAttachment[];
}

export interface QAAskResponse {
  session: QASession;
  user_message: QAMessage;
  assistant_message: QAMessage;
}

export interface QACapabilities {
  llm_configured: boolean;
  model: string | null;
  prompt_version: string;
  retrieval_backend: string;
  visible_chunk_total: number;
  default_top_k: number;
  max_top_k: number;
  auto_title: boolean;
  attachment_suffixes: string[];
  attachment_max_bytes: number;
  web_search_sources: string[];
  web_search_enabled: boolean;
  note: string;
}

/* ---------------- 扩展能力类型（A/B/C/D 组，见 types/extensions.ts） ---------------- */
export type * from "@/types/extensions";

/* ---------------- 全局搜索（C1） ---------------- */

/**
 * 一条全局搜索结果。
 *
 * 只有 kind / id / title / route 是必需的，其余是让人能判断"要不要点进去"
 * 的补充信息 —— 缺了也不该让整个结果失败。
 */
export interface GlobalSearchHit {
  kind: string;
  id: string;
  title: string;
  /** 补充事实：年份·期刊 / 所属文献 / 研究方向 */
  subtitle: string;
  /**
   * 原始状态或类别（未翻译），如 `drafting`。
   *
   * 面板目前**不消费**这个字段：状态中文映射在本仓库已分散在三处
   * （PaperView / MentorView / labels.ts 且后者是旧值），再加第四份是纯技术债。
   * 保留它是为了让"将来统一映射"时不必改后端。
   */
  status: string | null;
  /** 点击后跳转的前端路由 */
  route: string;
  /** 更新时间（ISO）。同标题多条靠它区分 */
  updated_at?: string | null;
  /** 匹配档位：3=标题完全相同，2=前缀，1=包含 */
  tier: number;
}

export interface GlobalSearchResult {
  hits: GlobalSearchHit[];
  /**
   * 本次结果对应的查询词（后端 strip 过）。
   *
   * 必须比对它：异步请求会乱序返回，没有这个字段就会出现
   * "输入框里是激光、列表是激的结果"。
   */
  query: string;
  /** 是否有某一类命中超过上限。为 true 时界面提示「还有更多，去对应页面搜」 */
  truncated: boolean;
  /** kind → 中文名，供分组标题 */
  kinds: Record<string, string>;
  /** 有效查询的最短长度 */
  min_length: number;
}

/* ---------------- 阅读材料包导出（C3） ---------------- */

/**
 * 导出请求。
 *
 * `document_ids` 的顺序就是导出顺序 —— 用户勾选的顺序是他心里的顺序，
 * 后端不按时间重排（重排会把"我特意挑的五篇"变成"最近导入的五篇"）。
 */
export interface DossierExportPayload {
  document_ids: string[];
  format: "markdown" | "docx";
  title?: string;
  /** 是否附带摘要。默认否：一篇 500~1500 字，200 篇会到 30 万字 */
  include_abstracts?: boolean;
  include_notes?: boolean;
  include_defects?: boolean;
}

/* ---------------- 我的操作历史（C2） ---------------- */

/**
 * 一条「我做过什么」。
 *
 * 刻意不含 IP / UA —— 那是审查（`/admin/audit-logs`）要看的字段，
 * 而用户回看自己的操作时不需要它们，且面板可能被截图发出去。
 */
export interface ActivityItem {
  id: string;
  /** 原始动作码；`AUDIT_ACTION_LABELS` 负责中文 */
  action: string;
  result: "success" | "failure" | "denied";
  target_type: string | null;
  target_id: string | null;
  /** 失败或被拒的原因；成功时通常为空 */
  reason: string | null;
  detail: Record<string, unknown> | null;
  created_at: string;
}

export interface ActivityPage {
  items: ActivityItem[];
  total: number;
  page: number;
  page_size: number;
  /** 其中失败或被拒的条数（口径与列表一致，只算非噪音） */
  not_success: number;
}
