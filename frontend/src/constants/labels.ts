/** 中文展示文案：角色与账号状态的标签、颜色映射。 */

import type {
  DocumentSource,
  DocumentVisibility,
  IdeaStatus,
  UserRole,
  UserStatus,
} from "@/types/api";

export const ROLE_LABELS: Record<UserRole, string> = {
  admin: "管理员",
  mentor: "导师",
  member: "会员",
  guest: "访客",
};

export const ROLE_TAG_TYPES: Record<UserRole, "danger" | "warning" | "primary" | "info"> = {
  admin: "danger",
  mentor: "warning",
  member: "primary",
  guest: "info",
};

export const STATUS_LABELS: Record<UserStatus, string> = {
  pending: "待审核",
  approved: "已通过",
  rejected: "已驳回",
  disabled: "已停用",
};

export const STATUS_TAG_TYPES: Record<UserStatus, "warning" | "success" | "danger" | "info"> = {
  pending: "warning",
  approved: "success",
  rejected: "danger",
  disabled: "info",
};

export const AUDIT_ACTION_LABELS: Record<string, string> = {
  "user.register": "会员注册申请",
  "user.approve": "审核通过",
  "user.reject": "审核驳回",
  "auth.login.success": "登录成功",
  "auth.login.failed": "登录失败",
  "auth.login.blocked": "登录被拦截",
  "permission.denied": "越权访问被拒",
  "admin.bootstrap": "管理员初始化",
  "document.create": "文献录入",
  "document.update": "文献编辑",
  "document.merge": "文献合并",
  "document.delete": "文献删除",
  "idea.generate": "科研 IDR 生成",
  "idea.update": "科研 IDR 修订",
  "idea.publish": "科研 IDR 发布",
  "idea.feedback": "科研 IDR 反馈",
  "idea.export": "科研 IDR 导出",
  "idea.subscription": "IDR 订阅偏好更新",
  "feedback.submit": "提交闭环反馈",
  "preference.update": "偏好库更新",
  "iteration.record": "记录迭代",
  "experiment.create": "创建 A/B 实验",
  "experiment.start": "开始 A/B 实验",
  "experiment.evaluate": "评估 A/B 实验",
  "experiment.adopt": "采纳实验变体",
  "experiment.rollback": "回滚实验",
  "intervention.apply": "人工干预",
  "intervention.revert": "回滚干预",
};

export const SOURCE_LABELS: Record<DocumentSource, string> = {
  pdf: "PDF 上传",
  bibtex: "BibTeX",
  doi: "DOI 导入",
  link: "链接导入",
  manual: "手工录入",
};

export const VISIBILITY_LABELS: Record<DocumentVisibility, string> = {
  private: "仅自己",
  team: "团队可见",
  public: "公开",
};

export const VISIBILITY_TAG_TYPES: Record<
  DocumentVisibility,
  "info" | "primary" | "success"
> = {
  private: "info",
  team: "primary",
  public: "success",
};

export const DUPLICATE_REASON_LABELS: Record<string, string> = {
  file_hash: "文件指纹相同",
  doi: "DOI 相同",
  title_year: "标题与年份相同",
};

export const IDEA_STATUS_LABELS: Record<IdeaStatus, string> = {
  draft: "草稿",
  published: "已发布",
  archived: "已归档",
};

export const IDEA_STATUS_TAG_TYPES: Record<IdeaStatus, "info" | "success" | "warning"> = {
  draft: "info",
  published: "success",
  archived: "warning",
};

/** 评分维度中文名（FR3.1 可解释评分）。 */
export const IDEA_SCORE_LABELS: Record<string, string> = {
  novelty: "新颖性",
  feasibility: "可行性",
  impact: "影响面",
  compliance: "合规性",
};

/** 推送通道中文名。 */
export const IDEA_CHANNEL_LABELS: Record<string, string> = {
  inbox: "站内信",
  email: "邮件",
};

/** 推送结果中文名。 */
export const IDEA_PUSH_STATUS_LABELS: Record<string, string> = {
  success: "已推送",
  failed: "推送失败",
  skipped: "已跳过",
};

// ---------------- 闭环反馈与迭代（FR4） ----------------

export const FEEDBACK_VERDICT_LABELS: Record<string, string> = {
  useful: "有用",
  useless: "无用",
  infeasible: "不可行",
  misunderstood: "理解错误",
  outdated: "信息过时",
  off_topic: "偏离主题",
  other: "其他",
};

export const FEEDBACK_VERDICT_TAG_TYPES: Record<
  string,
  "success" | "danger" | "warning" | "info"
> = {
  useful: "success",
  useless: "danger",
  infeasible: "warning",
  misunderstood: "warning",
  outdated: "info",
  off_topic: "info",
  other: "info",
};

export const FEEDBACK_TARGET_LABELS: Record<string, string> = {
  idea: "科研 IDR",
  review: "文献综述",
  brief: "文献简报",
  document: "文献",
  search_hit: "检索命中",
};

export const ITERATION_COMPONENT_LABELS: Record<string, string> = {
  prompt: "提示词",
  retrieval: "检索策略",
  ranking: "排序模型",
  scoring: "评分权重",
  briefing: "简报生成",
};

/** 与后端 ExperimentRecordStatus 枚举逐字对齐（planning/running/finished/failed）。
 *  11-13 前这里用的是 draft/completed/adopted/rolled_back，
 *  FeedbackView.vue 取不到值会显示空白。 */
export const EXPERIMENT_STATUS_LABELS: Record<string, string> = {
  planning: "计划中",
  running: "进行中",
  finished: "已完成",
  failed: "已作废",
};

export const EXPERIMENT_STATUS_TAG_TYPES: Record<
  string,
  "info" | "primary" | "success" | "warning" | "danger"
> = {
  planning: "info",
  running: "primary",
  finished: "success",
  failed: "danger",
};

export const INTERVENTION_ACTION_LABELS: Record<string, string> = {
  fix_tags: "修正标签",
  reindex: "重建索引",
  recalibrate: "再校准评分权重",
  export_samples: "导出反馈样本",
  adopt_variant: "采纳实验变体",
  rollback_variant: "回滚实验",
  revert: "回滚干预",
};

export const PREFERENCE_DIMENSION_LABELS: Record<string, string> = {
  tag: "标签",
  topic: "主题",
  reason: "原因",
  source: "来源",
  category: "分类",
  method: "方法",
  venue: "期刊",
};
