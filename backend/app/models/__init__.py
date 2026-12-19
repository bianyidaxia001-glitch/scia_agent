"""ORM 模型包：所有业务表在此登记，Alembic 依赖本模块完成元数据发现。"""

from app.models.achievement_script import AchievementScript
from app.models.annotation import AnnotationColor, AnnotationKind, DocumentAnnotation
from app.models.attachment import AttachmentKind, DocumentAttachment
from app.models.agent import AgentRun, AgentRunStatus
from app.models.audit import AuditAction, AuditLog, AuditResult
from app.models.brief import (
    Brief,
    BriefDelivery,
    BriefItem,
    BriefPeriod,
    BriefStatus,
    DeliveryChannel,
    DeliveryStatus,
)
from app.models.chunk import DocumentChunk
from app.models.job import Job, JobKind, JobStatus
from app.models.demo_sample import DemoSample
from app.models.document import Document, DocumentSource, DocumentVisibility
# B9-6 的 LLM 抽取缓存。**必须在这里转出** —— 它原先定义在
# `services/domain/extraction_cache.py` 里，alembic 看不见，
# 下一次 `--autogenerate` 会生成 `DROP TABLE domain_extractions`。
from app.models.domain_extraction import DomainExtraction
from app.models.experiment import ExperimentRecord, ExperimentRecordStatus
from app.models.experiment_attachment import ExperimentAttachment
from app.models.organization import Organization
from app.models.project import ResearchProject
from app.models.paper import PaperDraft, PaperSection, PaperStatus, SectionKind
from app.models.research import (
    Achievement,
    AchievementKind,
    EvidenceSource,
    TopicPlan,
    TopicPlanStatus,
)
from app.models.submission import SubmissionRecord, SubmissionStatus
from app.models.domain import (
    EXTRACTOR_VERSION,
    SOURCE_LEXICON,
    SOURCE_LLM,
    SOURCE_MANUAL,
    SOURCE_MERGED,
    DefectAnnotation,
    EntityType,
    ExperimentPlan,
    GraphBuild,
    GraphEntity,
    GraphMergeMapping,
    GraphRelation,
    PlanStatus,
    ProcessParameter,
    RelationPredicate,
)
from app.models.feedback import (
    ABAssignment,
    ABExperiment,
    ABVariant,
    ExperimentStatus,
    FeedbackItem,
    FeedbackTargetType,
    FeedbackVerdict,
    Intervention,
    InterventionAction,
    IterationComponent,
    IterationLog,
    Preference,
    PreferenceDimension,
)
from app.models.idea import (
    FeedbackChannel,
    Idea,
    IdeaFeedback,
    IdeaPush,
    IdeaStatus,
    IdeaSubscription,
)
from app.models.library_figure import FigureSource, LibraryFigure
from app.models.collection import Collection, CollectionDocument
from app.models.matrix import DocMatrix
from app.models.defense import DefenseSet
from app.models.proposal import ProposalReport
# D2：图样式模板。**必须在这里转出** —— 它不转出时 alembic 看不见，
# 下一次 `--autogenerate` 会生成 `DROP TABLE figure_templates`
# （与 `domain_extraction` 踩过的坑同一个，见那里的注释）。
from app.models.figure_template import FigureTemplate
from app.models.mentor_feedback import (
    MentorAttachmentSide,
    MentorFeedback,
    MentorFeedbackAttachment,
    MentorFeedbackKind,
    MentorFeedbackStatus,
)
from app.models.note import DocumentNote
from app.models.override import ALLOWED_OVERRIDE_KEYS, RuntimeOverride
from app.models.paper_version import PaperSectionVersion
from app.models.qa import QAAttachment, QAAttachmentChunk, QAMessage, QASession
from app.models.review import Review, ReviewStatus
from app.models.review_edit import ReviewExtractionEdit
from app.models.review_version import ReviewVersion
from app.models.saved_search import SavedSearch
from app.models.search import (
    BooleanLogic,
    KeywordGroup,
    ScheduleFrequency,
    SearchHit,
    SearchHitState,
    SearchRun,
    SearchRunStatus,
)
from app.models.user import User, UserRole, UserStatus

__all__ = [
    "ABAssignment",
    "ABExperiment",
    "ABVariant",
    "Achievement",
    "AchievementKind",
    "AchievementScript",
    "AttachmentKind",
    "AgentRun",
    "AgentRunStatus",
    "ALLOWED_OVERRIDE_KEYS",
    "AuditAction",
    "AuditLog",
    "AuditResult",
    "BooleanLogic",
    "Brief",
    "BriefDelivery",
    "BriefItem",
    "BriefPeriod",
    "BriefStatus",
    "DeliveryChannel",
    "DeliveryStatus",
    "DefectAnnotation",
    "DemoSample",
    "Document",
    "DocumentAnnotation",
    "DocumentAttachment",
    "DocumentChunk",
    "DocumentNote",
    "DocumentSource",
    "DocumentVisibility",
    "DomainExtraction",
    "EvidenceSource",
    "EXTRACTOR_VERSION",
    "SOURCE_LEXICON",
    "SOURCE_LLM",
    "SOURCE_MANUAL",
    "SOURCE_MERGED",
    "EntityType",
    "ExperimentPlan",
    "ExperimentAttachment",
    "ExperimentRecord",
    "ExperimentRecordStatus",
    "ExperimentStatus",
    "FeedbackChannel",
    "FeedbackItem",
    "FeedbackTargetType",
    "FeedbackVerdict",
    "GraphBuild",
    "GraphEntity",
    "GraphMergeMapping",
    "GraphRelation",
    "Idea",
    "IdeaFeedback",
    "IdeaPush",
    "IdeaStatus",
    "IdeaSubscription",
    "Intervention",
    "InterventionAction",
    "IterationComponent",
    "IterationLog",
    "DefenseSet",
    "ProposalReport",
    "DocMatrix",
    "Collection",
    "CollectionDocument",
    "Job",
    "LibraryFigure",
    "FigureSource",
    "FigureTemplate",
    "JobKind",
    "JobStatus",
    "KeywordGroup",
    "MentorFeedback",
    "MentorFeedbackKind",
    "MentorFeedbackStatus",
    "PaperDraft",
    "PaperSection",
    "PaperStatus",
    "PlanStatus",
    "Preference",
    "PreferenceDimension",
    "ProcessParameter",
    "QAAttachment",
    "QAAttachmentChunk",
    "QAMessage",
    "QASession",
    "RelationPredicate",
    "Review",
    "SavedSearch",
    "ReviewStatus",
    "RuntimeOverride",
    "ScheduleFrequency",
    "SearchHit",
    "SearchHitState",
    "SearchRun",
    "SearchRunStatus",
    "SectionKind",
    "SubmissionRecord",
    "SubmissionStatus",
    "TopicPlan",
    "TopicPlanStatus",
    "User",
    "UserRole",
    "UserStatus",
]
