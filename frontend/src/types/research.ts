/**
 * 论文 / 投稿 / 成果三个新模块的类型（菜单 #9 #10 #11）。
 *
 * 为什么不塞进 `types/api.ts`：那个文件已经 1400 行，再往里加三个模块的类型会变成
 * 两千行的单一文件，改一处要滚半天。`types/api.ts` 末尾已有
 * `export type * from "@/types/extensions"` 的先例，这里沿用它，单独一个文件。
 *
 * 字段与后端 `app/schemas/{paper,submission,achievement}.py` 一一对应，
 * 改后端时两边要同步改。
 */

/* ==================== 菜单 #9 论文撰写与修改 ==================== */

export type PaperStatus = "drafting" | "review" | "submitted" | "archived";

export type SectionKind =
  | "abstract"
  | "introduction"
  | "methods"
  | "results"
  | "discussion"
  | "conclusion"
  | "references"
  | "other";

/** 某一章的素材来源层次。用于如实提示内容依据。 */
export type MaterialLevel = "abstract_only" | "no_material" | "user_provided";

/** 章节概要（不含正文），列表用。 */
export interface PaperSectionBrief {
  id: string;
  section_kind: SectionKind;
  title: string;
  order_index: number;
  revision: number;
  /** 正文字符数，0 表示尚未填写 */
  char_count: number;
  /** 作者标记的「已定稿」（B3 大纲视图）。空/草稿由字数推导，完成只能人标 */
  is_complete: boolean;
  updated_at: string;
}

/** 章节完整内容。 */
export interface PaperSection {
  id: string;
  draft_id: string;
  section_kind: SectionKind;
  title: string;
  order_index: number;
  content: string;
  revision: number;
  /** 作者标记的「已定稿」（B3）。与 revision 无关：标记不改正文版本 */
  is_complete: boolean;
  /** 生成参数留痕：model / material_level / prompt_hint / generated_at / notice / missing */
  generation_meta: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/**
 * 一套版式模板的完整参数（B4-9）。
 *
 * ## 为什么前端要拿全量参数而不是只拿模板名
 *
 * 预览分屏（B4-10）要用**同一份数值**换算成 CSS。只拿名字再自己写一套尺寸，
 * 两处必然分叉且不报错 —— 预览是 1.25 倍行距、导出的 Word 是 1.5 倍，
 * 用户照着预览排完发现页数不对。
 *
 * 单位：长度 mm、字号与间距 pt。
 */
export interface PaperTemplate {
  key: string;
  label: string;
  description: string;
  note: string;
  page_width_mm: number;
  page_height_mm: number;
  margin_top_mm: number;
  margin_bottom_mm: number;
  margin_left_mm: number;
  margin_right_mm: number;
  body_font_cn: string;
  body_font_latin: string;
  body_size_pt: number;
  line_spacing: number;
  first_line_indent_chars: number;
  space_after_pt: number;
  title_font_cn: string;
  title_size_pt: number;
  heading_font_cn: string;
  heading_size_pt: number;
  heading_space_before_pt: number;
  heading_space_after_pt: number;
  header_text: string;
  footer_page_number: boolean;
  /** 版心宽度（= 页宽 − 左右边距），后端算好给的 */
  content_width_mm: number;
}

export interface PaperTemplatePage {
  items: PaperTemplate[];
  /** 没设置过模板时用哪套 */
  default_key: string;
}

/** 一条章节历史版本（B4-8）。
 *
 * `content` 带全文：diff 在客户端做（后端不知道用户手里正改到什么状态），
 * 所以两侧都得有。列表上只显示字数，全文交给逐字对比。
 *
 * `revision` 是「这一版对应当时服务端第几版」的对照标签，**不是校验依据** ——
 * 回滚只看用户点了哪一条。
 */
export interface PaperSectionVersion {
  id: string;
  title: string;
  content: string;
  chars: number;
  revision: number;
  /** save / generate / renumber / restore。未知值原样显示 */
  reason: string;
  editor_id: string | null;
  created_at: string;
}

export interface PaperSectionVersionPage {
  section_id: string;
  items: PaperSectionVersion[];
  total: number;
}

/** 引用池一项。formatted 是加入时的 GB/T 7714 快照（不含 [n] 前缀）。 */export interface CitationPoolItem {
  document_id: string;
  cite_key: string;
  formatted: string;
}

/** 重编号结果。orphans 是池里有、正文从未引用的项。 */
export interface CitationRenumberResult {
  draft: PaperDraft;
  citations: number;
  changed_sections: string[];
  warnings: string[];
  orphans: Array<{ document_id: string; index: number }>;
}

/** 移除引用后的结果。warnings 提示正文里可能还有指向已移除文献的标记。 */
export interface CitationRemoveResult {
  draft: PaperDraft;
  warnings: string[];
}

/** 一种可用的引用样式（A2）。清单由后端给，前端不硬编码。 */
export interface CitationStyleOption {
  value: string;
  label: string;
}

/**
 * 换引用样式的结果（A2）。
 *
 * `legacy` 是「池里没有字段快照、只能用旧 GB/T 7714 文本」的条目数。
 * 大于 0 时必须提示 —— 否则用户以为全篇都换了，交上去才发现格式不统一。
 */
export interface CitationReformatResult {
  draft: PaperDraft;
  style: string;
  style_label: string;
  /** 参考文献章是否真的被改写（0 = 内容没变，幂等） */
  updated: number;
  legacy: number;
  warnings: string[];
}

/**
 * 引用完整性体检结果（A4）。
 *
 * `dangling`：正文引了但池里没有 —— 参考文献表里找不到对应条目。
 * `orphans`：池里有但正文从没引 —— 列在参考文献里却没人引用它。
 */
export interface CitationAuditResult {
  total_marks: number;
  total_pool: number;
  dangling: Array<{
    index: number;
    section_id: string;
    section_title: string;
    /** 标记前后各 40 字，让用户不打开正文就能认出是哪句话 */
    context: string;
  }>;
  orphans: Array<{
    document_id: string;
    index: number;
    formatted: string;
    has_meta: boolean;
  }>;
  warnings: string[];
}

/** Word 导出能力自检。available=false 时前端应禁用按钮并显示 how_to_fix。 */
export interface PaperExportAvailability {
  available: boolean;
  reason: string;
  how_to_fix: string;
  section_count: number;
  body_chars: number;
}

/** 论文草稿（含章节概要，不含各章正文）。 */
export interface PaperDraft {
  /** 版式模板 key（B4-9），取值见 `PaperTemplate.key` */
  template_key: string;
  id: string;
  owner_id: string;
  owner_display_name: string | null;
  title: string;
  topic_plan_id: string | null;
  status: PaperStatus;
  target_venue: string | null;
  /** 目标总字数（B4）。null = 未设定，不显示进度条 */
  target_words: number | null;
  citation_pool: CitationPoolItem[];
  created_at: string;
  updated_at: string;
  sections: PaperSectionBrief[];
  /** 全文正文字数（不含参考文献） */
  total_chars: number;
}

export interface PaperDraftPage {
  items: PaperDraft[];
  total: number;
  page: number;
  page_size: number;
}

export interface PaperDraftCreatePayload {
  title: string;
  topic_plan_id?: string | null;
  target_venue?: string | null;
}

export interface PaperDraftUpdatePayload {
  title?: string;
  status?: PaperStatus;
  target_venue?: string | null;
  /** 版式模板 key（B4-9）。未知值后端报 400 UNKNOWN_TEMPLATE */
  template_key?: string;
}

export interface PaperSectionSavePayload {
  content: string;
  title?: string | null;
  /** 传入时做乐观并发校验，不匹配后端返回 409 */
  expected_revision?: number | null;
}

export interface PaperSectionGeneratePayload {
  section_kind: SectionKind;
  instruction?: string | null;
  document_ids?: string[];
  max_documents?: number;
}

/** 章节生成结果 —— notice 字段必须显示给用户，说明内容依据什么素材。 */
export interface PaperSectionGenerateResult {
  section: PaperSection;
  material_level: MaterialLevel;
  used_documents: Array<{ document_id: string; title: string }>;
  notice: string;
}

export interface PaperGenerateAllPayload {
  document_ids?: string[];
  instruction?: string | null;
  include_sections?: SectionKind[];
}

export interface PaperGenerateAllResult {
  draft_id: string;
  generated: PaperSectionGenerateResult[];
  failed: Array<{ section_kind: string; reason: string }>;
}

/* ---------------- C03 选中段落改写 ---------------- */

export type RewriteMode = "polish" | "shorten" | "expand" | "academic";

export interface PaperRewritePayload {
  text: string;
  mode: RewriteMode;
  instruction?: string | null;
  context?: string | null;
}

/** 改写候选。**注意没有 section 字段** —— 改写不落库，采纳由前端另走保存。 */
export interface PaperRewriteResult {
  original: string;
  rewritten: string;
  mode: RewriteMode;
  model: string;
  /** 如实说明：字数变化、模型是否自称加料 */
  notice: string;
  added_content: boolean;
  char_delta: number;
}


export interface SectionKindMeta {
  value: SectionKind;
  label: string;
}

export interface SectionKindsResponse {
  generatable: SectionKindMeta[];
  all: SectionKindMeta[];
}

/* ==================== 菜单 #10 投稿台账 ==================== */

export type SubmissionStatus =
  | "draft"
  | "submitted"
  | "under_review"
  | "major_revision"
  | "minor_revision"
  | "accepted"
  | "rejected"
  | "withdrawn"
  | "other";

export interface SubmissionEvent {
  from: string | null;
  to: string;
  at: string;
  note: string | null;
}

/** 投稿前检查的一项（E2）。条目定义由后端给，前端只渲染。 */
export interface ChecklistItem {
  key: string;
  label: string;
  /** 「查什么」，不是「注意 XX」。清单的价值在这里。 */
  hint: string;
  done: boolean;
}

export interface Submission {
  id: string;
  owner_id: string;
  owner_display_name: string | null;
  paper_draft_id: string | null;
  paper_title: string;
  venue: string;
  venue_type: string | null;
  status: SubmissionStatus;
  status_raw: string | null;
  submitted_at: string | null;
  decided_at: string | null;
  next_follow_up_at: string | null;
  status_history: SubmissionEvent[];
  is_archived: boolean;
  notes: string | null;
  created_at: string;
  updated_at: string;
  /** 投稿到当前（或决定）的天数，未投稿为 null */
  review_days: number | null;
  status_label: string;
  /** 已过跟进时间仍未更新 */
  is_overdue: boolean;
  /** 投稿前 6 项检查（E2）。条目定义与完成度都由后端算。 */
  checklist_items: ChecklistItem[];
  checklist_done: number;
  checklist_total: number;
  /** 6 项是否全勾。是否显示「可提交」由前端结合 status 判断 */
  checklist_ready: boolean;
}

export interface SubmissionPage {
  items: Submission[];
  total: number;
  page: number;
  page_size: number;
}

export interface SubmissionCreatePayload {
  paper_title: string;
  venue: string;
  venue_type?: string | null;
  paper_draft_id?: string | null;
  status?: SubmissionStatus;
  status_raw?: string | null;
  submitted_at?: string | null;
  next_follow_up_at?: string | null;
  notes?: string | null;
}

export interface SubmissionUpdatePayload {
  paper_title?: string;
  venue?: string;
  venue_type?: string | null;
  paper_draft_id?: string | null;
  status_raw?: string | null;
  submitted_at?: string | null;
  decided_at?: string | null;
  next_follow_up_at?: string | null;
  notes?: string | null;
  is_archived?: boolean;
}

export interface SubmissionTransitionPayload {
  status: SubmissionStatus;
  status_raw?: string | null;
  note?: string | null;
  decided_at?: string | null;
  next_follow_up_at?: string | null;
}

export interface StatusBucket {
  status: SubmissionStatus;
  label: string;
  count: number;
}

/** 投稿统计。avg_review_days 为 null 时页面要显示 note 说明原因，不能显示成 0。 */
export interface SubmissionStats {
  total: number;
  active: number;
  archived: number;
  by_status: StatusBucket[];
  avg_review_days: number | null;
  avg_sample_size: number;
  overdue: number;
  note: string;
}

/* ==================== 菜单 #11 成果展示与 PPT ==================== */

export type AchievementKind =
  | "paper"
  | "experiment"
  | "figure"
  | "dataset"
  | "code"
  | "patent"
  | "other";

export interface Highlight {
  label: string;
  value: string;
  source?: string | null;
}

export interface Achievement {
  id: string;
  owner_id: string;
  owner_display_name: string | null;
  kind: AchievementKind;
  kind_label: string;
  title: string;
  description: string | null;
  document_id: string | null;
  paper_draft_id: string | null;
  experiment_record_id: string | null;
  figure_key: string | null;
  highlights: Highlight[];
  include_in_ppt: boolean;
  display_order: number;
  created_at: string;
  updated_at: string;
  /** manual=手填；linked=引用了已有记录 */
  source_kind: string;
}

export interface AchievementGroup {
  kind: AchievementKind;
  label: string;
  count: number;
  items: Achievement[];
}

export interface AchievementBoard {
  total: number;
  ppt_count: number;
  groups: AchievementGroup[];
  /** 还没有数据的类型，前端应提示「暂无，去添加」 */
  empty_kinds: Array<{ kind: AchievementKind; label: string }>;
}

export interface AchievementCreatePayload {
  kind?: AchievementKind;
  title: string;
  description?: string | null;
  document_id?: string | null;
  paper_draft_id?: string | null;
  experiment_record_id?: string | null;
  figure_key?: string | null;
  highlights?: Highlight[];
  include_in_ppt?: boolean;
  display_order?: number;
}

export interface AchievementUpdatePayload {
  kind?: AchievementKind;
  title?: string;
  description?: string | null;
  document_id?: string | null;
  paper_draft_id?: string | null;
  experiment_record_id?: string | null;
  figure_key?: string | null;
  highlights?: Highlight[];
  include_in_ppt?: boolean;
  display_order?: number;
}

export interface PptExportPayload {
  title: string;
  subtitle?: string | null;
  only_include_in_ppt?: boolean;
  kinds?: AchievementKind[];
  /** 配色主题 id（`academic_blue` / `mono` / `dark` / `school`）。不传 = 后端默认 */
  theme?: string;
}

/**
 * PPT 主题与学术模板清单（B5-26 / B5-29）。
 *
 * **不在前端写死一份**：主题色值与模板节结构都在后端定义，
 * 前端抄一份后改后端必然忘同步 —— 症状是「选了模板 A、导出的是模板 B 的骨架」，
 * 且不报错。所以这里只声明类型，值一律来自 `GET /ppt/options`。
 */
export interface PptThemeOption {
  id: string;
  label: string;
  hint: string;
}

export interface PptTemplateSection {
  title: string;
  min_items: number;
  max_items: number;
  hint: string;
}

export interface PptTemplateOption {
  id: string;
  label: string;
  hint: string;
  minutes: number;
  sections: PptTemplateSection[];
}

/**
 * 一套主题的色板（W2-5，2026-12-20）—— 后端 `ppt_theme.palettes()` 下发，
 * 与导出用的是同一份值（十六进制不带 `#`；`background=null` 表示白底）。
 * 前端「组会 PPT 预览」只负责把这几个值套到 `:style` 上，不自己定义颜色。
 */
export interface PptThemePalette {
  ink: string;
  muted: string;
  faint: string;
  line: string;
  primary: string;
  primary_soft: string;
  accent: string;
  background: string | null;
  dark: boolean;
}

export interface PptOptions {
  themes: PptThemeOption[];
  templates: PptTemplateOption[];
  default_theme: string;
  /** 每套主题的色板（按主题 id 查）；老接口没有这个字段 → 预览回落中性色 */
  theme_palettes?: Record<string, PptThemePalette>;
}

/** PPT 导出能力自检。available=false 时前端应禁用按钮并显示 how_to_fix。 */
export interface PptExportAvailability {
  available: boolean;
  reason: string;
  how_to_fix: string;
  candidate_count: number;
}
