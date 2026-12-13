"""文献模型（FR2.1 / FR2.2）。

设计要点：
- 去重键 dedup_key 为「归一化 DOI」或「归一化标题+年份」，并**按上传者维度**唯一：
  多人文献库中不同用户可各自收藏同一篇文献，且不会因唯一约束泄露他人的私有文献；
- 跨用户的疑似重复通过接口返回 possible_duplicates 提示，由可见范围内的用户手动合并（FR2.2）；
- visibility 定义：private=仅本人，team=所有已审核会员，public=所有人（含访客）。
  团队粒度（课题组/子组）待团队模型落地后细化。
"""

import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class DocumentSource(str, Enum):
    """文献来源类型。"""

    pdf = "pdf"
    bibtex = "bibtex"
    #: RIS（B3-7）：EndNote / 知网 / 万方的通用导出格式。
    #: 单独一个值而不是并进 `bibtex`：审计与统计要能回答「这批是哪来的」
    ris = "ris"
    doi = "doi"
    link = "link"
    manual = "manual"
    #: 引文扩展导入（B3-12）。元数据由服务端按 `(source, external_id)` 重新取。
    #: 单独一个值而不是并进 `doi`：审计要能回答「这批是滚雪球滚出来的」
    citation = "citation"


class DocumentVisibility(str, Enum):
    """可见范围。"""

    private = "private"
    team = "team"
    public = "public"


class Document(Base):
    """文献条目。"""

    __tablename__ = "documents"
    __table_args__ = (
        # 同一上传者对同一文献只保留一条（自动去重，FR2.2）
        Index("uq_documents_owner_dedup", "owner_id", "dedup_key", unique=True),
        Index("ix_documents_visibility_starred", "visibility", "is_starred"),
        # 机构隔离的**核心索引**（M4，2026-12-13）。
        #
        # 每一次列表 / 统计查询都会带上这两个条件：
        #   `owner_id IN (同机构用户) AND deleted_at IS NULL`
        # 而原有索引是**单列**的（`ix_documents_owner_id`、`ix_documents_deleted_at`）。
        # SQLite 会挑 `ix_documents_deleted_at` —— 因为「未删除」几乎命中全表，
        # 这个索引在 2 万篇时等于全表扫描。
        #
        # 实测（2 万篇副本）：单列索引 **106.9 ms** → 这个组合索引 **0.8 ms**（133×）。
        # 查询计划从 `USING INDEX ix_documents_deleted_at` 变成
        # `USING COVERING INDEX ix_documents_owner_deleted`（覆盖索引，连回表都省了）。
        #
        # `deleted_at` 放第二列而不是第一列：等值条件 `owner_id IN (...)` 在前能先缩小范围，
        # 再在这批行里判 NULL；反过来（deleted_at 在前）等于先取全部未删行再过滤 owner。
        Index("ix_documents_owner_deleted", "owner_id", "deleted_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    # ---------------- 元数据 ----------------
    title: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    authors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    venue: Mapped[str | None] = mapped_column(String(512), nullable=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # 元数据抽取置信度（0—1）；低于 0.6 时前端提示人工复核
    metadata_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    # ---------------- 卷 / 期 / 页 / 出版方（B3-8，2026-12-04）----------------
    #
    # 为什么加：GB/T 7714 的期刊条目是「作者. 题名[J]. 刊名, 年, 卷(期): 起-止页.」，
    # 缺卷期页就只能写「（格式缺失）」。Crossref / BibTeX 里本来都有，此前没接。
    #
    # 三个都用**字符串**：中文期刊的卷期常带「S1」「增刊」「3-4」，
    # 页码有「12-18」「e1234」「1-10+」；拆成整数必丢。
    volume: Mapped[str | None] = mapped_column(String(32), nullable=True)
    issue: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pages: Mapped[str | None] = mapped_column(String(64), nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # ---------------- 可检索文本（B3-8）----------------
    #
    # `authors` / `keywords` 是 JSON 列，在 SQLite 里是文本但与 PG 的 jsonb
    # 比较语义不同，`LIKE` 跨库行为不可靠。所以照 `tags_text` 的既有做法，
    # 再存一份「可检索的拼接串」：
    # - `authors_text` 给搜索 / 自动补全（B3-10 / B3-11）用，`|` 分隔便于前缀匹配
    # - `keywords_text` 给「按关键词找文献」用
    #
    # **一致性由 service 层维护**：写 authors 时同一处写 authors_text，
    # 有测试钉「两者内容一致」，避免出现「JSON 改了、文本没改」的静默不一致。
    authors_text: Mapped[str] = mapped_column(
        String(2048), nullable=False, default="", index=True
    )
    keywords_text: Mapped[str] = mapped_column(String(1024), nullable=False, default="")

    #: 来源渠道（crossref / pubmed / arxiv / cnki / ris / pdf / manual …）。
    #: **与 `source_type` 不是一回事**：后者是「录入方式」枚举（doi/link/bibtex/
    #: manual），被 `agents/tools.py` 的统计用；前者是「这条元数据从哪个库来的」。
    #: 合并会让「按渠道统计」与「按录入方式统计」两个口径互相污染。
    source: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)

    # ---------------- 原文文件（本地存储或对象存储的相对键） ----------------
    file_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    @property
    def has_file(self) -> bool:
        """这篇文献有没有**可读取的**原文文件。

        ## 判据是 `file_key` 而不是 `file_name`（2026-12-09 统一）

        同一个概念原先有三个不同口径：

        | 位置 | 用的列 |
        |---|---|
        | `GET /documents/{id}/file`（真正读文件）| **`file_key`** |
        | `/documents` 的 `has_file` 筛选 | `file_name` |
        | `/documents/stats` 的 `with_file` | `file_name` |

        `storage.resolve()` 需要的是 `file_key` —— 没有它就算文件名叫得再响也读不出来。
        所以 `file_key` 才是「能不能打开原文」的真判据，`file_name` 只是显示名。

        三处口径不一致时的症状是「侧栏说有 11 篇能读，点进去 10 篇能读」——
        用户不会认为是两个定义不同，只会认为功能坏了。

        **注意**：这是 Python 侧属性，不能在 SQL 里直接 `where`。
        做筛选/计数时用 `Document.file_key.is_not(None)`，与本属性含义一致。
        """
        return bool(self.file_key)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    # ---------------- 整理（FR2.2） ----------------
    dedup_key: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    # 标题归一化键：用于跨来源（有 DOI / 无 DOI）识别疑似重复
    title_key: Mapped[str] = mapped_column(String(512), nullable=False, default="", index=True)
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # 标签的可检索编码（"|tag1|tag2|"），用于跨 SQLite/PostgreSQL 的一致过滤
    tags_text: Mapped[str] = mapped_column(String(1024), nullable=False, default="", index=True)
    is_starred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # ---------------- 归属与可见性（FR2.4） ----------------
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    visibility: Mapped[str] = mapped_column(
        String(16), nullable=False, default=DocumentVisibility.private.value, index=True
    )

    #: 归属的研究方向（2026-11-22 文献库分区）。可空 = 未分类。
    #: 与 tags 的区别：tags 是「讲什么」的内容标签（可多个），project 是「属于哪个课题」的归属（只有一个）。
    #: 数据库层未加外键约束（SQLite 默认不强制，加约束需重建表），删除方向时由 service 层置空。
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True, index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    #: 软删除时间（B3-8）。**不删行**：分块、摘录、引用池都指着它，
    #: 硬删会把这些一起带走，而用户点"删除"通常只是"不想在列表里看到"。
    #: 所有 list / 检索查询都要带 `deleted_at IS NULL`（见 `library.visible_condition`）。
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    #: 需要 OCR 识别（B3-29，迁移 `0042`）。
    #:
    #: 扫描版 PDF 抽不到文字层，但这不代表文件没用 —— 用户手里就是一篇
    #: 扫描的学位论文。上传时接受它、置这一位，等用户点「OCR 识别」。
    #:
    #: 驱动界面上的按钮显隐。**不要**用它判断「能不能检索」：
    #: 能不能检索取决于有没有分块（`chunk_count`），而 OCR 成功后才会有。
    needs_ocr: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )

    #: OCR 进度：`None` / `pending` / `running` / `done` / `failed`。
    #:
    #: 与 `needs_ocr` 分开的理由见迁移 `0042` 的 docstring：
    #: 合成一列会导致「识别失败」与「从没跑过」在界面上长得一样。
    #: 用字符串不用枚举：SQLite 无枚举、PG 加值受限，且这几个状态还会增
    #: （如将来的 `partial`）。
    ocr_status: Mapped[str | None] = mapped_column(String(16), nullable=True)

    # ------------------------------------------------------------------
    # 学科（B9-7）
    #
    # 为什么单独三列而不是复用 `tags`：
    # `tags` 是**多值、无序、含内部标记**的（`demo-seed` / `检索导入` / 关键词都在里面），
    # 而「这篇文献属于哪个学科」是**单值判断**，还要带置信度与来源。
    # 塞进 tags 会让「学科筛选」和「关键词筛选」抢同一个字段。
    #
    # 判定分三级（见 `services/domain/subject_detection.py`）：
    #   ① 用户声明（建研究方向时指定）
    #   ② 已有学科标签
    #   ③ LLM 按标题+摘要判，给置信度
    # 三等都没结果时 `subject_source = "pending"`，图上走默认本体，
    # 界面提示「学科待确认」—— **宁可说不知道，也不要打错标**。
    # ------------------------------------------------------------------

    #: 学科名（与 `OntologySpec.subject_tags` 同一套词：`材料科学` / `金融经济` / `临床医学`…）
    subject: Mapped[str | None] = mapped_column(String(32), nullable=True)

    #: 判定置信度 0–1。用户声明与标签命中记 1.0；LLM 判定用模型给的值。
    subject_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    #: 判定来源：`declared`（用户声明）/ `tag`（标签命中）/ `llm`（模型判）/ `pending`（不确定）
    subject_source: Mapped[str | None] = mapped_column(String(16), nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Document {self.title[:40]!r} owner={self.owner_id}>"
