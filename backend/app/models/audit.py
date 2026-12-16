"""审计日志模型（NFR4）。

设计要点：
- 只追加、不修改、不删除（接口层不提供写/改/删）；
- 记录动作、结果、操作者、目标、来源 IP 与 UA，支持事后追溯；
- 保留 actor_email 冗余字段，账号被删除后仍可追溯历史行为。
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import JSON, DateTime, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class AuditResult(str, Enum):
    """操作结果。"""

    success = "success"
    failure = "failure"
    denied = "denied"


class AuditAction(str, Enum):
    """审计动作枚举（新增动作时同步更新此处，避免出现魔法字符串）。"""

    user_register = "user.register"
    user_approve = "user.approve"
    user_reject = "user.reject"
    user_assign_mentor = "user.assign_mentor"
    login_success = "auth.login.success"
    login_failed = "auth.login.failed"
    login_blocked = "auth.login.blocked"
    permission_denied = "permission.denied"
    admin_bootstrap = "admin.bootstrap"
    document_create = "document.create"
    document_update = "document.update"
    document_merge = "document.merge"
    document_delete = "document.delete"
    keyword_group_create = "keyword_group.create"
    keyword_group_update = "keyword_group.update"
    keyword_group_delete = "keyword_group.delete"
    search_run = "search.run"
    search_import = "search.import"
    source_test = "search.source.test"
    brief_generate = "brief.generate"
    brief_submit = "brief.submit_review"
    brief_update = "brief.update"
    brief_approve = "brief.approve"
    brief_reject = "brief.reject"
    brief_send = "brief.send"
    scheduled_search = "search.scheduled_run"
    search_auto_import = "search.auto_import"
    document_reindex = "document.reindex"
    document_fulltext_attach = "document.fulltext.attach"
    #: 扫描版 OCR 识别（B3-29）。
    #:
    #: 单列而不是复用 reindex：两者的失败原因完全不同
    #: （reindex 是「抽不出文本」，OCR 是「引擎没装/图太糊」），
    #: 排查时看动作就知道该查哪一头。
    document_ocr = "document.ocr"
    document_attachment_add = "document.attachment.add"
    document_attachment_delete = "document.attachment.delete"
    # 保存的检索（B3-6）：侧栏「智能分类」的增删
    saved_search_create = "saved_search.create"
    saved_search_delete = "saved_search.delete"
    citation_expand = "document.citation_expand"
    #: 文献标注（B3-14）
    document_annotation_create = "document.annotation.create"
    document_annotation_update = "document.annotation.update"
    document_annotation_delete = "document.annotation.delete"
    #: 标注导出（B3-16）：下载 Markdown / 存为文献笔记。
    #: 单列两个动作而不是复用 note_create：下载是「离开系统」，
    #: 存笔记是「沉淀在系统里」，审计要能分开数。
    document_annotation_export = "document.annotation.export"
    document_annotation_to_note = "document.annotation.to_note"
    #: 引文候选入库（B3-12）
    citation_expand_import = "document.citation_expand_import"
    note_create = "document.note.create"
    note_delete = "document.note.delete"
    citation_export = "document.citation_export"
    # C3：批量导出「文献 + 摘录 + 领域标注」成 Markdown / Word。
    # 单列一个动作而不是复用 citation_export：后者的语义是"参考文献列表"，
    # 混用会让审计里看不出用户导的到底是引文还是材料包。
    document_export = "document.dossier_export"
    # 机构生命周期（M3-3）：导出与删除都是「影响一个机构全部数据」的动作，
    # 必须留审计 —— 尤其 purge，日志本身就是「删过」的唯一凭证
    # （业务数据已删，只剩这条记录）。
    organization_export = "organization.export"
    organization_purge = "organization.purge"
    review_export = "review.export"
    review_generate = "review.generate"
    review_delete = "review.delete"
    # 文献矩阵（P1，2026-12-16）：独立于综述的「选文献 → 对照表」入口
    matrix_generate = "matrix.generate"
    matrix_export = "matrix.export"
    matrix_delete = "matrix.delete"
    # 答辩模拟（P2，2026-12-16）
    defense_generate = "defense.generate"
    defense_export = "defense.export"
    defense_delete = "defense.delete"
    # 开题报告组装（P3，2026-12-16）
    proposal_generate = "proposal.generate"
    proposal_export = "proposal.export"
    proposal_delete = "proposal.delete"
    # 抽取表单元格人工修改（B4-2）：与 generate 分开，
    # 统计「人改了多少」时不该把一次生成也算进去
    review_extraction_edit = "review.extraction_edit"
    # 章节正文人工修改（B4-5）：与「抽取格修改」分开 ——
    # 前者是写正文，后者是整理素材，统计口径不是一回事
    review_section_edit = "review.section_edit"
    # 整篇编辑（B4-7）：与节级分开。它一次能改标题、增删节、改研究空白/时间线，
    # 出事时「哪些是模型写的、哪些是人重写的」要能分开查
    review_document_edit = "review.document_edit"
    # 回滚到历史版本（B4-7）
    review_version_restore = "review.version_restore"
    rag_search = "rag.search"
    idea_generate = "idea.generate"
    idea_to_plan = "idea.to_plan"
    idea_update = "idea.update"
    idea_publish = "idea.publish"
    idea_delete = "idea.delete"
    idea_feedback = "idea.feedback"
    idea_export = "idea.export"
    idea_subscription = "idea.subscription"
    feedback_submit = "feedback.submit"
    preference_update = "preference.update"
    iteration_record = "iteration.record"
    experiment_create = "experiment.create"
    experiment_start = "experiment.start"
    experiment_evaluate = "experiment.evaluate"
    experiment_adopt = "experiment.adopt"
    experiment_rollback = "experiment.rollback"
    intervention_apply = "intervention.apply"
    intervention_revert = "intervention.revert"
    parameter_extract = "domain.parameter.extract"
    defect_annotate = "domain.defect.annotate"
    graph_build = "domain.graph.build"
    graph_query = "domain.graph.query"
    plan_recommend = "domain.plan.recommend"
    plan_evaluate = "domain.plan.evaluate"
    entity_create = "domain.entity.create"
    entity_update = "domain.entity.update"
    entity_delete = "domain.entity.delete"
    entity_merge = "domain.entity.merge"
    entity_lock = "domain.entity.lock"
    entity_unlock = "domain.entity.unlock"
    relation_create = "domain.relation.create"
    relation_delete = "domain.relation.delete"
    relation_lock = "domain.relation.lock"
    relation_unlock = "domain.relation.unlock"
    merge_mapping_delete = "domain.merge_mapping.delete"
    qa_session_create = "qa.session.create"
    qa_session_delete = "qa.session.delete"
    qa_ask = "qa.ask"
    qa_attachment_upload = "qa.attachment.upload"
    qa_attachment_delete = "qa.attachment.delete"
    agent_run = "agent.run"
    #: 保存图样式模板（D2）。重名覆盖也记这个动作 ——
    #: 覆盖是「改」不是「建」，但对审计来说都是「这套样式被写了一次」，
    #: 分成两个动作只会让统计口径多一个没人用的分母。
    figure_template_save = "figure.template.save"
    figure_template_delete = "figure.template.delete"
    paper_export = "paper.export"
    #: 章节回滚到历史版本（B4-8）。与「保存」分开记：
    #: 回滚是把旧内容盖回来，审计时要能查「这份稿子有没有被回退过」
    paper_section_restore = "paper.section.restore"
    mentor_feedback_create = "mentor.feedback.create"
    mentor_feedback_update = "mentor.feedback.update"
    # 学生对留言的回复 / 撤回（2026-11-15）。与 update 分开记，
    # 审计时要能一眼看出「学生说过话」而不只是「改过状态」。
    mentor_feedback_reply = "mentor.feedback.reply"


class AuditLog(Base):
    """审计日志表。"""

    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    result: Mapped[str] = mapped_column(String(16), nullable=False)

    target_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<AuditLog {self.action} {self.result}>"
