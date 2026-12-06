"""元数据抽取结果类型。"""

from dataclasses import dataclass, field


@dataclass(slots=True)
class PaperMetadata:
    """统一的文献元数据容器。

    confidence 为抽取置信度（0—1），用于前端提示人工复核：
    - ≥0.9：来自官方结构化接口（Crossref）
    - ≈0.7：来自 BibTeX 等半结构化文本
    - ≤0.5：来自 PDF/链接的启发式推断，必须人工确认
    """

    title: str | None = None
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    abstract: str | None = None
    keywords: list[str] = field(default_factory=list)
    url: str | None = None
    confidence: float = 0.0

    # ---- 卷 / 期 / 页 / 出版方（B3-8，2026-12-04）----
    #
    # 为什么现在才加：GB/T 7714 的期刊条目必须写「年, 卷(期): 起-止页」，
    # 缺了就只能是「（格式缺失）」。而这三个字段在 Crossref / BibTeX 里都有，
    # 只是此前没接 —— 属于"抓到了但没存"。
    volume: str | None = None
    issue: str | None = None
    #: 页码用**字符串**：中文期刊有「S1」「增刊」「12-18」这类写法，
    #: 拆成 start/end 两个整数会把它们丢掉。
    pages: str | None = None
    publisher: str | None = None

    def cleaned(self) -> "PaperMetadata":
        """去除空白与空值，并裁剪超长字段以适配数据库列宽。"""
        self.title = (self.title or "").strip()[:512] or None
        self.venue = (self.venue or "").strip()[:512] or None
        self.doi = (self.doi or "").strip()[:255] or None
        self.abstract = (self.abstract or "").strip() or None
        self.url = (self.url or "").strip()[:1024] or None
        self.volume = (self.volume or "").strip()[:32] or None
        self.issue = (self.issue or "").strip()[:32] or None
        self.pages = (self.pages or "").strip()[:64] or None
        self.publisher = (self.publisher or "").strip()[:255] or None
        self.authors = [a.strip()[:128] for a in self.authors if a and a.strip()][:50]
        self.keywords = [k.strip()[:64] for k in self.keywords if k and k.strip()][:30]
        return self

    def merge_missing(self, other: "PaperMetadata") -> "PaperMetadata":
        """用 other 填补本对象缺失的字段（不改动已有值，不覆盖更高置信度来源）。"""
        self.title = self.title or other.title
        self.year = self.year or other.year
        self.venue = self.venue or other.venue
        self.doi = self.doi or other.doi
        self.abstract = self.abstract or other.abstract
        self.url = self.url or other.url
        self.volume = self.volume or other.volume
        self.issue = self.issue or other.issue
        self.pages = self.pages or other.pages
        self.publisher = self.publisher or other.publisher
        if not self.authors:
            self.authors = list(other.authors)
        if not self.keywords:
            self.keywords = list(other.keywords)
        self.confidence = max(self.confidence, other.confidence)
        return self

    @property
    def is_insufficient(self) -> bool:
        """标题缺失即视为元数据不足，需要人工补充。"""
        return not self.title
