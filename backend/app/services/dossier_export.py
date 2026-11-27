"""阅读材料包导出（C3）：文献 + 摘录 + 领域标注 → Markdown / Word。

## 这个功能补的是什么口子

现在只能导出**引文**（`citation_format`，一段参考文献列表）和**论文草稿**。
而"我这三个月读了什么、每篇记了什么"完全导不出来 —— 这些东西散在
文献库、摘录、（领域模块的）缺陷标注三处，一条条复制粘贴能花一下午。
甲方交付时最可能问的就是"能不能把读过的整理成一份材料"。

## 为什么是「一份数据模型 + 两个渲染器」

```
collect()  →  list[DossierEntry]  →  to_markdown() / to_docx()
```

**不是**两个各自查库的 builder。两个 builder 会漂移：哪天给 Markdown 加了
"摘录的引用快照"、Word 那边忘了，同一个库导出的两份材料内容不一致，
而这种不一致只有把两个文件并排看才发现。数据取一次、渲染两次，
结构上就不可能漏。

## 三条正确性约束（都踩得到，且错了看不出来）

### 1. 摘录只导「我自己的」

`DocumentNote` 是个人写作。即使 admin 能看见别人的文献，也**不能**导出别人的摘录 ——
那是另一人的读书笔记。这条与 `mentor_view.py` 的边界同源：
导师能看统计，不能看正文。

### 2. 领域标注必须带上 `negated` 与 `evidence_kind`

`DefectAnnotation` 有 `negated`（是否被否定）和 `evidence_kind`
（observed=自己观察到 / reported=引用他人报告 / suppressed=报告被抑制）。
**只渲染 `canonical` 术语会把语义导反**：

```
原文：「未见明显裂纹」           → 标注 canonical=裂纹, negated=True
只导术语 → 导出件写「裂纹」      → 读者以为这篇报告了裂纹
```

这一类错误比"少导一条"严重得多 —— 少导是缺失，导反是伪造结论。
所以渲染时必须显式写出否定与来源。

### 3. 空内容不产空文件

与 `paper_export` / `achievement.build_pptx` 同一口径：一篇文献都没有、
或全部文献都没有摘录也没有标注（且没要求导摘要）时，明确报错而不是
给一个只有标题的空壳 —— 空壳会被当成"导出成功但内容丢了"。

## 摘要默认不导

一篇摘要动辄 500~1500 字。200 篇 = 30 万字的 Word，打开就卡，
而用户想要的通常只是"清单 + 我的笔记"。所以摘要做成显式开关。
"""

from __future__ import annotations

import io
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.document import Document
from app.models.domain import DefectAnnotation
from app.models.note import DocumentNote
from app.models.user import User
from app.services import library

logger = logging.getLogger(__name__)

#: 一次最多导出多少篇。超过就分批 —— 不是因为慢，是因为 Word 超过这个量
#: 翻页就开始卡，而"导一份能发给老师的材料"不该是 300 页。
MAX_DOCUMENTS = 200

#: 单条摘录正文的截断长度。摘录本该是"提炼"，出现超长正文说明是把
#: 整段问答粘进来了 —— 截断并标注，比让导出件里塞一篇 2 万字的对话好。
MAX_NOTE_CHARS = 4000

DOCX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)

#: `evidence_kind` 的中文说法。
#:
#: **这三个词必须分开**：`suppressed` 是"有研究报告了但被后续研究否定"，
#: 与 `observed`（自己观察到）在证据强度上完全不同。合成一个"已报告"
#: 会让读者以为结论一致。
EVIDENCE_KIND_LABEL = {
    "observed": "本文观察到",
    "reported": "引用他人报告",
    "suppressed": "报告存在争议",
}


@dataclass
class DossierEntry:
    """一篇文献在材料包里的全部内容。"""

    document: Document
    notes: list[DocumentNote] = field(default_factory=list)
    defects: list[DefectAnnotation] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        """除了书名信息之外什么都没有。用于决定要不要跳过这一篇。"""
        return not self.notes and not self.defects


@dataclass
class DossierOptions:
    include_abstracts: bool = False
    include_notes: bool = True
    include_defects: bool = True


# ---------------- 取数（唯一一份） ----------------


def collect(
    db: Session,
    *,
    viewer: User,
    document_ids: list[uuid.UUID],
    options: DossierOptions,
) -> list[DossierEntry]:
    """按 id 取文献 + 我的摘录 + 领域标注。

    顺序按传入的 id 顺序（前端是列表勾选，用户心里的顺序就是勾选顺序）。
    不按时间排：按时间排会让"我特意挑的这五篇"变成"最近导入的五篇"。
    """
    if not document_ids:
        raise ApiError(422, "NO_DOCUMENTS", "请先选择要导出的文献")
    if len(document_ids) > MAX_DOCUMENTS:
        raise ApiError(
            422,
            "TOO_MANY_DOCUMENTS",
            f"一次最多导出 {MAX_DOCUMENTS} 篇（当前选了 {len(document_ids)} 篇）",
        )

    # 去重但保留顺序：前端多选时可能因为分页勾选重复带上同一个 id
    seen: set[uuid.UUID] = set()
    ordered: list[uuid.UUID] = []
    for document_id in document_ids:
        if document_id in seen:
            continue
        seen.add(document_id)
        ordered.append(document_id)

    # 逐条走 get_visible：它会做可见性判断，不可见按"不存在"处理（404）。
    #
    # 为什么整批失败而不是跳过不可见的：跳过会让用户以为导出了 10 篇、
    # 实际只有 8 篇，而导出件里不会写"少了 2 篇"。宁可整批失败并说清原因。
    # 报错文案**不点名哪一篇**：点名等于告诉调用者"这个 id 存在但你没权限"，
    # 那就成了枚举他人文献的接口。与 mentor_view 的 404 口径一致。
    documents: list[Document] = [library.get_visible(db, viewer, item) for item in ordered]

    entries: list[DossierEntry] = []
    for document in documents:
        notes = (
            _load_notes(db, viewer, document.id) if options.include_notes else []
        )
        defects = (
            _load_defects(db, document.id) if options.include_defects else []
        )
        entries.append(DossierEntry(document=document, notes=notes, defects=defects))
    return entries


def _load_notes(db: Session, viewer: User, document_id: uuid.UUID) -> list[DocumentNote]:
    """**只取 viewer 自己的摘录**（见模块注释第 1 条约束）。"""
    return list(
        db.scalars(
            select(DocumentNote)
            .where(
                DocumentNote.document_id == document_id,
                DocumentNote.owner_id == viewer.id,
            )
            .order_by(DocumentNote.created_at)
        ).all()
    )


def _load_defects(db: Session, document_id: uuid.UUID) -> list[DefectAnnotation]:
    """领域标注按出现位置排序：读者的阅读顺序就是原文顺序。"""
    return list(
        db.scalars(
            select(DefectAnnotation)
            .where(DefectAnnotation.document_id == document_id)
            .order_by(DefectAnnotation.char_start)
        ).all()
    )


# ---------------- 纯渲染辅助（可单测） ----------------


def author_text(authors: list | None) -> str:
    """作者列表 → 一行。超过 3 位用「等」收尾。

    为什么不列全：一篇 12 位作者的文献会让书目行占两行，
    而材料包里书目是辅助信息，不是主体。
    """
    names = [str(item).strip() for item in (authors or []) if str(item).strip()]
    if not names:
        return ""
    if len(names) <= 3:
        return "、".join(names)
    return f"{'、'.join(names[:3])} 等"


def defect_text(row: DefectAnnotation) -> str:
    """一条领域标注 → 一句可核对的话。

    ## 为什么这个函数单独存在、并单独测

    它承担模块注释第 2 条约束（不能把否定导成肯定）。四种组合都要说清：

    | negated | evidence_kind | 输出 |
    |---|---|---|
    | False | observed | 裂纹（本文观察到，置信度 0.82） |
    | True | observed | 未见裂纹（本文观察到，置信度 0.82） |
    | False | reported | 裂纹（引用他人报告，…） |
    | False | suppressed | 裂纹（报告存在争议，…） |

    置信度保留两位：三位小数在"这是抽取置信度不是物理量"的语境下是假精度。
    """
    term = row.canonical or row.raw_term or "未知术语"
    if row.negated:
        body = f"未见{term}"
    else:
        body = term
    kind = EVIDENCE_KIND_LABEL.get(row.evidence_kind, row.evidence_kind or "来源未知")
    return f"{body}（{kind}，置信度 {row.confidence:.2f}）"


def citation_text(citation: dict) -> str:
    """引用快照的一条 → 一行说明。

    三种 origin 的说法不同（文献 / 会话附件 / 网页），因为它们的"出处"
    长得完全不一样：网页没有分块序号，附件没有期刊。

    **取不到字段就给空串而不是 KeyError**：快照是历史数据，
    旧版本写进去的键可能和现在不同（比如早期没有 `origin`）。
    导出是个"读旧数据"的场景，不能假设结构永远一致。
    """
    origin = str(citation.get("origin") or "library")
    title = str(citation.get("title") or "").strip() or "未命名来源"
    index = citation.get("chunk_index")

    if origin == "web":
        url = str(citation.get("url") or "").strip()
        return f"网页：{title}" + (f"（{url}）" if url else "")
    if origin == "attachment":
        return f"会话附件：{title}" + (f" 第 {index} 段" if index is not None else "")
    # library
    bits = [f"《{title}》"]
    year = citation.get("year")
    if year is not None:
        bits.append(str(year))
    if index is not None:
        bits.append(f"第 {index} 段")
    return "，".join(bits)


def safe_filename(title: str, suffix: str) -> str:
    """去掉 Windows 文件系统非法字符并加日期。

    与 `paper_export._safe_filename` 同形但**不复用**：那边是"论文标题"，
    这边是"材料包标题"，两处的长度上限与兜底名不同，共用一个函数会让
    改一处波及另一处（该文件已写明这条理由）。
    """
    cleaned = "".join(ch for ch in str(title or "") if ch not in '\\/:*?"<>|').strip()
    stamp = datetime.now().strftime("%Y%m%d")
    return f"{cleaned[:60] or '阅读材料包'}_{stamp}.{suffix}"


def _cap(text: str | None) -> tuple[str, bool]:
    """截断超长正文，返回 (文本, 是否被截断)。"""
    value = (text or "").strip()
    if len(value) <= MAX_NOTE_CHARS:
        return value, False
    return value[:MAX_NOTE_CHARS], True


def summary_line(entries: list[DossierEntry], options: DossierOptions) -> str:
    """顶部统计句。

    ## 两条规则

    1. **只数实际渲染出来的东西**。关掉「摘录」时如果还写"1 条摘录"，
       读者会去正文里找，找不到 —— 那是假计数。
    2. **只报非零的项**。原来的写法固定输出三段（`共 3 篇文献，0 条摘录，
       0 条领域标注`），勾了摘要时读起来像"什么都没导出来"，
       而实际上三篇摘要都在里面。空项不写，勾了摘要就补一句"其中 N 篇含摘要"。
    """
    parts = [f"共 {len(entries)} 篇文献"]
    if options.include_notes:
        notes = sum(len(entry.notes) for entry in entries)
        if notes:
            parts.append(f"{notes} 条摘录")
    if options.include_defects:
        defects = sum(len(entry.defects) for entry in entries)
        if defects:
            parts.append(f"{defects} 条领域标注")
    if options.include_abstracts:
        with_abstract = sum(
            1 for entry in entries if (entry.document.abstract or "").strip()
        )
        if with_abstract:
            parts.append(f"其中 {with_abstract} 篇含摘要")
    return "，".join(parts) + "。"


# ---------------- Markdown 渲染 ----------------


def to_markdown(
    entries: list[DossierEntry],
    *,
    title: str,
    options: DossierOptions,
) -> str:
    """生成 Markdown。纯函数，不碰 DB。

    Markdown 是给"想要一份能直接读、能贴进笔记软件"的人。
    Word 是给"要交给老师/甲方"的人。两者内容完全一致（同一份 entries）。
    """
    lines: list[str] = [f"# {title}", ""]
    lines.append(summary_line(entries, options))
    lines.append("")

    for index, entry in enumerate(entries, start=1):
        document = entry.document
        lines.append(f"## {index}. {document.title}")
        lines.append("")

        meta: list[str] = []
        authors = author_text(document.authors)
        if authors:
            meta.append(authors)
        if document.year:
            meta.append(str(document.year))
        if document.venue:
            meta.append(document.venue)
        if document.doi:
            meta.append(f"DOI: {document.doi}")
        if meta:
            lines.append(" · ".join(meta))
            lines.append("")

        if document.tags:
            lines.append(f"标签：{'、'.join(str(tag) for tag in document.tags)}")
            lines.append("")

        if options.include_abstracts and (document.abstract or "").strip():
            lines.append("**摘要**")
            lines.append("")
            lines.append(document.abstract.strip())
            lines.append("")

        for note_index, note in enumerate(entry.notes, start=1):
            heading = (note.title or "").strip() or f"摘录 {note_index}"
            lines.append(f"### {heading}")
            lines.append("")
            body, truncated = _cap(note.content)
            lines.append(body)
            if truncated:
                lines.append("")
                lines.append(f"> （摘录超过 {MAX_NOTE_CHARS} 字，已截断）")
            if note.citations:
                lines.append("")
                lines.append("依据：")
                for citation in note.citations:
                    lines.append(f"- {citation_text(citation)}")
            lines.append("")

        if entry.defects:
            lines.append("### 领域标注")
            lines.append("")
            for defect in entry.defects:
                sentence = (defect.sentence or "").strip()
                suffix = f" —— 「{sentence}」" if sentence else ""
                lines.append(f"- {defect_text(defect)}{suffix}")
            lines.append("")

        # 一篇文献都没有任何内容时，明确写一句 —— 空着会让人以为导出漏了
        if entry.is_empty and not (options.include_abstracts and document.abstract):
            lines.append("_（这篇还没有摘录或标注）_")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


# ---------------- Word 渲染 ----------------


def docx_available() -> tuple[bool, str]:
    """检测 python-docx 是否可用。返回 (是否可用, 缺失原因)。

    `import docx` 放在函数内：让「没装 docx」只在使用时报错、不影响启动，
    与 `paper_export.docx_available` 同一思路。
    """
    try:
        import docx  # noqa: F401
    except ImportError:
        return False, "未安装 python-docx，无法生成 .docx 文件"
    return True, ""


def _set_east_asian(style, font_name: str) -> None:
    """给样式补东亚字体。`font.name` 只管西文，中文要写 `w:eastAsia`。"""
    from docx.oxml.ns import qn

    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), font_name)


def _configure_fonts(document) -> None:
    """正文宋体、标题黑体。与 `paper_export._configure_fonts` 同一套（A 方案）。

    三个必设项已在那边写明（font.name 与 eastAsia 都要设、Title 单独设、
    Heading 默认是主题蓝）。这里复制而不是 import，理由同 `paper_export`：
    两处字体策略可能分头演进，互相依赖会让改一处波及另一处。
    """
    from docx.shared import Pt, RGBColor

    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(10.5)
    _set_east_asian(normal, "宋体")

    for level, size in ((1, 15), (2, 14), (3, 12)):
        style = document.styles[f"Heading {level}"]
        style.font.name = "黑体"
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor(0, 0, 0)
        _set_east_asian(style, "黑体")


def to_docx(
    entries: list[DossierEntry],
    *,
    title: str,
    options: DossierOptions,
) -> bytes:
    """生成 .docx 字节流。纯函数，不碰 DB。

    与 `to_markdown` 消费**同一份** entries —— 两个格式的内容必须一致。
    """
    from docx import Document as DocxDocument
    from docx.shared import RGBColor

    document = DocxDocument()
    _configure_fonts(document)

    document.add_heading(title, level=0)
    title_style = document.styles["Title"]
    title_style.font.name = "黑体"
    title_style.font.color.rgb = RGBColor(0, 0, 0)
    _set_east_asian(title_style, "黑体")

    document.add_paragraph(summary_line(entries, options))

    for index, entry in enumerate(entries, start=1):
        doc = entry.document
        document.add_heading(f"{index}. {doc.title}", level=1)

        meta: list[str] = []
        authors = author_text(doc.authors)
        if authors:
            meta.append(authors)
        if doc.year:
            meta.append(str(doc.year))
        if doc.venue:
            meta.append(doc.venue)
        if doc.doi:
            meta.append(f"DOI: {doc.doi}")
        if meta:
            document.add_paragraph(" · ".join(meta))

        if doc.tags:
            document.add_paragraph(f"标签：{'、'.join(str(tag) for tag in doc.tags)}")

        if options.include_abstracts and (doc.abstract or "").strip():
            document.add_paragraph("摘要").runs[0].bold = True
            document.add_paragraph(doc.abstract.strip())

        for note_index, note in enumerate(entry.notes, start=1):
            heading = (note.title or "").strip() or f"摘录 {note_index}"
            document.add_heading(heading, level=2)
            body, truncated = _cap(note.content)
            document.add_paragraph(body)
            if truncated:
                document.add_paragraph(f"（摘录超过 {MAX_NOTE_CHARS} 字，已截断）")
            if note.citations:
                document.add_paragraph("依据：")
                for citation in note.citations:
                    document.add_paragraph(citation_text(citation), style="List Bullet")

        if entry.defects:
            document.add_heading("领域标注", level=2)
            for defect in entry.defects:
                sentence = (defect.sentence or "").strip()
                suffix = f" —— 「{sentence}」" if sentence else ""
                document.add_paragraph(defect_text(defect) + suffix, style="List Bullet")

        if entry.is_empty and not (options.include_abstracts and doc.abstract):
            document.add_paragraph("（这篇还没有摘录或标注）")

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# ---------------- 入口 ----------------


def ensure_not_empty(entries: list[DossierEntry], options: DossierOptions) -> None:
    """全空时明确报错，不产空壳文件。

    判定要跟着 `options` 走：用户勾了"导摘要"，那摘要就是内容，
    不能因为"没有摘录"就判空。
    """
    if not entries:
        raise ApiError(422, "NO_DOCUMENTS", "请先选择要导出的文献")
    if any(entry.notes or entry.defects for entry in entries):
        return
    if options.include_abstracts and any(
        (entry.document.abstract or "").strip() for entry in entries
    ):
        return
    raise ApiError(
        400,
        "DOSSIER_EMPTY",
        "所选文献没有任何摘录或领域标注，导出件会是一份空清单。"
        "请先给文献写摘录，或勾选「包含摘要」。",
    )


def build(
    db: Session,
    *,
    viewer: User,
    document_ids: list[uuid.UUID],
    fmt: str,
    title: str,
    options: DossierOptions,
) -> tuple[bytes, str, str]:
    """生成导出件，返回 (内容, 文件名, media_type)。

    `fmt` 只认 `markdown` / `docx`。不认识的值抛 422 而不是"默认 markdown" ——
    静默降级会让用户以为拿到的是 Word，打开发现是文本文件。
    """
    entries = collect(db, viewer=viewer, document_ids=document_ids, options=options)
    ensure_not_empty(entries, options)

    if fmt == "markdown":
        text = to_markdown(entries, title=title, options=options)
        return text.encode("utf-8"), safe_filename(title, "md"), "text/markdown; charset=utf-8"
    if fmt == "docx":
        available, reason = docx_available()
        if not available:
            raise ApiError(
                503,
                "DOCX_NOT_INSTALLED",
                reason,
                {"how_to_fix": "pip install python-docx"},
            )
        return (
            to_docx(entries, title=title, options=options),
            safe_filename(title, "docx"),
            DOCX_MEDIA_TYPE,
        )
    raise ApiError(422, "UNSUPPORTED_FORMAT", f"不支持的导出格式：{fmt}")


__all__ = [
    "DOCX_MEDIA_TYPE",
    "DossierEntry",
    "DossierOptions",
    "EVIDENCE_KIND_LABEL",
    "MAX_DOCUMENTS",
    "author_text",
    "build",
    "citation_text",
    "collect",
    "defect_text",
    "docx_available",
    "ensure_not_empty",
    "safe_filename",
    "to_docx",
    "to_markdown",
]
