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

/**
 * 审计动作的中文名。
 *
 * ## 为什么必须覆盖 `AuditAction` 的每一个成员
 *
 * 这张表原先只有 28 条，而后端 `AuditAction` 定义了 84 个动作 ——
 * **管理端的「审计日志」页有 56 个动作直接显示英文原文**（`search.run`、
 * `qa.ask`、`paper.export` …）。用户看不懂，运营也没法筛。
 *
 * 现在由 `frontend/tests/audit-labels.spec.ts` 直接读后端枚举做全量比对：
 * 后端新增一个动作、前端忘了补，测试立刻红。**靠人记是对不住的**——
 * 这张表已经漏过一次，而且漏了没人发现（因为英文原文看起来"也不算错"）。
 *
 * ## 命名口径
 *
 * 统一「做什么 + 对象」，动词在前：
 * 动作用户看得懂的说法（`reindex` → 「重建分块」而不是「重索引」），
 * 保留原文里的专有名词（IDR、A/B 实验、图谱）。
 */
export const AUDIT_ACTION_LABELS: Record<string, string> = {
  // ---- 账号与鉴权 ----
  "user.register": "会员注册申请",
  "user.approve": "审核通过",
  "user.reject": "审核驳回",
  "user.assign_mentor": "指定导师",
  "auth.login.success": "登录成功",
  "auth.login.failed": "登录失败",
  "auth.login.blocked": "登录被拦截",
  "permission.denied": "越权访问被拒",
  "admin.bootstrap": "管理员初始化",

  // ---- 文献库 ----
  "document.create": "文献录入",
  "document.update": "文献编辑",
  "document.merge": "文献合并",
  "document.delete": "文献删除",
  "document.reindex": "重建文献分块",
  "document.fulltext.attach": "补挂原文",
  // B3-29：扫描版 OCR。与「重建文献分块」分开命名 ——
  // 前者是「从图片里认出字」，后者是「重新切已有文本」，
  // 审计里混成一个动作就看不出用户到底做了什么
  "document.ocr": "扫描版 OCR 识别",
  "document.citation_expand_import": "引文候选入库",
  "document.annotation.create": "添加标注",
  "document.annotation.update": "修改标注",
  "document.annotation.delete": "删除标注",
  // B3-16：导出与存笔记分开命名 —— 一个「带走」、一个「留下」，
  // 审计里混成一个动作就看不出用户是下载了还是沉淀了
  "document.annotation.export": "导出标注",
  "document.annotation.to_note": "标注存为笔记",
  "document.attachment.add": "添加附件",
  "document.attachment.delete": "删除附件",
  "saved_search.create": "保存智能分类",
  "saved_search.delete": "删除智能分类",
  "document.citation_expand": "引文滚雪球",
  "document.note.create": "新建摘录",
  "document.note.delete": "删除摘录",
  "document.citation_export": "导出引文",
  "document.dossier_export": "导出阅读材料包",
  // ---- 机构生命周期（M3-3）----
  // 这两个动作只有超管能做，但审计页是所有人可见自己的操作历史，
  // 缺标签时会直接显示英文原文（`organization.purge`），对用户等于噪音。
  "organization.export": "导出机构数据",
  "organization.purge": "删除机构",

  // ---- 联网检索 ----
  "keyword_group.create": "新建关键词组",
  "keyword_group.update": "编辑关键词组",
  "keyword_group.delete": "删除关键词组",
  "search.run": "执行检索",
  "search.import": "检索命中入库",
  "search.source.test": "测试检索源",
  "search.scheduled_run": "定时检索",
  "search.auto_import": "自动入库",

  // ---- 简报与综述 ----
  "brief.generate": "生成简报",
  "brief.submit_review": "简报提交审核",
  "brief.update": "简报编辑",
  "brief.approve": "简报审核通过",
  "brief.reject": "简报驳回",
  "brief.send": "简报推送",
  "review.generate": "生成综述",
  "review.export": "导出综述",
  "review.delete": "删除综述",
  "review.extraction_edit": "修改抽取表",
  "review.section_edit": "修改综述章节",
  "review.document_edit": "整篇编辑综述",
  "review.version_restore": "回滚综述版本",
  "matrix.generate": "生成文献矩阵",
  "matrix.export": "导出文献矩阵",
  "matrix.delete": "删除文献矩阵",
  "defense.generate": "生成答辩模拟",
  "defense.export": "导出答辩模拟",
  "defense.delete": "删除答辩模拟",
  "proposal.generate": "组装开题报告",
  "proposal.export": "导出开题报告",
  "proposal.delete": "删除开题报告",

  // ---- 检索与问答 ----
  "rag.search": "片段检索",
  "qa.session.create": "新建问答会话",
  "qa.session.delete": "删除问答会话",
  "qa.ask": "提问",
  "qa.attachment.upload": "上传会话附件",
  "qa.attachment.delete": "删除会话附件",

  // ---- 科研 IDR 与选题 ----
  "idea.generate": "研究方案生成",
  "idea.to_plan": "研究方案转选题",
  "idea.update": "研究方案修订",
  "idea.publish": "研究方案发布",
  "idea.delete": "删除研究方案",
  "idea.feedback": "研究方案反馈",
  "idea.export": "研究方案导出",
  "idea.subscription": "研究方案订阅偏好更新",

  // ---- 实验与迭代 ----
  "experiment.create": "创建 A/B 实验",
  "experiment.start": "开始 A/B 实验",
  "experiment.evaluate": "评估 A/B 实验",
  "experiment.adopt": "采纳实验变体",
  "experiment.rollback": "回滚实验",
  "intervention.apply": "人工干预",
  "intervention.revert": "回滚干预",
  "iteration.record": "记录迭代",
  "feedback.submit": "提交评价",
  "preference.update": "偏好库更新",

  // ---- 领域知识 ----
  "domain.parameter.extract": "抽取工艺参数",
  "domain.defect.annotate": "缺陷标注",
  "domain.graph.build": "重建知识图谱",
  "domain.graph.query": "图谱查询",
  "domain.plan.recommend": "推荐工艺方案",
  "domain.plan.evaluate": "评估工艺方案",
  "domain.entity.create": "新建图谱实体",
  "domain.entity.update": "编辑图谱实体",
  "domain.entity.delete": "删除图谱实体",
  "domain.entity.merge": "合并图谱实体",
  "domain.entity.lock": "锁定图谱实体",
  "domain.entity.unlock": "解锁图谱实体",
  "domain.relation.create": "新建图谱关系",
  "domain.relation.delete": "删除图谱关系",
  "domain.relation.lock": "锁定图谱关系",
  "domain.relation.unlock": "解锁图谱关系",
  "domain.merge_mapping.delete": "删除合并映射",

  // ---- 论文、成果与协作 ----
  "paper.export": "导出论文 Word",
  // 章节回滚（B4-8）：与「导出」分开是因为它改正文，
  // 运营筛「这份稿子被回退过吗」要靠它
  "paper.section.restore": "回滚论文章节",
  // 图样式模板（D2）。这里是「外观参数」，不是「图本身」——
  // 用户看到这条时不该以为自己的图被改了
  "figure.template.save": "保存图样式模板",
  "figure.template.delete": "删除图样式模板",
  "agent.run": "运行多智能体任务",
  "mentor.feedback.create": "发送导师留言",
  "mentor.feedback.update": "更新导师留言",
  "mentor.feedback.reply": "回复导师留言",
};

export const SOURCE_LABELS: Record<DocumentSource, string> = {
  pdf: "PDF 上传",
  bibtex: "BibTeX",
  ris: "RIS 导入",
  doi: "DOI 导入",
  link: "链接导入",
  manual: "手工录入",
  citation: "引文扩展",
};

/**
 * 可见范围的中文标签。
 *
 * ## 这两档的语义在 M3（2026-12-13）被**收窄**了，文案跟着改
 *
 * A4（2026-12-10）时后端判定是 `visibility == "team" and role == "member"`，
 * 所以那时 `team` 真的是「全体成员可见」（系统里没有团队实体）。
 *
 * M3 加了机构维度后，`library.visible_condition` 里叠了
 * `owner_id IN (SELECT id FROM users WHERE org_id = 我的机构)`，
 * 于是 `team` 与 `public` 的范围**都被限死在同校**。
 *
 * 沿用旧文案会有两个方向的误导：
 * - `team` 写「全体成员」→ 用户以为外校也能看（实际不能），可能因此不敢传
 * - `public` 写「未登录的访客也能看到」→ **完全错误**：本系统没有任何匿名
 *   访问路径，所有接口都要 token，未登录一律 401
 *
 * 「上传同意的整件事就是让人敢传，一处承诺与实现不一致，足以让最谨慎的
 * 那部分人继续不上传」—— 这条原则没变，所以文案必须跟着实现走。
 */
export const VISIBILITY_LABELS: Record<DocumentVisibility, string> = {
  private: "仅自己",
  team: "本校成员可见",
  public: "本校公开",
};

/**
 * 上传时每档的**真实含义**（A4 验收点 ③）。
 *
 * 只写"谁能看"，不写"我们保证安全" —— 后者是无法验证的承诺，
 * 而 `npm run verify:copy` 的禁词表里就有这一类。
 */
export const VISIBILITY_HINTS: Record<DocumentVisibility, string> = {
  private: "只有你能看到。未发表的数据建议留在这里。",
  team: "本校已注册用户都能看到和引用（含导师与同学）。外校看不到。",
  public: "本校所有账号都能看到，含只读访客。**外校同样看不到**。",
};

export const VISIBILITY_TAG_TYPES: Record<
  DocumentVisibility,
  "info" | "primary" | "success"
> = {
  private: "info",
  team: "primary",
  public: "success",
};

/** 「可见范围」列的一格展示（文案 + 颜色）。 */
export interface DocumentScopeDisplay {
  label: string;
  tagType: "info" | "primary" | "success";
}

/**
 * 列表「可见范围」列的派生展示。
 *
 * ## 为什么不能直接读 `document.visibility`
 *
 * `visibility` 是**所有者设的**，从读者视角看只说对一半：
 * 组员 B 打开文献库，看到 84 篇组员 A 共享的文献，全写「团队可见」——
 * 他分不清「这是我传出去在共享」还是「这是别人共享给我的」。
 * 后者他只能读，改不了也删不掉，这个差别必须写在脸上。
 *
 * 所以只补一类：**他人 + team → 「他人共享」**。其余保持原语义不改 ——
 * 自己传的 team 仍写「团队可见」，因为「哪些我共享出去了」同样要看得见；
 * 若按「我上传 / 他人共享 / 公开」三态改写，自己共享的 81 篇会一起变成
 * 「我上传」，「已共享」这个信息就没了。
 *
 * 别人的 private 文献后端不会下发，但万一将来放开（比如导师看学生草稿），
 * 这里也不能写「仅自己」——那是对着别人的文献说假话。写成「仅作者可见」永远成立。
 */
export function resolveDocumentScope(
  doc: { owner_id: string; visibility: DocumentVisibility },
  viewerId: string | null | undefined,
): DocumentScopeDisplay {
  // 公开就是公开，谁传的都一样
  if (doc.visibility === "public") {
    return { label: VISIBILITY_LABELS.public, tagType: VISIBILITY_TAG_TYPES.public };
  }
  // 当前用户未知（未登录 / 还没拉到 me）：无从判断归属，退回原始可见范围
  if (!viewerId) {
    return {
      label: VISIBILITY_LABELS[doc.visibility],
      tagType: VISIBILITY_TAG_TYPES[doc.visibility],
    };
  }
  if (doc.owner_id !== viewerId) {
    // 「组内共管」改成「他人共享」：既然没有"组"，就不能再说"组内"。
    // 这个词要回答的是"这不是我的、我能改吗" —— 说"他人共享"更准确。
    return doc.visibility === "team"
      ? { label: "他人共享", tagType: "primary" }
      : { label: "仅作者可见", tagType: "info" };
  }
  return {
    label: VISIBILITY_LABELS[doc.visibility],
    tagType: VISIBILITY_TAG_TYPES[doc.visibility],
  };
}

export const DUPLICATE_REASON_LABELS: Record<string, string> = {
  file_hash: "文件指纹相同",
  doi: "DOI 相同",
  title_year: "标题与年份相同",
  // 软同（B3-9）：只提示、不合并 —— 预印本与正刊同名不同年就是这一类。
  // 文案写「高度相似」而不是「相同」：界面上这两个词会让用户做完全不同的决定
  // （「相同」= 删一条；「相似」= 先看看是不是不同版本）。
  title_overlap: "标题高度相似（可能是同一篇的不同版本）",
  // 标题一字不差、但年份不同。**不能沿用 `title_year`**：那个标签说「年份相同」，
  // 而这里恰恰是年份不同 —— 用户会据「年份相同」直接合并掉一个版本。
  title_only: "标题相同、年份不同（可能是预印本与正刊）",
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
  idea: "研究方案",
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

// ---------------- 术语表（P3-㉑ 2026-11-26 建，2026-12-03 扩到 10 条） ----------------

/**
 * 界面自造词的「一句话定义」。
 *
 * ## 什么词才配进这张表
 *
 * 只收「跨页面出现、且名字本身不该改」的词；只出现 1~2 处的一律改名，不进本表。
 * （判据见 `docs/产品诊断与重做方案.md` §5.2）
 *
 * ## 定义写法约束
 *
 * ① ≤25 字（浮层 240px 宽，3 行内读完）；
 * ② **不用术语解释术语**（「分块」不能写"chunk 的切片"）；
 * ③ 写「对你有什么用」，不写「系统怎么实现」。
 *
 * ## 命名已统一（2026-12-03 用户拍板）
 *
 * `IDR` / `Idea` / 「研究方案」原先是同一个东西的三个名字
 * （菜单「Idea 工作台」/ 区块「生成 Idea」/ 按钮「生成 IDR」）。
 * **现在界面统一叫「研究方案」**，代码标识符（`IdeaView.vue` / `idea_id` / `/ideas` 路由）不动。
 * `docs/工作计划表.md` D-03。
 *
 * 原先 `DefaultLayout.vue` 写过「保留『科研 IDR』：这是需求方原话里的名字，改了反而对不上」——
 * 那条已作废，理由变了：**汇报时仍可以口头说 IDR，但界面不该让新用户猜。**
 */
export interface TermDef {
  /** 界面上显示的词（改名后必须与界面完全一致，e2e 靠它匹配） */
  label: string;
  /** ≤25 字，不用术语解释术语，写"对你有什么用" */
  definition: string;
  /** 出现在哪些页面 —— 给维护者看，不渲染 */
  pages: string[];
}

export const TERM_DEFS = {
  /** 原 `idr`（2026-12-03 改名，key 同步） */
  research_plan: {
    label: "研究方案",
    definition: "读完全部相关文献后，告诉你还能做什么",
    pages: ["菜单", "工作台", "研究方案", "实验对比"],
  },
  useful_rate: {
    label: "有用率",
    definition: "有人收藏、或人工评分平均 ≥3.5 的占比",
    pages: ["研究方案", "反馈与迭代"],
  },
  chunk: {
    label: "分块",
    definition: "把一篇文献切成的检索小段，引用能定位到它",
    pages: ["RAG 检索与综述", "实验对比"],
  },
  excerpt: {
    label: "片段",
    definition: "回答里被引用的那几行原文，点角标能看到",
    pages: ["知识库问答", "RAG 检索与综述"],
  },
  traceable: {
    label: "可溯源",
    definition: "每条结论都能回到某篇文献的某一句",
    pages: ["RAG 检索与综述", "知识库问答"],
  },
  citation_marker: {
    label: "引用角标",
    definition: "正文里那个小方块数字，点它跳到原文",
    pages: ["知识库问答", "RAG 检索与综述"],
  },
  prompt_version: {
    label: "提示词版本",
    definition: "生成时用的那套指令的编号，用来复现同一条结果",
    pages: ["研究方案", "RAG 检索与综述"],
  },
  hit: {
    label: "命中",
    definition: "检索结果里匹配上你关键词的那一条",
    pages: ["联网文献检索", "知识库", "RAG 检索与综述"],
  },
  scope: {
    label: "检索范围",
    definition: "这次只在哪些文献里找答案，不选就是全部",
    pages: ["知识库问答", "RAG 检索与综述"],
  },
  project: {
    label: "课题",
    definition: "一个研究项目的容器，把文献和产出按课题分开",
    pages: ["顶栏", "文献库", "论文撰写", "RAG 检索与综述"],
  },
} as const satisfies Record<string, TermDef>;

export type TermKey = keyof typeof TERM_DEFS;

/**
 * 术语表 → Markdown 表格。
 *
 * **单一数据源**：`docs/术语表.md` 从这里生成，不要在文档里手抄一份。
 * 生成方式见 `docs/术语表.md` 顶部。
 */
export function termDefsToMarkdown(): string {
  const rows = Object.entries(TERM_DEFS).map(
    ([key, d]) => `| \`${key}\` | **${d.label}** | ${d.definition} | ${d.pages.join(" / ")} |`,
  );
  return [
    "| key | 界面显示 | 一句话定义 | 出现页面 |",
    "|---|---|---|---|",
    ...rows,
  ].join("\n");
}
